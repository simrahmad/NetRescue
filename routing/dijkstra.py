"""Dijkstra's algorithm and per-flow path selection with hysteresis.  OWNER: Zainab Fatima

shortest_path()  - the decision-maker: cheapest path on a general graph, O(E log V).
PathSelector     - one per flow. Every reading it asks Dijkstra for the best path,
                   re-evaluates the cost of the path currently in use with the current
                   link costs, and switches only when it is worth it (margin,
                   confirmations, cooldown). A path with a failed link is replaced
                   immediately.

Unit-test this file with fake graphs BEFORE it touches Mininet
(tests/test_routing.py, tests/test_routing_engine.py, tests/test_dijkstra_correctness.py).
"""
import heapq
import math
import re
from collections import namedtuple
from functools import lru_cache

INF = float("inf")

_NUM = re.compile(r"(\d+)")


@lru_cache(maxsize=1 << 16)
def natural_key(node):
    """Sort key where s2 < s10 (plain string order puts s10 first).

    Used for every tie-break so results are deterministic and independent of
    dictionary insertion order. Cached: switch names repeat on every call.
    """
    return tuple((0, int(part)) if part.isdigit() else (1, part)
                 for part in _NUM.split(str(node)) if part != "")


def _usable(weight):
    """An edge exists only if its cost is a finite number (inf / None / NaN = absent)."""
    return weight is not None and weight == weight and weight != INF


def _check_costs(graph):
    """Raise ValueError if ANY edge has a negative cost (also edges far from the route)."""
    try:
        negative = any(w < 0 for edges in graph.values() for w in edges.values())
    except TypeError:                        # None costs: use the slow, explicit loop
        negative = any(w is not None and w < 0 for edges in graph.values() for w in edges.values())
    if negative:
        for node, edges in graph.items():
            for neighbor, weight in edges.items():
                if weight is not None and weight < 0:
                    raise ValueError("negative link cost on %s-%s" % (node, neighbor))


def single_source(graph, src, dst=None):
    """Dijkstra from src. Return (dist, pred) dicts for every node reached.

    graph: {node: {neighbor: cost}}. Edges with infinite, None or NaN cost are
    treated as absent; a negative cost raises ValueError. If dst is given the search
    stops as soon as dst's cost is final (nodes cheaper than dst are all settled).

    Ties: when two predecessors give the same cost the one with the lower natural
    key is kept (s2 before s10), so equal-cost paths always resolve the same way.
    """
    _check_costs(graph)
    dist = {src: 0.0}
    pred = {src: None}
    done = set()
    heap = [(0.0, natural_key(src), src)]
    pop, push, key = heapq.heappop, heapq.heappush, natural_key
    while heap:
        cost, _, node = pop(heap)
        if node in done:
            continue
        if dst is not None and cost > dist.get(dst, INF):
            break                                   # dst is final; nothing cheaper is left
        done.add(node)
        for neighbor, weight in graph.get(node, {}).items():
            if weight is None or weight != weight or weight == INF or neighbor in done:
                continue
            new_cost = cost + weight
            old = dist.get(neighbor, INF)
            if new_cost < old:
                dist[neighbor] = new_cost
                pred[neighbor] = node
                push(heap, (new_cost, key(neighbor), neighbor))
            elif new_cost == old and key(node) < key(pred[neighbor]):
                pred[neighbor] = node               # deterministic tie-break
    return dist, pred


def _trace(pred, dst):
    path = []
    node = dst
    while node is not None:
        path.append(node)
        node = pred[node]
    path.reverse()
    return path


def shortest_path(graph, src, dst):
    """Return (cost, [nodes]) for the cheapest path, or (inf, []) if none.

    graph: {node: {neighbor: cost}} as built by routing.graph.build_graph.
    Edges with infinite (or NaN) cost are treated as absent, so a failed link is
    never used. Equal-cost paths are resolved deterministically (see single_source).
    """
    if src not in graph or dst not in graph:
        return INF, []
    if src == dst:
        _check_costs(graph)
        return 0.0, [src]
    dist, pred = single_source(graph, src, dst)
    if dst not in dist:
        return INF, []
    return dist[dst], _trace(pred, dst)


def path_weight(graph, nodes):
    """Sum of the edge costs along a node path in `graph`; infinity if any edge is
    missing or unusable (a path over a failed link is worth infinity)."""
    total = 0.0
    for a, b in zip(nodes, nodes[1:]):
        weight = graph.get(a, {}).get(b)
        if not _usable(weight):
            return INF
        total += weight
    return total


# What PathSelector.update() returns.
#   path        the path to use now (list of nodes) or None if the flow has no route yet
#   cost        its cost under the current link costs (inf if unusable)
#   best_path / best_cost   Dijkstra's answer, ignoring hysteresis
#   changed     True if `path` differs from the previous one (never True on the first path)
#   initial     True for the first path chosen for this flow
#   action      initial | hold | pending | cooldown | switch | failover | no_route
#   old_path / old_cost     the path in use before this reading and what it costs now
Selection = namedtuple("Selection", "path cost best_path best_cost changed initial "
                                    "action old_path old_cost")


class PathSelector:
    """Per-flow hysteresis around Dijkstra.

    Each reading (update call):
      1. Dijkstra finds the best path and its cost.
      2. The path currently in use is re-evaluated with the SAME current link costs.
      3. Switch only if the best path is cheaper than the current one by at least
         `margin` (0.20 = 20 percent) for `confirmations` readings in a row, and
         `cooldown` readings have passed since the last switch.
      4. If the current path contains a failed link (infinite cost) switch at once to
         the best path: no margin, no confirmations, no cooldown.

    The condition that is counted is "the best path beats the current path by the
    margin", not "the same path wins every time", so a flickering choice between
    two good alternatives cannot block a needed switch. The switch goes to the best
    path of the last reading.

    cooldown: readings to wait after a switch before another cost-based switch
              (0 = off). Failover ignores it.
    """

    def __init__(self, margin=0.20, confirmations=3, cooldown=0):
        if not 0 <= margin < 1:
            raise ValueError("margin must be in [0, 1)")
        if confirmations < 1:
            raise ValueError("confirmations must be >= 1")
        if cooldown < 0:
            raise ValueError("cooldown must be >= 0")
        self.margin = margin
        self.confirmations = confirmations
        self.cooldown = cooldown
        self.reset()

    def reset(self):
        """Forget all state (call between experiment runs)."""
        self.current = None          # node list of the path in use
        self.switches = 0            # path changes after the first path (routing overhead)
        self._streak = 0
        self._since_switch = self.cooldown

    def _switch_to(self, path):
        self.current = list(path)
        self.switches += 1
        self._streak = 0
        self._since_switch = 0

    def update(self, graph, src, dst):
        """Process one reading. graph holds the current link costs. Returns a Selection."""
        best_cost, best_path = shortest_path(graph, src, dst)
        self._since_switch += 1
        old_path = self.current

        if old_path is None:                                    # first reading
            if not best_path:
                return Selection(None, INF, [], INF, False, False, "no_route", None, INF)
            self.current = list(best_path)
            return Selection(list(best_path), best_cost, best_path, best_cost,
                             False, True, "initial", None, INF)

        old_cost = path_weight(graph, old_path)
        if not best_path:                                       # nothing usable at all
            self._streak = 0
            return Selection(list(old_path), old_cost, [], INF, False, False,
                             "no_route", old_path, old_cost)

        if old_cost == INF:                                     # current path failed
            self._switch_to(best_path)
            return Selection(list(best_path), best_cost, best_path, best_cost,
                             True, False, "failover", old_path, old_cost)

        def keep(action):
            return Selection(list(old_path), old_cost, best_path, best_cost,
                             False, False, action, old_path, old_cost)

        if best_path == old_path or not best_cost < old_cost * (1 - self.margin):
            self._streak = 0
            return keep("hold")
        if self._since_switch <= self.cooldown:
            self._streak = 0
            return keep("cooldown")
        self._streak += 1
        if self._streak < self.confirmations:
            return keep("pending")
        self._switch_to(best_path)
        return Selection(list(best_path), best_cost, best_path, best_cost,
                         True, False, "switch", old_path, old_cost)
