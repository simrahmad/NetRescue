"""Ryu app: routing on any topology, one route per flow.  OWNER: Simrah

A thin shell around controller/core.py. This file only talks OpenFlow and runs the metrics
feed; the decisions (which router, which path, which rules changed) are made in the pure
ControllerCore, which is unit-tested without Ryu.

What it does
  * loads the topology (NETRESCUE_TOPO, default isp11) and the flows (NETRESCUE_FLOWS, default
    F1 h1->h11, F2 h3->h10, F3 h2->h8)
  * when a switch connects: wipes its flow table, then installs, by priority
        5   hop-count routes to every host (default routes, see flow_install.default_rules)
        10  the route rules of every flow (destination IP -> output port)
        20  M3's static probe rules (DSCP-marked ICMP pinned to a port), if any
  * on every metrics snapshot: asks the selected router for a decision per flow and sends
    ONLY the rules that changed, downstream first (a reroute of one flow never touches
    another flow's rules)
  * serves the REST API (controller/api.py); POST /mode switches the router

Metrics input
  * live: the file written by monitoring/publisher.py (NETRESCUE_METRICS_FILE, default
    /tmp/netrescue/metrics.json). A new reading is processed when the file changed.
  * development: NETRESCUE_DEV_FEED=/tmp/netrescue_feed.json, written by controller/dev_feed.py;
    re-read every second and every read counts as one reading (hysteresis needs several).
  * or POST /metrics.

Environment: NETRESCUE_TOPO, NETRESCUE_FLOWS, NETRESCUE_ROUTER (start-up router, default
adaptive), NETRESCUE_METRICS_FILE, NETRESCUE_DEV_FEED.

Run (from the repo root):  make adaptive   |  make controller   |  make adaptive-dev
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))      # so "routing", "topology" and "controller" import

from ryu.base import app_manager
from ryu.app.wsgi import WSGIApplication
from ryu.controller import ofp_event
from ryu.controller.handler import (CONFIG_DISPATCHER, DEAD_DISPATCHER,
                                    MAIN_DISPATCHER, set_ev_cls)
from ryu.lib import hub
from ryu.ofproto import ofproto_v1_3

from controller import flow_install
from controller.api import NetRescueApi
from controller.core import DEFAULT_ROUTER, ControllerCore, read_snapshot_file
from controller.probes import load_probe_rules
from topology.loader import load_topology

ETH_TYPE_IPV4 = 0x0800
IP_PROTO_ICMP = 1
DEFAULT_PRIORITY = 5
ROUTE_PRIORITY = 10
PROBE_PRIORITY = 20
FEED_INTERVAL_S = 1.0
DEFAULT_METRICS_FILE = "/tmp/netrescue/metrics.json"


class AdaptiveController(app_manager.RyuApp):
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]
    _CONTEXTS = {"wsgi": WSGIApplication}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        topo = load_topology()                              # NETRESCUE_TOPO or isp11
        flows = None
        if os.environ.get("NETRESCUE_FLOWS"):
            flows = flow_install.parse_flows(os.environ["NETRESCUE_FLOWS"], topo)
        self.core = ControllerCore(
            topo, flows=flows,
            router=os.environ.get("NETRESCUE_ROUTER") or DEFAULT_ROUTER,
            probe_rules=load_probe_rules(topo))
        self.datapaths = {}                 # switch name ("s4") -> datapath
        self.logger.info("topology %s: %d switches, %d links; flows %s; router %s; %d probe rule(s)",
                         topo.name, len(topo.switches), len(topo.links),
                         ", ".join("%s %s->%s" % (f.id, f.src, f.dst) for f in self.core.flows),
                         self.core.mode, len(self.core.probe_rules))

        kwargs["wsgi"].register(NetRescueApi, {"app": self})     # REST API, always on
        dev_feed = os.environ.get("NETRESCUE_DEV_FEED")
        if dev_feed:
            self.logger.info("Dev feed enabled: reading %s every %.1f s", dev_feed, FEED_INTERVAL_S)
            hub.spawn(self._feed_loop, dev_feed, False)
        else:
            path = os.environ.get("NETRESCUE_METRICS_FILE", DEFAULT_METRICS_FILE)
            self.logger.info("Reading live metrics from %s", path)
            hub.spawn(self._feed_loop, path, True)

    # ------------------------------------------------------------------ switches
    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def on_switch_features(self, ev):
        """A switch connected: clear it and install default, route and probe rules."""
        dp = ev.msg.datapath
        name = self.core.topo.switch_for_dpid(dp.id)
        if name is None:
            self.logger.warning("datapath %s is not in topology %s; ignored", dp.id,
                                self.core.topo.name)
            return
        self.datapaths[name] = dp
        self._clear_flows(dp)
        rules = self.core.rules_for_switch(name)
        for ip, port in rules["defaults"]:
            self._send_rule(dp, ip, port, DEFAULT_PRIORITY)
        for ip, port in rules["routes"]:
            self._send_rule(dp, ip, port, ROUTE_PRIORITY)
        for ip, dscp, port in rules["probes"]:
            self._send_probe_rule(dp, ip, dscp, port)
        self.logger.info("%s connected: %d default, %d route, %d probe rule(s)", name,
                         len(rules["defaults"]), len(rules["routes"]), len(rules["probes"]))

    @set_ev_cls(ofp_event.EventOFPStateChange, [MAIN_DISPATCHER, DEAD_DISPATCHER])
    def on_state_change(self, ev):
        if ev.state == DEAD_DISPATCHER and ev.datapath is not None:
            for name, dp in list(self.datapaths.items()):
                if dp is ev.datapath or dp.id == ev.datapath.id:
                    del self.datapaths[name]
                    self.logger.info("%s disconnected", name)

    def _clear_flows(self, dp):
        """Delete every flow of the switch (a clean start after a reconnect or a re-run)."""
        ofp, parser = dp.ofproto, dp.ofproto_parser
        dp.send_msg(parser.OFPFlowMod(datapath=dp, table_id=ofp.OFPTT_ALL,
                                      command=ofp.OFPFC_DELETE, out_port=ofp.OFPP_ANY,
                                      out_group=ofp.OFPG_ANY, match=parser.OFPMatch()))

    def _send_rule(self, dp, ip, port, priority=ROUTE_PRIORITY):
        """Add (or overwrite) the rule 'IPv4 to ip -> output port'."""
        ofp, parser = dp.ofproto, dp.ofproto_parser
        match = parser.OFPMatch(eth_type=ETH_TYPE_IPV4, ipv4_dst=ip)
        actions = [parser.OFPActionOutput(port)]
        inst = [parser.OFPInstructionActions(ofp.OFPIT_APPLY_ACTIONS, actions)]
        dp.send_msg(parser.OFPFlowMod(datapath=dp, priority=priority,
                                      match=match, instructions=inst))

    def _send_probe_rule(self, dp, ip, dscp, port):
        """Pin ICMP with this DSCP value to one output port (highest priority)."""
        ofp, parser = dp.ofproto, dp.ofproto_parser
        match = parser.OFPMatch(eth_type=ETH_TYPE_IPV4, ip_proto=IP_PROTO_ICMP,
                                ipv4_dst=ip, ip_dscp=dscp)
        actions = [parser.OFPActionOutput(port)]
        inst = [parser.OFPInstructionActions(ofp.OFPIT_APPLY_ACTIONS, actions)]
        dp.send_msg(parser.OFPFlowMod(datapath=dp, priority=PROBE_PRIORITY,
                                      match=match, instructions=inst))

    def _apply_changes(self, changes):
        """Send the changed route rules to the switches that are connected. A switch that
        connects later gets the full current table from rules_for_switch()."""
        for sw, ip, port in changes:
            dp = self.datapaths.get(sw)
            if dp is not None:
                self._send_rule(dp, ip, port)
            self.logger.info("rule on %s: traffic to %s -> port %s", sw, ip, port)

    # ------------------------------------------------------------------- routing
    def handle_snapshot(self, snapshot):
        """Process one metrics snapshot. Returns {flow_id: decision}.

        Raises ValueError for a snapshot that does not match the topology."""
        result = self.core.handle_snapshot(snapshot)
        for flow_id, d in result.decisions.items():
            if d["changed"] and not d["initial"]:
                self.logger.info("ROUTE CHANGE %s: %s -> %s: %s", flow_id,
                                 "-".join(d["from_path"] or []), "-".join(d["path"]), d["reason"])
        self._apply_changes(result.changes)
        return result.decisions

    def set_mode(self, mode, **params):
        """Switch router (hopcount, ospf_static, latency_only, adaptive; or "baseline").
        Resets routing state and puts the flows on their starting paths."""
        self._apply_changes(self.core.set_mode(mode, **params))
        self.logger.info("mode set to %s %s", self.core.mode, self.core.router_params or "")

    def get_state(self):
        """Everything the REST API needs."""
        return self.core.get_state()

    # --------------------------------------------------------------- metrics feed
    def _feed_loop(self, path, only_when_changed):
        """Read a snapshot file once per second. A live file is processed only when it has
        changed since the last read (one reading per publication); the dev feed file is
        processed every time."""
        last_stamp, last_error = None, None
        while True:
            try:
                stamp = os.stat(path).st_mtime_ns
                if not (only_when_changed and stamp == last_stamp):
                    last_stamp = stamp
                    snapshot = read_snapshot_file(path)
                    if snapshot is not None:
                        self.handle_snapshot(snapshot)
                last_error = None
            except FileNotFoundError:
                pass
            except Exception as exc:                      # keep the loop alive
                if str(exc) != last_error:
                    self.logger.warning("metrics feed error: %s", exc)
                    last_error = str(exc)
            hub.sleep(FEED_INTERVAL_S)
