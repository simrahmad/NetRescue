"""Routing engine: metrics snapshot -> path decision, for ANY topology.  OWNER: Zainab Fatima

New interface (Week 2, brief section 4.2) - used through routing.routers.make_router():

    router = make_router("adaptive", topo)            # topo from topology/loader.py
    d = router.decide("F1", "s1", "s11", snapshot)    # one call per flow per reading
    d["path"]      ["s1", "s4", "s5", "s7", "s8", "s11"]   switch path, or None if no route yet
    d["cost"]      1.84, or None if unusable
    d["changed"]   True if the path to install differs from this flow's previous one
                   (also True for a flow's FIRST decision, because rules must be installed;
                   d["initial"] tells the two cases apart, router.route_changes counts only
                   real switches)
    d["reason"]    text for the event log
    d["link_costs"] {"s1-s4": 0.31, ...}  (None = down)
    d["events"]    [{"type", "from_path", "to_path", "reason", "timestamp", "flow"}]
                   route_change / link_down / link_up / congestion

The chain per call: snapshot -> link costs (cost.py) -> graph -> Dijkstra (dijkstra.py)
-> per-flow hysteresis (PathSelector). Everything returned is JSON-safe (infinite cost
is None). Pure Python: no Ryu or Mininet imports, so it is unit-tested anywhere.

Legacy interface (Week 1): AdaptiveRouter().decide(snapshot) on the 4-switch diamond,
returning path "A" or "B". It is kept, unchanged for its callers (controller/, monitoring
tests), as a thin wrapper around the general engine, so Dijkstra now makes that decision too.
"""
from datetime import datetime, timezone
from functools import lru_cache

from .cost import DEFAULT_WEIGHTS, check_weights, link_cost
from .dijkstra import INF, PathSelector
from .graph import (PATHS, all_path_costs, full_route, path_links, path_name_of,
                    topology_graph, topology_links)
from .topo import load_topology


def _utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _json_cost(value):
    """Round for JSON; infinity, NaN and None become None."""
    if value is None or value != value or value == INF:
        return None
    return round(value, 4)


def default_label(path):
    """How a path is written in reasons and events: s1-s4-s5."""
    return "-".join(path) if path else "none"


def index_snapshot(snapshot):
    """Return {link_id: link_metrics} from a snapshot dict or a bare list of links."""
    links = snapshot.get("links", []) if isinstance(snapshot, dict) else snapshot
    return {l.get("link"): l for l in links or [] if l.get("link")}


class _Flow:
    """What the router remembers about one flow between readings."""

    def __init__(self, src, dst, selector=None):
        self.src, self.dst = src, dst
        self.selector = selector
        self.current = None          # node list in use
        self.switches = 0
        self.last_status = {}        # link id -> last seen status


class FlowRouter:
    """Shared machinery of all routers: per-flow state, decision format, events.

    A subclass defines link_costs(by_id) (the weights the algorithm sees) and
    _select(flow, graph, src, dst) (which path to use).
    """

    name = "router"
    initial_reason = "initial route, lowest cost"

    def __init__(self, topo, events_scope="path"):
        if events_scope not in ("path", "all"):
            raise ValueError("events_scope must be 'path' or 'all'")
        self.topo = topo
        self._links = topology_links(topo)
        self._switches = {s if isinstance(s, str) else (s["id"] if isinstance(s, dict) else s.id)
                          for s in topo.switches}
        self.events_scope = events_scope
        self.label = default_label
        self.last_costs = {}         # raw link costs of the latest decide() (inf kept)
        self._flows = {}

    # -- state --------------------------------------------------------------
    @property
    def route_changes(self):
        """Number of path switches over all flows (the first path of a flow is not counted)."""
        return sum(f.switches for f in self._flows.values())

    def route_changes_for(self, flow_id):
        flow = self._flows.get(flow_id)
        return flow.switches if flow else 0

    def current_path(self, flow_id):
        """Node list the flow currently uses, or None before its first decision."""
        flow = self._flows.get(flow_id)
        return list(flow.current) if flow and flow.current else None

    def reset(self):
        """Forget all flows and hysteresis state (call between experiment runs)."""
        self._flows = {}
        self.last_costs = {}

    # -- to be provided by the subclass --------------------------------------
    def link_costs(self, by_id):            # pragma: no cover - abstract
        raise NotImplementedError

    def _new_flow(self, src, dst):
        return _Flow(src, dst)

    def _select(self, flow, graph, src, dst):   # pragma: no cover - abstract
        raise NotImplementedError

    # -- main entry point ---------------------------------------------------
    def decide(self, flow_id, src, dst, snapshot, now=None):
        """Process one metrics snapshot for one flow and return the decision dict."""
        if src not in self._switches or dst not in self._switches:
            raise ValueError("unknown switch in flow %s: %s -> %s" % (flow_id, src, dst))
        timestamp = now or (snapshot.get("timestamp") if isinstance(snapshot, dict) else None) \
            or _utc_now()
        by_id = index_snapshot(snapshot)
        costs = self.link_costs(by_id)
        self.last_costs = costs
        graph = topology_graph(self.topo, costs)

        flow = self._flows.get(flow_id)
        if flow is None or (flow.src, flow.dst) != (src, dst):
            flow = self._flows[flow_id] = self._new_flow(src, dst)

        sel = self._select(flow, graph, src, dst)
        if sel.path is not None:
            flow.current = list(sel.path)
        if sel.changed:
            flow.switches += 1

        reason = self._reason(sel, costs, by_id, src, dst)
        relevant = None
        if self.events_scope == "path":
            relevant = set(path_links(sel.old_path or [])) | set(path_links(sel.path or []))
        events = self._link_events(flow, flow_id, by_id, relevant, sel.path, timestamp)
        if sel.initial or sel.changed:
            events.append({"type": "route_change",
                           "from_path": self.label(sel.old_path) if sel.old_path else None,
                           "to_path": self.label(sel.path), "reason": reason,
                           "timestamp": timestamp, "flow": flow_id})

        return {
            "timestamp": timestamp,
            "router": self.name,
            "flow_id": flow_id, "src": src, "dst": dst,
            "path": list(sel.path) if sel.path else None,
            "cost": _json_cost(sel.cost) if sel.path else None,
            "changed": bool(sel.initial or sel.changed),
            "initial": bool(sel.initial),
            "from_path": list(sel.old_path) if sel.old_path else None,
            "reason": reason,
            "best_path": list(sel.best_path) if sel.best_path else None,
            "best_cost": _json_cost(sel.best_cost),
            "link_costs": {k: _json_cost(v) for k, v in costs.items()},
            "unmeasured_links": [l.id for l in self._links if l.id not in by_id],
            "events": events,
        }

    def decide_flows(self, flows, snapshot, now=None):
        """Decide several flows on the same snapshot.

        flows: {"F1": ("s1", "s11"), ...}. Returns {"F1": decision, ...}.
        """
        return {fid: self.decide(fid, src, dst, snapshot, now)
                for fid, (src, dst) in flows.items()}

    # -- text and events ----------------------------------------------------
    def worst_link_text(self, path, costs, by_id):
        """Readable summary of the most expensive link of a path (for reasons)."""
        links = path_links(path)
        if not links:
            return ""
        worst = max(links, key=lambda l: 1e9 if costs.get(l, INF) == INF else costs[l])
        m = by_id.get(worst)
        if m is None:
            return "no measurement for %s" % worst
        if str(m.get("status", "")).lower() == "down":
            return "link %s is down" % worst
        parts = []
        if m.get("loss_pct") is not None:
            parts.append("loss %.1f percent" % m["loss_pct"])
        if m.get("util") is not None:
            parts.append("utilization %.2f" % m["util"])
        if m.get("latency_ms") is not None:
            parts.append("latency %.0f ms" % m["latency_ms"])
        return "%s on %s" % (", ".join(parts), worst)

    def _reason(self, sel, costs, by_id, src, dst):
        L = self.label
        if sel.action == "initial":
            return self.initial_reason
        if sel.action == "no_route":
            if sel.path is None:
                return "no usable path from %s to %s" % (src, dst)
            return "no usable path from %s to %s; keeping path %s" % (src, dst, L(sel.path))
        if sel.action == "failover":
            return "path %s unavailable (%s); switched to path %s" % (
                L(sel.old_path), self.worst_link_text(sel.old_path, costs, by_id) or "no data",
                L(sel.path))
        if sel.action == "switch":
            return "path %s cost %.2f is above path %s cost %.2f (%s)" % (
                L(sel.old_path), sel.old_cost, L(sel.path), sel.cost,
                self.worst_link_text(sel.old_path, costs, by_id) or "no detail")
        if sel.action == "pending":
            return "keeping path %s (cheaper path %s found, confirming)" % (
                L(sel.path), L(sel.best_path))
        if sel.action == "cooldown":
            return "keeping path %s (cooling down after the last switch)" % L(sel.path)
        return "keeping path %s" % L(sel.path)

    def _link_events(self, flow, flow_id, by_id, relevant, path, timestamp):
        """Status transitions -> link_down / link_up / congestion events.

        The per-link status is tracked per flow; with events_scope "path" only links on
        the flow's old or new path produce an event, so one failure is reported once per
        flow that uses the link, not once per flow in the network.
        """
        events = []
        shown = self.label(path) if path else None
        for link in self._links:
            metrics = by_id.get(link.id)
            if metrics is None:
                continue
            status = str(metrics.get("status", "up")).lower()
            old = flow.last_status.get(link.id)
            flow.last_status[link.id] = status
            if old is None or old == status:
                continue
            if relevant is not None and link.id not in relevant:
                continue
            if status == "down":
                kind, text = "link_down", "link %s went down" % link.id
            elif old == "down":
                kind, text = "link_up", "link %s is back (%s)" % (link.id, status)
            elif status == "congested":
                kind = "congestion"
                text = "utilization %.2f and loss %.1f percent on %s" % (
                    metrics.get("util") or 0.0, metrics.get("loss_pct") or 0.0, link.id)
            else:
                continue            # congested -> up is not worth an event
            events.append({"type": kind, "from_path": shown, "to_path": shown,
                           "reason": text, "timestamp": timestamp, "flow": flow_id})
        return events


class RoutingEngine(FlowRouter):
    """Dijkstra on live composite link costs, with per-flow hysteresis.

    This is the adaptive router, and (with other weights) the latency_only router.
    weights: {"alpha", "beta", "gamma"} (default 0.4 / 0.4 / 0.2)
    margin, confirmations, cooldown: see routing.dijkstra.PathSelector
    params: cost-model reference constants (routing.cost.DEFAULT_PARAMS)
    A link with no measurement in the snapshot is assumed healthy (RTT = 2 x its
    nominal delay, no loss, no load) and is listed in d["unmeasured_links"].
    """

    name = "adaptive"

    def __init__(self, topo, weights=None, margin=0.20, confirmations=3, cooldown=0,
                 params=None, events_scope="path", name=None):
        super().__init__(topo, events_scope)
        self.weights = dict(DEFAULT_WEIGHTS if weights is None else weights)
        check_weights(self.weights)
        self.params = dict(params) if params else None
        self.margin, self.confirmations, self.cooldown = margin, confirmations, cooldown
        PathSelector(margin, confirmations, cooldown)        # validate the arguments now
        if name:
            self.name = name

    def _new_flow(self, src, dst):
        return _Flow(src, dst, PathSelector(self.margin, self.confirmations, self.cooldown))

    def prior_metrics(self, link):
        """Assumed metrics for a link with no measurement yet."""
        return {"link": link.id, "latency_ms": 2.0 * link.delay_ms, "loss_pct": 0.0,
                "util": 0.0, "status": "up"}

    def link_costs(self, by_id):
        return {l.id: link_cost(by_id.get(l.id) or self.prior_metrics(l),
                                self.weights, self.params)
                for l in self._links}

    def _select(self, flow, graph, src, dst):
        return flow.selector.update(graph, src, dst)


# ===========================================================================
# Legacy Week 1 interface: AdaptiveRouter on the 4-switch diamond.
# ===========================================================================
@lru_cache(maxsize=1)
def _diamond():
    return load_topology("diamond")


_LEGACY_FLOW = ("h1-h2", "s1", "s4")


class AdaptiveRouter:
    """Stateful diamond router used by the Week 1 controller. OWNER: Zainab Fatima

        router = AdaptiveRouter()
        decision = router.decide(snapshot)
        if decision["changed"]: ...reinstall rules for decision["path_name"]...

    It chains snapshot -> link costs -> graph -> Dijkstra -> per-flow hysteresis through
    the general RoutingEngine. The diamond has exactly two simple paths between s1 and
    s4, so the behaviour is the one described in the project guide: path "A" is
    s1-s2-s4, path "B" is s1-s3-s4, ties go to A.
    """

    def __init__(self, weights=None, margin=0.20, confirmations=3, cooldown=0):
        self._engine = RoutingEngine(_diamond(), weights=weights, margin=margin,
                                     confirmations=confirmations, cooldown=cooldown,
                                     events_scope="all")
        self._engine.label = lambda p: (path_name_of(p) or default_label(p)) if p else None
        self.weights = self._engine.weights
        self._previous = None
        self._changes = 0

    # -- state --------------------------------------------------------------
    @property
    def current(self):
        """Name of the path currently in use ("A"/"B") or None before the first reading."""
        return self._previous

    @property
    def route_changes(self):
        """Number of path switches so far (routing overhead metric)."""
        return self._changes

    def reset(self):
        """Forget all state (call between experiment runs)."""
        self._engine.reset()
        self._previous = None
        self._changes = 0

    # -- main entry point ---------------------------------------------------
    def decide(self, snapshot, now=None):
        """Process one metrics snapshot and return a decision dict:

        path_name   "A" or "B", the path traffic should use now
        path        ["h1", "s1", "s3", "s4", "h2"]
        cost        cost of that path (None if unusable)
        changed     True if path_name differs from the previous decision
        from_path   previous path name (None on the very first decision)
        reason      human-readable text for the events log
        best_path   Dijkstra's cheapest path name, ignoring hysteresis
        path_costs  {"A": 0.88, "B": 0.41}   (None = unusable)
        link_costs  {"s1-s2": 0.64, ...}     (None = down)
        events      [{"type", "from_path", "to_path", "reason", "timestamp"}]
                    link_down / link_up / congestion / route_change; the
                    controller adds the running "id".
        timestamp   ISO 8601 UTC
        """
        _, src, dst = _LEGACY_FLOW
        d = self._engine.decide(_LEGACY_FLOW[0], src, dst, snapshot, now)
        raw = self._engine.last_costs
        by_id = index_snapshot(snapshot)
        raw_path_costs = all_path_costs(raw)

        previous = self._previous
        chosen = path_name_of(d["path"]) if d["path"] else (previous or "A")
        changed = previous is not None and chosen != previous
        if changed:
            self._changes += 1
        self._previous = chosen

        if previous is None:
            reason = "initial route, lowest cost"
        elif changed:
            if raw_path_costs.get(previous, INF) == INF:
                reason = "path %s unavailable (%s); switched to path %s" % (
                    previous, self._engine.worst_link_text(PATHS[previous], raw, by_id)
                    or "no data", chosen)
            else:
                reason = "path %s cost %.2f is above path %s cost %.2f (%s)" % (
                    previous, raw_path_costs[previous], chosen, raw_path_costs[chosen],
                    self._engine.worst_link_text(PATHS[previous], raw, by_id) or "no detail")
        else:
            reason = "keeping path %s" % chosen

        events = []
        for e in d["events"]:
            if e["type"] == "route_change":
                continue
            e = {k: v for k, v in e.items() if k != "flow"}
            e["from_path"] = e["to_path"] = chosen
            events.append(e)
        if previous is None or changed:
            events.append({"type": "route_change", "from_path": previous,
                           "to_path": chosen, "reason": reason,
                           "timestamp": d["timestamp"]})

        return {
            "timestamp": d["timestamp"],
            "path_name": chosen,
            "path": full_route(chosen),
            "cost": _json_cost(raw_path_costs.get(chosen)),
            "changed": changed,
            "from_path": previous,
            "reason": reason,
            "best_path": path_name_of(d["best_path"]) if d["best_path"] else None,
            "path_costs": {k: _json_cost(v) for k, v in raw_path_costs.items()},
            "link_costs": {k: _json_cost(v) for k, v in raw.items()},
            "events": events,
        }

    def route_object(self, decision, mode="adaptive"):
        """Format a decision as the 'Route' object from docs/api_contract.md."""
        return {"timestamp": decision["timestamp"], "mode": mode,
                "path": decision["path"], "path_name": decision["path_name"],
                "cost": decision["cost"]}
