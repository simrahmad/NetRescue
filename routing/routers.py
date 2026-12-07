"""The four routers compared in the study.  OWNER: Zainab Fatima

    router = make_router("adaptive", topo, **params)   # hopcount | ospf_static | latency_only | adaptive
    d = router.decide(flow_id, src_switch, dst_switch, snapshot)

All four return the same decision dict (see routing/engine.py), so the controller and
the experiment runner treat them identically and only the algorithm differs.

  name          algorithm                                      reacts to
  ------------  ---------------------------------------------  -------------------------
  hopcount      BFS, fewest hops (static)                      nothing (like the Week 1
                                                               baseline) unless
                                                               react_to_failure=True
  ospf_static   Dijkstra, cost = ref_bw / link capacity        link failures (OSPF
                (static)                                       re-converges around them)
  latency_only  Dijkstra, cost = live latency, same            live latency
                hysteresis as adaptive
  adaptive      Dijkstra, composite cost (latency, loss,       latency, loss, load,
                utilization), hysteresis                       failures

Design choices (state them in the report):
  * latency_only uses the SAME hysteresis settings as adaptive, so the only difference
    between the two is the cost function: it isolates what the loss and utilization
    terms add.
  * ospf_static avoids links that are reported down. Real OSPF re-converges around a
    failure, so a baseline that kept sending into a dead link would be a strawman. Its
    weights never depend on load, delay or loss: that is what "static" means. Pass
    react_to_failure=False to get a router that never reroutes.
  * hopcount defaults to react_to_failure=False because it models the project guide's
    baseline (fixed forwarding rules, no failover).
"""
from collections import deque

from .dijkstra import INF, Selection, natural_key, path_weight, shortest_path
from .engine import FlowRouter, RoutingEngine

ROUTER_NAMES = ("hopcount", "ospf_static", "latency_only", "adaptive")

LATENCY_ONLY_WEIGHTS = {"alpha": 1.0, "beta": 0.0, "gamma": 0.0}


def bfs_path(graph, src, dst):
    """Fewest-hop path. Return (hops, [nodes]) or (inf, []) if unreachable.

    Edges with infinite, None or NaN cost are absent; other costs are ignored (every
    edge counts as one hop). Neighbours are visited in natural order (s2 before s10),
    so ties resolve the same way every time.
    """
    if src not in graph or dst not in graph:
        return INF, []
    if src == dst:
        return 0.0, [src]
    pred = {src: None}
    queue = deque([src])
    while queue:
        node = queue.popleft()
        for neighbor in sorted(graph[node], key=natural_key):
            weight = graph[node][neighbor]
            if neighbor in pred or weight is None or weight != weight or weight == INF:
                continue
            pred[neighbor] = node
            if neighbor == dst:
                path = []
                while neighbor is not None:
                    path.append(neighbor)
                    neighbor = pred[neighbor]
                path.reverse()
                return float(len(path) - 1), path
            queue.append(neighbor)
    return INF, []


class StaticRouter(FlowRouter):
    """A router whose link weights never depend on measurements.

    The path is recomputed on every reading, but because the weights are fixed it only
    changes when a link goes down or comes back (and only if react_to_failure is on).
    """

    initial_reason = "initial route, lowest static cost"

    def __init__(self, topo, react_to_failure=True, events_scope="path", name=None):
        super().__init__(topo, events_scope)
        self.react_to_failure = react_to_failure
        if name:
            self.name = name

    def static_weight(self, link):          # pragma: no cover - abstract
        raise NotImplementedError

    def _best(self, graph, src, dst):       # pragma: no cover - abstract
        raise NotImplementedError

    def link_costs(self, by_id):
        costs = {}
        for link in self._links:
            metrics = by_id.get(link.id)
            down = metrics is not None and str(metrics.get("status", "up")).lower() == "down"
            costs[link.id] = INF if (down and self.react_to_failure) else self.static_weight(link)
        return costs

    def _select(self, flow, graph, src, dst):
        best_cost, best = self._best(graph, src, dst)
        old = flow.current
        if old is None:
            if not best:
                return Selection(None, INF, [], INF, False, False, "no_route", None, INF)
            return Selection(list(best), best_cost, best, best_cost, False, True,
                             "initial", None, INF)
        old_cost = path_weight(graph, old)
        if not best:
            return Selection(list(old), old_cost, [], INF, False, False, "no_route",
                             old, old_cost)
        if best == old:
            return Selection(list(old), old_cost, best, best_cost, False, False,
                             "hold", old, old_cost)
        action = "failover" if old_cost == INF else "switch"
        return Selection(list(best), best_cost, best, best_cost, True, False, action,
                         old, old_cost)

    def _reason(self, sel, costs, by_id, src, dst):
        if sel.action == "switch":
            return "topology changed: static best path is now %s (was %s)" % (
                self.label(sel.path), self.label(sel.old_path))
        return super()._reason(sel, costs, by_id, src, dst)


class HopCountRouter(StaticRouter):
    """BFS, fewest hops. Every link weighs 1, so d["cost"] is the hop count."""

    name = "hopcount"
    initial_reason = "initial route, fewest hops"

    def __init__(self, topo, react_to_failure=False, events_scope="path"):
        super().__init__(topo, react_to_failure, events_scope)

    def static_weight(self, link):
        return 1.0

    def _best(self, graph, src, dst):
        return bfs_path(graph, src, dst)


class OspfStaticRouter(StaticRouter):
    """Dijkstra with cost = reference bandwidth / link capacity (OSPF's default rule).

    ref_bw_mbps defaults to 100, the classic OSPF reference: a 20 Mbit/s link costs 5 and
    a 10 Mbit/s link costs 10. Only the ratio matters for the choice of path.
    """

    name = "ospf_static"

    def __init__(self, topo, ref_bw_mbps=100.0, react_to_failure=True, events_scope="path"):
        if ref_bw_mbps <= 0:
            raise ValueError("ref_bw_mbps must be positive")
        super().__init__(topo, react_to_failure, events_scope)
        self.ref_bw_mbps = float(ref_bw_mbps)

    def static_weight(self, link):
        return self.ref_bw_mbps / link.bw_mbps

    def _best(self, graph, src, dst):
        return shortest_path(graph, src, dst)


def make_router(name, topo, **params):
    """Create a router by name. params are passed to the router's constructor:

      hopcount      react_to_failure=False, events_scope="path"
      ospf_static   ref_bw_mbps=100.0, react_to_failure=True, events_scope="path"
      latency_only  margin=0.20, confirmations=3, cooldown=0, params=None, events_scope="path"
      adaptive      weights=None (0.4/0.4/0.2), margin, confirmations, cooldown, params, events_scope
    """
    if name == "hopcount":
        return HopCountRouter(topo, **params)
    if name == "ospf_static":
        return OspfStaticRouter(topo, **params)
    if name == "latency_only":
        if "weights" in params:
            raise TypeError("latency_only has fixed weights; use 'adaptive' to choose weights")
        return RoutingEngine(topo, weights=LATENCY_ONLY_WEIGHTS, name="latency_only", **params)
    if name == "adaptive":
        return RoutingEngine(topo, name="adaptive", **params)
    raise ValueError("unknown router %r (choose from %s)" % (name, ", ".join(ROUTER_NAMES)))
