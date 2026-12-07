"""Correctness evidence for routing/dijkstra.py.  OWNER: Zainab

Each method catches a different kind of bug (brief, section 6.5):

  1. reference comparison  our shortest_path vs networkx.dijkstra_path_length on thousands
                           of random graphs, including failed (infinite-cost) links
  2. exhaustive check      graphs of up to 8 nodes: enumerate EVERY simple path, the
                           minimum must equal Dijkstra's cost
  3. second algorithm      Bellman-Ford (networkx.bellman_ford_path_length)
  4. properties            valid edges, simple path, cost = sum of its edges, triangle
                           inequality, symmetry, optimal substructure, determinism
  5. edge cases            src == dst, disconnected, all edges infinite, zero-cost edges,
                           negative cost, NaN/None costs, unknown nodes, directed graphs

Run under pytest (make test), or print the results table for the report:

    python tests/test_dijkstra_correctness.py [--out docs/report/data/correctness_results.md]
"""
import itertools
import math
import os
import random
import sys

import networkx as nx
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from routing.dijkstra import natural_key, path_weight, shortest_path, single_source  # noqa: E402

INF = float("inf")
TOL = 1e-9


# ----------------------------------------------------------------- generators
def brief_graph(t):
    """The generator from the brief (section 6.5): 4..40 nodes, 8 percent failed links."""
    rnd = random
    n = rnd.randint(4, 40)
    G = nx.gnp_random_graph(n, rnd.uniform(0.1, 0.5), seed=t)
    g = {}
    for u, v in G.edges():
        w = round(rnd.uniform(0.01, 1), 4)
        if rnd.random() < 0.08:
            w = INF
        G[u][v]["weight"] = w
        g.setdefault("s%d" % u, {})["s%d" % v] = w
        g.setdefault("s%d" % v, {})["s%d" % u] = w
    for u in G.nodes():                       # isolated nodes still exist in the graph
        g.setdefault("s%d" % u, {})
    return n, G, g


def small_graph(rnd, n, integer_weights=False):
    """Random undirected graph on s0..s(n-1) as (dict graph, finite-edge nx graph)."""
    p = rnd.uniform(0.2, 0.9)
    g = {"s%d" % i: {} for i in range(n)}
    H = nx.Graph()
    H.add_nodes_from(range(n))
    for u, v in itertools.combinations(range(n), 2):
        if rnd.random() > p:
            continue
        if integer_weights:
            w = float(rnd.randint(0, 4))          # zero-cost edges and many equal-cost ties
        else:
            w = round(rnd.uniform(0.01, 1), 4)
        if rnd.random() < 0.1:
            w = INF
        g["s%d" % u]["s%d" % v] = w
        g["s%d" % v]["s%d" % u] = w
        if w != INF:
            H.add_edge(u, v, weight=w)
    return g, H


def edges_of(path):
    return list(zip(path, path[1:]))


def path_is_valid(g, path, src, dst, cost):
    """The returned path really exists, is simple, and its cost is the sum of its edges."""
    if path[0] != src or path[-1] != dst or len(set(path)) != len(path):
        return False
    total = 0.0
    for a, b in edges_of(path):
        w = g.get(a, {}).get(b)
        if w is None or w == INF or math.isnan(w):
            return False
        total += w
    return abs(total - cost) <= TOL


def same_cost(c, ref):
    return c == INF if ref == INF else abs(c - ref) <= TOL


# ------------------------------------------------------------------- checks
def check_networkx(n_graphs=2000, seed=1):
    """Method 1. Returns (graphs checked, mismatches). Same procedure as the brief."""
    random.seed(seed)
    bad = 0
    for t in range(n_graphs):
        n, G, g = brief_graph(t)
        H = nx.Graph([(u, v, d) for u, v, d in G.edges(data=True) if d["weight"] != INF])
        c, path = shortest_path(g, "s0", "s%d" % (n - 1))
        try:
            ref = nx.dijkstra_path_length(H, 0, n - 1)
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            ref = INF
        if not same_cost(c, ref) or (path and not path_is_valid(g, path, "s0", "s%d" % (n - 1), c)):
            bad += 1
    return n_graphs, bad


def check_networkx_all_pairs(n_graphs=300, seed=2):
    """Method 1b. Every source and every target, via single_source(), against NetworkX."""
    rnd = random.Random(seed)
    pairs = bad = 0
    for _ in range(n_graphs):
        n = rnd.randint(4, 30)
        g, H = small_graph(rnd, n)
        for s in range(n):
            dist, _ = single_source(g, "s%d" % s)
            ref = nx.single_source_dijkstra_path_length(H, s)
            for t in range(n):
                pairs += 1
                got = dist.get("s%d" % t, INF)
                if not same_cost(got, ref.get(t, INF)):
                    bad += 1
    return pairs, bad


def simple_path_minimum(g, src, dst):
    """Exhaustive search: the cheapest simple path by trying every one of them."""
    best = INF

    def dfs(node, seen, cost):
        nonlocal best
        if cost >= best and best != INF and cost > best:
            return
        if node == dst:
            best = min(best, cost)
            return
        for nb, w in g[node].items():
            if nb in seen or w == INF:
                continue
            seen.add(nb)
            dfs(nb, seen, cost + w)
            seen.discard(nb)
    dfs(src, {src}, 0.0)
    return best


def check_brute_force(n_graphs=1500, seed=3):
    """Method 2. Up to 8 nodes, every simple path enumerated. Returns (pairs, mismatches)."""
    rnd = random.Random(seed)
    pairs = bad = 0
    for i in range(n_graphs):
        n = rnd.randint(2, 8)
        g, _ = small_graph(rnd, n, integer_weights=(i % 3 == 0))
        src, dst = rnd.sample(["s%d" % k for k in range(n)], 2)
        pairs += 1
        c, path = shortest_path(g, src, dst)
        ref = simple_path_minimum(g, src, dst)
        if not same_cost(c, ref) or (path and not path_is_valid(g, path, src, dst, c)):
            bad += 1
    return pairs, bad


def check_bellman_ford(n_graphs=1000, seed=4):
    """Method 3. An independent algorithm (Bellman-Ford) must agree. Returns (graphs, mismatches)."""
    rnd = random.Random(seed)
    bad = 0
    for _ in range(n_graphs):
        n = rnd.randint(4, 40)
        g, H = small_graph(rnd, n)
        src, dst = rnd.sample(range(n), 2)
        c, _ = shortest_path(g, "s%d" % src, "s%d" % dst)
        try:
            ref = nx.bellman_ford_path_length(H, src, dst)
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            ref = INF
        if not same_cost(c, ref):
            bad += 1
    return n_graphs, bad


def check_properties(n_graphs=400, seed=5):
    """Method 4. Returns {property: violations}."""
    rnd = random.Random(seed)
    viol = dict.fromkeys(["valid_path", "triangle_inequality", "symmetry",
                          "optimal_substructure", "deterministic_under_reordering",
                          "off_path_increase_keeps_path"], 0)
    for i in range(n_graphs):
        n = rnd.randint(4, 25)
        g, _ = small_graph(rnd, n, integer_weights=(i % 2 == 0))
        nodes = ["s%d" % k for k in range(n)]
        src, dst = rnd.sample(nodes, 2)
        c, path = shortest_path(g, src, dst)
        # valid path
        if path and not path_is_valid(g, path, src, dst, c):
            viol["valid_path"] += 1
        if not path and c != INF:
            viol["valid_path"] += 1
        # triangle inequality d(u,w) <= d(u,v) + d(v,w)
        d_src, _ = single_source(g, src)
        mid = rnd.choice(nodes)
        d_mid, _ = single_source(g, mid)
        for w in nodes:
            if d_src.get(w, INF) > d_src.get(mid, INF) + d_mid.get(w, INF) + TOL:
                viol["triangle_inequality"] += 1
        # symmetry (undirected graph)
        c_back, _ = shortest_path(g, dst, src)
        if not same_cost(c, c_back):
            viol["symmetry"] += 1
        # optimal substructure: every prefix of a shortest path is itself a shortest path
        for k in range(1, len(path)):
            if abs(path_weight(g, path[:k + 1]) - d_src[path[k]]) > TOL:
                viol["optimal_substructure"] += 1
        # determinism: same answer on repeat and when the graph is built in another order
        shuffled = {}
        for u in rnd.sample(nodes, n):
            items = list(g[u].items())
            rnd.shuffle(items)
            shuffled[u] = dict(items)
        if shortest_path(g, src, dst) != (c, path) or shortest_path(shuffled, src, dst) != (c, path):
            viol["deterministic_under_reordering"] += 1
        # raising the cost of an edge that is NOT on the path cannot change the answer
        if path:
            on_path = {frozenset(e) for e in edges_of(path)}
            off = [(u, v) for u in g for v in g[u] if frozenset((u, v)) not in on_path
                   and g[u][v] != INF]
            if off:
                u, v = rnd.choice(off)
                g2 = {a: dict(b) for a, b in g.items()}
                g2[u][v] = g2[v][u] = g[u][v] + rnd.uniform(0.1, 5)
                if shortest_path(g2, src, dst) != (c, path):
                    viol["off_path_increase_keeps_path"] += 1
    return n_graphs, viol


def check_edge_cases():
    """Method 5. Returns a list of (case, passed)."""
    inf = INF
    results = []

    def case(name, ok):
        results.append((name, bool(ok)))
    case("source equals destination", shortest_path({"a": {}}, "a", "a") == (0.0, ["a"]))
    case("disconnected graph", shortest_path({"a": {}, "b": {}}, "a", "b") == (inf, []))
    case("all edges infinite", shortest_path({"a": {"b": inf}, "b": {"a": inf}}, "a", "b") == (inf, []))
    case("zero-cost edges", shortest_path({"a": {"b": 0.0}, "b": {"a": 0.0, "c": 0.0},
                                           "c": {"b": 0.0}}, "a", "c") == (0.0, ["a", "b", "c"]))
    case("zero-cost cycle terminates", shortest_path(
        {"a": {"b": 0.0, "c": 0.0}, "b": {"a": 0.0, "c": 0.0, "d": 1.0},
         "c": {"a": 0.0, "b": 0.0, "d": 1.0}, "d": {"b": 1.0, "c": 1.0}}, "a", "d")[0] == 1.0)
    try:
        shortest_path({"a": {"b": -1.0}, "b": {"a": -1.0}}, "a", "b")
        case("negative cost raises ValueError", False)
    except ValueError:
        case("negative cost raises ValueError", True)
    try:   # a negative edge far from the route is still reported
        shortest_path({"a": {"b": 1.0}, "b": {"a": 1.0}, "x": {"y": -2.0}, "y": {"x": -2.0}}, "a", "b")
        case("negative cost anywhere raises ValueError", False)
    except ValueError:
        case("negative cost anywhere raises ValueError", True)
    case("NaN and None costs are absent edges", shortest_path(
        {"a": {"b": float("nan"), "c": None, "d": 5.0}, "b": {"a": 1.0}, "c": {"a": 1.0},
         "d": {"a": 5.0}}, "a", "d") == (5.0, ["a", "d"]))
    case("unknown source or destination", shortest_path({"a": {}}, "a", "zz") == (inf, [])
         and shortest_path({"a": {}}, "zz", "a") == (inf, []))
    case("empty graph", shortest_path({}, "a", "b") == (inf, []))
    case("self-loop is ignored", shortest_path({"a": {"a": 1.0, "b": 2.0}, "b": {"a": 2.0}},
                                               "a", "b") == (2.0, ["a", "b"]))
    d = {"a": {"b": 1.0}, "b": {"c": 1.0}, "c": {"a": 10.0}}
    case("directed graph (one-way edges)", shortest_path(d, "a", "c") == (2.0, ["a", "b", "c"])
         and shortest_path(d, "c", "b")[0] == 11.0)
    case("tie: lower-numbered switch wins", shortest_path(
        build_square("s2", "s3"), "s1", "s4")[1] == ["s1", "s2", "s4"])
    case("tie: s2 before s10 (numeric, not alphabetical)", shortest_path(
        build_square("s10", "s2"), "s1", "s4")[1] == ["s1", "s2", "s4"])
    # s5 is settled first (cost 1) but s3 (cost 2) has the lower number: both reach t at cost 4
    late = {"s1": {"s5": 1.0, "s3": 2.0}, "s5": {"s1": 1.0, "t": 3.0},
            "s3": {"s1": 2.0, "t": 2.0}, "t": {"s5": 3.0, "s3": 2.0}}
    case("tie: lowest predecessor wins even if settled later",
         shortest_path(late, "s1", "t") == (4.0, ["s1", "s3", "t"]))
    case("cost 1e12 and 1e-12 stay ordered", shortest_path(
        {"a": {"b": 1e12, "c": 1e-12}, "b": {"a": 1e12, "d": 1e-12},
         "c": {"a": 1e-12, "d": 1e12}, "d": {"b": 1e-12, "c": 1e12}}, "a", "d")[1] in (
            ["a", "b", "d"], ["a", "c", "d"]))
    return results


def build_square(x, y):
    """s1 - x - s4 and s1 - y - s4, all edges cost 1 (an exact tie)."""
    g = {}
    for a, b in (("s1", x), (x, "s4"), ("s1", y), (y, "s4")):
        g.setdefault(a, {})[b] = 1.0
        g.setdefault(b, {})[a] = 1.0
    return g


# -------------------------------------------------------------------- pytest
def test_matches_networkx_on_2000_random_graphs_with_failed_links():
    checked, bad = check_networkx(2000, seed=1)
    assert (checked, bad) == (2000, 0)


def test_matches_networkx_for_every_source_and_target():
    pairs, bad = check_networkx_all_pairs()
    assert pairs > 20000 and bad == 0


def test_matches_exhaustive_search_of_all_simple_paths():
    pairs, bad = check_brute_force()
    assert pairs == 1500 and bad == 0


def test_matches_bellman_ford():
    graphs, bad = check_bellman_ford()
    assert graphs == 1000 and bad == 0


def test_properties_hold():
    _, viol = check_properties()
    assert all(v == 0 for v in viol.values()), viol


def test_edge_cases():
    failed = [name for name, ok in check_edge_cases() if not ok]
    assert not failed, failed


def test_early_exit_gives_the_same_answer_as_a_full_search():
    rnd = random.Random(9)
    for _ in range(300):
        n = rnd.randint(4, 30)
        g, _ = small_graph(rnd, n, integer_weights=True)
        src, dst = rnd.sample(["s%d" % k for k in range(n)], 2)
        full_dist, full_pred = single_source(g, src)
        c, path = shortest_path(g, src, dst)
        assert same_cost(c, full_dist.get(dst, INF))
        if path:                       # same path as the one the exhaustive run traces
            trace, node = [], dst
            while node is not None:
                trace.append(node)
                node = full_pred[node]
            assert path == trace[::-1]


def test_natural_key_orders_numbers_numerically():
    assert sorted(["s10", "s2", "s1", "s11", "s9"], key=natural_key) == ["s1", "s2", "s9", "s10", "s11"]


def test_dijkstra_on_isp11_equals_networkx_for_every_pair():
    from routing import load_topology
    topo = load_topology("isp11")
    rnd = random.Random(5)
    for _ in range(40):
        g, G = {s: {} for s in topo.switch_ids}, nx.Graph()
        for l in topo.links:
            w = rnd.uniform(0.01, 2.0)
            g[l["a"]][l["b"]] = g[l["b"]][l["a"]] = w
            G.add_edge(l["a"], l["b"], weight=w)
        ref = dict(nx.all_pairs_dijkstra_path_length(G))
        for a in topo.switch_ids:
            for b in topo.switch_ids:
                assert shortest_path(g, a, b)[0] == pytest.approx(ref[a][b], abs=TOL)


# ------------------------------------------------------- results table (report)
def results_table():
    rows = []
    n, bad = check_networkx(2000, seed=1)
    rows.append(("Reference: NetworkX dijkstra_path_length, random graphs of 4-40 nodes, 8 % failed links", n, "graphs", bad))
    n, bad = check_networkx_all_pairs()
    rows.append(("Reference: NetworkX single-source distances, every source and target", n, "pairs", bad))
    n, bad = check_brute_force()
    rows.append(("Exhaustive: every simple path enumerated, graphs of 2-8 nodes", n, "pairs", bad))
    n, bad = check_bellman_ford()
    rows.append(("Second algorithm: Bellman-Ford (NetworkX), graphs of 4-40 nodes", n, "graphs", bad))
    n, viol = check_properties()
    for name, v in viol.items():
        rows.append(("Property: " + name.replace("_", " "), n, "graphs", v))
    cases = check_edge_cases()
    rows.append(("Edge cases (empty, disconnected, zero-cost, negative, NaN, ties, directed ...)",
                 len(cases), "cases", sum(1 for _, ok in cases if not ok)))
    return rows


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Print the Dijkstra correctness results table")
    ap.add_argument("--out", help="also write the table (markdown) to this file")
    args = ap.parse_args(argv)
    rows = results_table()
    lines = ["| Method | Checked | Mismatches |", "|---|---|---|"]
    for name, n, unit, bad in rows:
        lines.append("| %s | %d %s | %d |" % (name, n, unit, bad))
    text = "\n".join(lines) + "\n"
    print(text)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    return 0 if all(bad == 0 for *_, bad in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
