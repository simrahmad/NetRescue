"""Controller logic without Ryu: per-flow routes, router selection, rule changes.  OWNER: Simrah

AdaptiveController (adaptive_controller.py) is a thin Ryu shell around this class: it sends
the OpenFlow messages, this class decides WHAT to send. Because nothing here imports Ryu or
Mininet, the whole decision chain
    metrics snapshot -> router.decide() for every flow -> rule changes
is covered by unit tests (tests/test_controller_core.py) and can be driven by the dev feed.

State per flow: the route in use, its cost, the number of route changes. State per
controller: the active router (hopcount | ospf_static | latency_only | adaptive), the rules
the switches hold, the latest snapshot and the event log.

    core = ControllerCore(topo, router="adaptive")
    core.rules_for_switch("s4")             # everything a switch that connects now needs
    result = core.handle_snapshot(snapshot)
    result.changes                          # [(switch, dst_ip, port)] to send, safe order
    core.get_state()                        # everything the REST API serves
"""
import json
from collections import namedtuple
from datetime import datetime, timezone

from routing.cost import DEFAULT_WEIGHTS, cost_breakdown
from routing.routers import ROUTER_NAMES, make_router

from controller import flow_install as fi

MAX_EVENTS = 200
DEFAULT_ROUTER = "adaptive"
ALIASES = {"baseline": "hopcount"}           # old name of the hop-count mode (week 1)
STATIC_ROUTERS = ("hopcount", "ospf_static")  # never depend on measurements
EMPTY_SNAPSHOT = {"timestamp": None, "links": []}

Result = namedtuple("Result", "decisions changes")


def canonical_mode(name):
    """Router name for a user-supplied mode (accepts the old name "baseline")."""
    name = ALIASES.get(name, name)
    if name not in ROUTER_NAMES:
        raise ValueError("mode must be one of: %s" % ", ".join(mode_names()))
    return name


def mode_names():
    """The names POST /mode accepts: the four routers, plus the old alias."""
    return list(ROUTER_NAMES) + sorted(ALIASES)


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_snapshot(topo, snapshot):
    """Raise ValueError unless snapshot looks like docs/api_contract.md and matches topo.

    An empty list of links is accepted (the monitor is still warming up). A link that is not
    in the topology is rejected: it means the monitor and the controller disagree about the
    topology (for example NETRESCUE_TOPO differs), and routing on half-matching data would
    be silently wrong.
    """
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("links"), list):
        raise ValueError('snapshot must be an object with a list "links"')
    ids = set(topo.link_ids)
    unknown = []
    for link in snapshot["links"]:
        if not isinstance(link, dict) or not isinstance(link.get("link"), str):
            raise ValueError('every entry of "links" needs a string "link"')
        if link["link"] not in ids:
            unknown.append(link["link"])
    if unknown:
        raise ValueError("snapshot has link(s) not in topology %s: %s"
                         % (topo.name, ", ".join(sorted(set(unknown)))))


class ControllerCore:
    def __init__(self, topo, flows=None, router=DEFAULT_ROUTER, router_params=None,
                 probe_rules=None):
        self.topo = topo
        self.flows = list(flows) if flows is not None else fi.default_flows(topo)
        problems = fi.check_flows(topo, self.flows)
        if problems:
            raise ValueError("; ".join(problems))
        self._flow_by_id = {f.id: f for f in self.flows}
        self.default_rules = fi.default_rules(topo)          # priority: lowest
        self.probe_rules = list(probe_rules or [])           # priority: highest
        self.router_params = dict(router_params or {})

        self.router = None
        self.mode = None
        self.paths = {}            # flow id -> switch path in use
        self.costs = {}            # flow id -> cost of that path (None if unknown)
        self.decided_at = {}       # flow id -> timestamp of the latest decision
        self.rules = {}            # (switch, dst_ip) -> port: the rules the flows need now
        self.installed = {}        # (switch, dst_ip) -> port: what the switches hold (may
                                   # also contain harmless leftovers of abandoned paths)
        self.latest_snapshot = None
        self.event_log = []
        self._event_id = 0
        self._no_route = set()     # flows currently without a usable path
        self.set_mode(router, **self.router_params)

    # ------------------------------------------------------------- modes
    def set_mode(self, name, **params):
        """Switch router. Resets routing state, the event log and the metrics, and puts the
        flows on their starting paths. Returns the rule changes to send (safe order).

        Starting paths: fewest hops for hopcount, latency_only and adaptive (the adaptive
        routers make their first real decision on the next snapshot, which is not counted
        as a route change); the static OSPF path for ospf_static. Calling it with the
        current mode starts a fresh run, which is how the experiment runner resets.
        """
        name = canonical_mode(name)
        self.router = make_router(name, self.topo, **params)
        self.mode = name
        self.router_params = dict(params)
        self.latest_snapshot = None
        self.event_log = []
        self._no_route = set()
        self.costs = {f.id: None for f in self.flows}
        self.decided_at = {f.id: None for f in self.flows}
        self.link_costs = {}       # flow id -> {link: cost the ROUTER used} from its latest decision

        starter = self.router if name in STATIC_ROUTERS else make_router("hopcount", self.topo)
        wanted = []
        for flow in self.flows:
            src, dst = fi.flow_switches(self.topo, flow)
            d = starter.decide(flow.id, src, dst, EMPTY_SNAPSHOT, now=utc_now())
            if d["path"] is None:
                raise ValueError("flow %s has no path in topology %s" % (flow.id, self.topo.name))
            self.paths[flow.id] = d["path"]
            if starter is self.router:
                self.costs[flow.id] = d["cost"]
                self.decided_at[flow.id] = d["timestamp"]
            wanted += fi.path_to_rules(self.topo, flow, d["path"])
        return self._install(wanted)

    # ------------------------------------------------------------- rules
    def _desired(self):
        """Route rules for every flow on its current path, in a conflict-checked table."""
        rules = []
        for flow in self.flows:
            rules += fi.path_to_rules(self.topo, flow, self.paths[flow.id])
        return rules

    def _install(self, wanted):
        """Make `wanted` the table the flows need and return only the rules the switches do
        not hold yet (in `wanted` order): a rule already on a switch with the same port is
        not sent again, even if it was left there by an earlier path.

        Leftover rules of abandoned hops stay on the switch. They are unreachable for the
        flow, are overwritten if a later path uses the hop again, can never form a loop
        (tests/test_flow_install.py proves this on random reroute sequences) and are wiped
        when the switch reconnects."""
        self.rules = fi.merge_rules([wanted])        # also checks for conflicts
        changes = [(sw, ip, port) for sw, ip, port in wanted
                   if self.installed.get((sw, ip)) != port]
        for sw, ip, port in changes:
            self.installed[(sw, ip)] = port
        return changes

    def rules_for_switch(self, sw):
        """Call when switch `sw` connects. Returns what it must hold now,
        {"defaults": [(ip, port)], "routes": [(ip, port)], "probes": [(ip, dscp, port)]},
        and records that the switch holds exactly the current route rules (it was wiped)."""
        for key in [k for k in self.installed if k[0] == sw]:
            del self.installed[key]
        routes = sorted((ip, port) for (s, ip), port in self.rules.items() if s == sw)
        for ip, port in routes:
            self.installed[(sw, ip)] = port
        return {
            "defaults": [(ip, port) for s, ip, port in self.default_rules if s == sw],
            "routes": routes,
            "probes": [(ip, dscp, port) for s, ip, dscp, port in self.probe_rules if s == sw],
        }

    # ----------------------------------------------------------- routing
    def handle_snapshot(self, snapshot):
        """Process one metrics snapshot: decide every flow, return Result(decisions, changes).

        decisions: {flow_id: decision dict from the router}
        changes:   [(switch, dst_ip, port)] that must be sent to the switches, downstream
                   first. Empty when no route changed, and only the rules that differ
                   otherwise, so a reroute of one flow never touches another flow's rules.
        """
        validate_snapshot(self.topo, snapshot)
        self.latest_snapshot = snapshot
        decisions = {}
        for flow in self.flows:
            src, dst = fi.flow_switches(self.topo, flow)
            d = self.router.decide(flow.id, src, dst, snapshot)
            decisions[flow.id] = d
            for event in d["events"]:
                self._add_event(event)
            if d["path"] is None or d["cost"] is None:       # no usable path: keep the old rules
                self._note_no_route(flow, d)
                continue
            self._no_route.discard(flow.id)
            self.paths[flow.id] = d["path"]
            self.costs[flow.id] = d["cost"]
            self.decided_at[flow.id] = d["timestamp"]
            self.link_costs[flow.id] = d.get("link_costs") or {}
        return Result(decisions, self._install(self._desired()))

    def _note_no_route(self, flow, decision):
        """A flow with no usable path keeps its old rules; say so once."""
        if flow.id in self._no_route:
            return
        self._no_route.add(flow.id)
        self.costs[flow.id] = None
        self._add_event({"type": "no_route", "flow": flow.id, "from_path": None,
                         "to_path": None, "reason": decision["reason"],
                         "timestamp": decision["timestamp"]})

    # ------------------------------------------------------------- state
    def route_object(self, flow):
        """The route of one flow in the format of docs/api_contract.md (v2)."""
        path = self.paths[flow.id]
        return {
            "flow": flow.id, "src": flow.src, "dst": flow.dst,
            "timestamp": self.decided_at.get(flow.id),
            "mode": self.mode,
            "path": [flow.src] + list(path) + [flow.dst],
            "switches": list(path),
            "path_name": "-".join(path),
            "cost": self.costs.get(flow.id),
            "route_changes": self.router.route_changes_for(flow.id),
            "no_route": flow.id in self._no_route,
            "links": self._path_links(flow, path),
        }

    def _path_links(self, flow, path):
        """Cost explanation of the links of a flow's path, for the dashboard's cost panel.

        One entry per link: the cost the active router assigned to it (None for a router with
        no measured cost or a link it sees as down), and the three weighted terms of the
        composite model C = alpha L + beta P + gamma U computed from the latest snapshot
        (the model of docs/report/03: for hopcount and ospf_static these terms are shown
        for information only, those routers do not use them). Empty until a snapshot arrived."""
        if self.latest_snapshot is None:
            return []
        by_link = {l["link"]: l for l in self.latest_snapshot["links"]}
        weights = getattr(self.router, "weights", DEFAULT_WEIGHTS)
        params = getattr(self.router, "params", None)
        used = self.link_costs.get(flow.id, {})
        out = []
        for a, b in zip(path, path[1:]):
            link = self.topo.link(a, b).id
            entry = {"link": link, "router_cost": used.get(link)}
            if link in by_link:
                t = cost_breakdown(by_link[link], weights, params)
                entry.update(status=t["status"], latency_term=round(t["latency_term"], 4),
                             loss_term=round(t["loss_term"], 4), util_term=round(t["util_term"], 4),
                             cost=None if t["status"] == "down" else round(t["cost"], 4))
            else:                                              # not measured: assumed healthy
                entry.update(status="unmeasured", latency_term=None, loss_term=None, util_term=None, cost=None)
            out.append(entry)
        return out

    def get_state(self):
        """Everything the REST API serves (see api_payloads.py)."""
        return {
            "topology": self.topo,
            "mode": self.mode,
            "modes": mode_names(),
            "params": dict(self.router_params),
            "flows": [dict(id=f.id, src=f.src, dst=f.dst) for f in self.flows],
            "routes": [self.route_object(f) for f in self.flows],
            "metrics": self.latest_snapshot,
            "events": list(self.event_log),
            "route_changes": self.router.route_changes,
        }

    def _add_event(self, event):
        self._event_id += 1
        entry = dict(event)
        entry["id"] = self._event_id
        self.event_log.append(entry)
        del self.event_log[:-MAX_EVENTS]


def read_snapshot_file(path):
    """Snapshot from a JSON file, or None if it does not exist yet. Raises ValueError for
    a file that exists but is not valid JSON."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None
