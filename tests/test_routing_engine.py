"""Tests for the general routing engine and the four routers on isp11.  OWNER: Zainab

No Mininet, no Ryu: snapshots are built by hand. Covers brief tasks 3 and 4:
Dijkstra is the decision-maker, per-flow hysteresis (no flapping, immediate failover,
cooldown), and all four routers pass the same interface test.
"""
import json
import math
import random

import networkx as nx
import pytest

from routing import ROUTER_NAMES, load_topology, make_router, shortest_path, topology_graph
from routing.cost import all_link_costs
from routing.routers import bfs_path

TOPO = load_topology("isp11")
FLOWS = {"F1": ("s1", "s11"), "F2": ("s3", "s10"), "F3": ("s2", "s8")}
F1_DEFAULT = ["s1", "s4", "s5", "s7", "s8", "s11"]
F3_DEFAULT = ["s2", "s4", "s5", "s7", "s8"]
F2_DEFAULT = ["s3", "s6", "s9", "s10"]
DOWN = dict(status="down", latency_ms=None, loss_pct=100.0)


def snap(over=None, util=0.1, stamp="2026-12-08T10:00:00Z"):
    """Healthy isp11: RTT = 2 x delay, no loss, light load. `over` patches single links."""
    links = [{"link": l["id"], "latency_ms": 2.0 * l["delay_ms"], "loss_pct": 0.0,
              "util": util, "throughput_mbps": util * l["bw_mbps"],
              "capacity_mbps": l["bw_mbps"], "status": "up"} for l in TOPO.links]
    for m in links:
        m.update((over or {}).get(m["link"], {}))
    return {"timestamp": stamp, "links": links}


LOSSY = {"s4-s5": dict(loss_pct=5.0)}
SLOW = {"s4-s5": dict(latency_ms=110.0)}
FAIL = {"s4-s5": DOWN}
MULTI = {"s4-s5": DOWN, "s5-s7": DOWN}


def run(router, snapshot, n, flows=FLOWS):
    last = None
    for _ in range(n):
        last = router.decide_flows(flows, snapshot)
    return last


# ------------------------------------------------------------ shared interface
@pytest.mark.parametrize("name", ROUTER_NAMES)
def test_all_routers_share_the_decide_interface(name):
    router = make_router(name, TOPO)
    d = router.decide("F1", "s1", "s11", snap())
    assert d["path"] == F1_DEFAULT
    assert isinstance(d["cost"], float) and d["cost"] > 0
    assert d["changed"] is True and d["initial"] is True            # first path must be installed
    assert d["reason"] and set(d["link_costs"]) == set(TOPO.link_ids)
    assert d["events"][0]["type"] == "route_change" and d["events"][0]["flow"] == "F1"
    assert d["router"] == name and d["flow_id"] == "F1"
    d2 = router.decide("F1", "s1", "s11", snap())
    assert d2["path"] == F1_DEFAULT and d2["changed"] is False and d2["events"] == []
    assert router.route_changes == 0                                # the first path is not a change


@pytest.mark.parametrize("name", ROUTER_NAMES)
def test_decisions_are_json_safe_even_when_everything_fails(name):
    router = make_router(name, TOPO)
    everything_down = {l: DOWN for l in TOPO.link_ids}
    for s in (snap(), snap(everything_down), snap(MULTI), snap(LOSSY)):
        for fid, (a, b) in FLOWS.items():
            json.dumps(router.decide(fid, a, b, s), allow_nan=False)


@pytest.mark.parametrize("name", ROUTER_NAMES)
def test_unknown_switch_and_list_snapshot(name):
    router = make_router(name, TOPO)
    with pytest.raises(ValueError):
        router.decide("X", "s1", "s99", snap())
    assert router.decide("F1", "s1", "s11", snap()["links"])["path"] == F1_DEFAULT


def test_make_router_validation():
    with pytest.raises(ValueError):
        make_router("rip", TOPO)
    with pytest.raises(TypeError):
        make_router("latency_only", TOPO, weights={"alpha": 1, "beta": 1, "gamma": 1})
    with pytest.raises(TypeError):
        make_router("hopcount", TOPO, margin=0.1)
    with pytest.raises(ValueError):
        make_router("ospf_static", TOPO, ref_bw_mbps=0)
    with pytest.raises(ValueError):
        make_router("adaptive", TOPO, margin=1.5)
    with pytest.raises(ValueError):
        make_router("adaptive", TOPO, weights={"alpha": 1, "beta": 1})


@pytest.mark.parametrize("name", ROUTER_NAMES)
def test_default_paths_match_the_brief(name):
    d = run(make_router(name, TOPO), snap(), 1)
    assert d["F1"]["path"] == F1_DEFAULT and d["F3"]["path"] == F3_DEFAULT
    assert d["F2"]["path"] == F2_DEFAULT
    # F1 and F3 share s4-s5 on the default path, F2 does not (brief, section 4.4)
    assert "s4" in d["F1"]["path"] and "s5" in d["F1"]["path"]
    assert d["F2"]["path"] == F2_DEFAULT and "s5" not in F2_DEFAULT


# ------------------------------------------- Dijkstra is the decision-maker
def test_adaptive_path_is_always_the_dijkstra_optimum_on_its_own_costs():
    rnd = random.Random(11)
    for _ in range(150):
        over = {}
        for l in TOPO.link_ids:
            if rnd.random() < 0.5:
                over[l] = dict(latency_ms=rnd.uniform(2, 300), loss_pct=rnd.uniform(0, 15),
                               util=rnd.random())
            if rnd.random() < 0.05:
                over[l] = DOWN
        s = snap(over)
        router = make_router("adaptive", TOPO)
        d = router.decide("F1", "s1", "s11", s)                 # first reading: no hysteresis
        graph = topology_graph(TOPO, all_link_costs(s))
        cost, path = shortest_path(graph, "s1", "s11")
        if path:
            assert d["path"] == path and d["best_path"] == path
            assert d["cost"] == pytest.approx(cost, abs=1e-4)
        else:
            assert d["path"] is None and d["cost"] is None


def test_adaptive_chooses_among_many_paths_not_two():
    """On isp11 there are many simple s1->s11 paths; degrading s4-s5 must lead to the
    cheapest of ALL the alternatives, not to a pre-listed 'B'."""
    router = make_router("adaptive", TOPO, confirmations=1)
    router.decide("F1", "s1", "s11", snap())
    d = router.decide("F1", "s1", "s11", snap(LOSSY))
    assert d["changed"] and "s4-s5" not in [f"{a}-{b}" for a, b in zip(d["path"], d["path"][1:])]
    g = nx.Graph()
    for l, c in all_link_costs(snap(LOSSY)).items():
        a, b = l.split("-")
        g.add_edge(a, b, weight=c)
    assert d["cost"] == pytest.approx(nx.dijkstra_path_length(g, "s1", "s11"), abs=1e-4)


# ------------------------------------------------------ hysteresis, per flow
def test_adaptive_reroutes_after_confirmations_and_only_flows_that_use_the_link():
    router = make_router("adaptive", TOPO, confirmations=3)
    run(router, snap(), 2)
    out = [router.decide_flows(FLOWS, snap(LOSSY)) for _ in range(3)]
    assert [o["F1"]["changed"] for o in out] == [False, False, True]
    assert [o["F3"]["changed"] for o in out] == [False, False, True]
    assert all(not o["F2"]["changed"] for o in out)                 # control flow untouched
    assert out[-1]["F2"]["path"] == F2_DEFAULT
    assert router.route_changes == 2 and router.route_changes_for("F2") == 0
    for fid in ("F1", "F3"):
        assert not any({a, b} == {"s4", "s5"} for a, b in
                       zip(out[-1][fid]["path"], out[-1][fid]["path"][1:]))
    reason = out[-1]["F1"]["reason"]
    assert "is above path" in reason and "loss 5.0 percent" in reason and "on s4-s5" in reason


def test_hysteresis_state_is_per_flow():
    """A flow that has just seen its first bad reading must not inherit another flow's streak."""
    router = make_router("adaptive", TOPO, confirmations=3)
    router.decide("F1", "s1", "s11", snap())
    router.decide("F3", "s2", "s8", snap())
    router.decide("F1", "s1", "s11", snap(LOSSY))
    router.decide("F1", "s1", "s11", snap(LOSSY))                   # F1 has a streak of 2
    d3 = router.decide("F3", "s2", "s8", snap(LOSSY))               # F3's FIRST bad reading
    assert not d3["changed"] and d3["path"] == F3_DEFAULT
    assert router.decide("F1", "s1", "s11", snap(LOSSY))["changed"]  # F1 completes its own streak


@pytest.mark.parametrize("name", ["adaptive", "latency_only"])
def test_no_flapping_on_oscillating_input(name):
    """s4-s5 alternates between healthy and degraded every single reading."""
    router = make_router(name, TOPO, confirmations=2)
    run(router, snap(), 2)
    for i in range(100):
        run(router, snap(SLOW if i % 2 == 0 else None), 1)
    assert router.route_changes == 0


def test_flapping_would_happen_without_hysteresis():
    """Sanity check of the test above: with confirmations=1 the same input DOES flap."""
    router = make_router("adaptive", TOPO, confirmations=1, margin=0.0)
    run(router, snap(), 2)
    for i in range(20):
        run(router, snap(SLOW if i % 2 == 0 else None), 1)
    assert router.route_changes > 10


@pytest.mark.parametrize("name", ["adaptive", "latency_only"])
def test_failover_is_immediate_even_with_long_confirmations_and_cooldown(name):
    router = make_router(name, TOPO, confirmations=5, cooldown=50)
    run(router, snap(), 3)
    d = router.decide_flows(FLOWS, snap(FAIL))
    for fid in ("F1", "F3"):
        assert d[fid]["changed"] and not d[fid]["initial"]
        assert "unavailable" in d[fid]["reason"] and "link s4-s5 is down" in d[fid]["reason"]
        assert not any({a, b} == {"s4", "s5"} for a, b in zip(d[fid]["path"], d[fid]["path"][1:]))
        assert {e["type"] for e in d[fid]["events"]} == {"link_down", "route_change"}
    assert not d["F2"]["changed"] and d["F2"]["events"] == []      # F2 never uses s4-s5


def test_cooldown_blocks_cost_based_switches_after_a_switch():
    router = make_router("adaptive", TOPO, confirmations=1, cooldown=4)
    run(router, snap(), 1, {"F1": FLOWS["F1"]})
    assert router.decide("F1", "s1", "s11", snap(LOSSY))["changed"]      # first switch
    assert router.decide("F1", "s1", "s11", snap())["path"] != F1_DEFAULT  # cooldown: stays put
    cool = [router.decide("F1", "s1", "s11", snap()) for _ in range(3)]
    assert not any(d["changed"] for d in cool) and "cooling down" in cool[0]["reason"]
    after = router.decide("F1", "s1", "s11", snap())
    assert after["changed"] and after["path"] == F1_DEFAULT                # allowed again


def test_switch_back_after_recovery_only_when_clearly_cheaper():
    router = make_router("adaptive", TOPO, confirmations=2)
    run(router, snap(), 1)
    router.decide_flows(FLOWS, snap(FAIL))                                 # failover
    assert router.route_changes == 2
    run(router, snap(), 2)                                                 # link is back, 2 readings
    assert router.current_path("F1") == F1_DEFAULT and router.route_changes == 4


def test_multi_fail_finds_a_reroute_that_avoids_both_links():
    for name in ("adaptive", "latency_only", "ospf_static"):
        router = make_router(name, TOPO)
        run(router, snap(), 1)
        d = router.decide_flows(FLOWS, snap(MULTI))
        for fid in ("F1", "F3"):
            hops = {frozenset(p) for p in zip(d[fid]["path"], d[fid]["path"][1:])}
            assert frozenset(("s4", "s5")) not in hops and frozenset(("s5", "s7")) not in hops
            assert d[fid]["cost"] is not None, name


def test_no_route_keeps_the_current_path_and_recovers():
    router = make_router("adaptive", TOPO)
    router.decide("F1", "s1", "s11", snap())
    cut = {"s1-s2": DOWN, "s1-s4": DOWN}                                   # Seattle is isolated
    d = router.decide("F1", "s1", "s11", snap(cut))
    assert d["path"] == F1_DEFAULT and d["cost"] is None and "no usable path" in d["reason"]
    assert d["best_path"] is None and not d["changed"]
    d = router.decide("F1", "s1", "s11", snap())
    assert d["path"] == F1_DEFAULT and d["cost"] is not None
    fresh = make_router("adaptive", TOPO).decide("F9", "s1", "s11", snap(cut))
    assert fresh["path"] is None and fresh["cost"] is None and not fresh["changed"]


def test_unmeasured_links_are_assumed_healthy_and_listed():
    router = make_router("adaptive", TOPO)
    partial = {"links": [l for l in snap()["links"] if l["link"] != "s4-s5"]}
    d = router.decide("F1", "s1", "s11", partial)
    assert d["path"] == F1_DEFAULT and d["unmeasured_links"] == ["s4-s5"]
    assert d["link_costs"]["s4-s5"] == pytest.approx(0.4 * 0.10, abs=1e-3)   # RTT 10 ms prior
    stray = snap()
    stray["links"].append({"link": "s1-s9", "latency_ms": 1, "status": "up"})   # not a core link
    assert make_router("adaptive", TOPO).decide("F1", "s1", "s11", stray)["path"] == F1_DEFAULT


def test_events_link_down_up_and_congestion():
    # congestion: reported while the flow is still on the link (hysteresis holds it there)
    router = make_router("adaptive", TOPO, confirmations=3)
    run(router, snap(), 1)
    cong = {"s4-s5": dict(status="congested", util=0.9, loss_pct=1.0, latency_ms=20)}
    d = router.decide("F1", "s1", "s11", snap(cong))
    assert [e["type"] for e in d["events"]] == ["congestion"] and not d["changed"]
    # failure and recovery
    router = make_router("adaptive", TOPO, confirmations=1)
    run(router, snap(), 1)
    d = router.decide("F1", "s1", "s11", snap(FAIL))
    assert [e["type"] for e in d["events"]] == ["link_down", "route_change"]
    d = router.decide("F1", "s1", "s11", snap())
    assert "link_up" in [e["type"] for e in d["events"]]
    all_scope = make_router("adaptive", TOPO, events_scope="all")
    all_scope.decide("F2", "s3", "s10", snap())
    d = all_scope.decide("F2", "s3", "s10", snap(FAIL))             # F2 does not use s4-s5
    assert [e["type"] for e in d["events"]] == ["link_down"]
    path_scope = make_router("adaptive", TOPO)
    path_scope.decide("F2", "s3", "s10", snap())
    assert path_scope.decide("F2", "s3", "s10", snap(FAIL))["events"] == []


def test_reset_forgets_everything():
    router = make_router("adaptive", TOPO, confirmations=1)
    run(router, snap(), 1)
    run(router, snap(FAIL), 1)
    assert router.route_changes == 2
    router.reset()
    assert router.route_changes == 0 and router.current_path("F1") is None
    d = router.decide("F1", "s1", "s11", snap())
    assert d["initial"] and d["path"] == F1_DEFAULT


def test_a_flow_that_changes_endpoints_starts_fresh():
    router = make_router("adaptive", TOPO)
    router.decide("F1", "s1", "s11", snap())
    d = router.decide("F1", "s3", "s10", snap())
    assert d["initial"] and d["path"] == F2_DEFAULT


# ------------------------------------------------------------- the baselines
def test_hopcount_is_bfs_fewest_hops_for_every_pair():
    g = nx.Graph([tuple(l.split("-")) for l in TOPO.link_ids])
    router = make_router("hopcount", TOPO)
    for a in TOPO.switch_ids:
        for b in TOPO.switch_ids:
            d = router.decide("x%s%s" % (a, b), a, b, snap())
            assert len(d["path"]) - 1 == nx.shortest_path_length(g, a, b)
            assert d["cost"] == len(d["path"]) - 1


def test_bfs_ignores_weights_and_failed_edges_and_is_deterministic():
    graph = {"s1": {"s2": 9.0, "s3": 0.1}, "s2": {"s1": 9.0, "s4": 9.0},
             "s3": {"s1": 0.1, "s4": 0.1}, "s4": {"s2": 9.0, "s3": 0.1}}
    assert bfs_path(graph, "s1", "s4") == (2.0, ["s1", "s2", "s4"])      # equal hops: lower id
    graph["s1"]["s2"] = math.inf
    assert bfs_path(graph, "s1", "s4") == (2.0, ["s1", "s3", "s4"])
    assert bfs_path(graph, "s1", "s1") == (0.0, ["s1"])
    assert bfs_path(graph, "s1", "s99") == (math.inf, [])
    ten = {"s1": {"s2": 1, "s10": 1}, "s2": {"s1": 1, "s4": 1}, "s10": {"s1": 1, "s4": 1},
           "s4": {"s2": 1, "s10": 1}}
    assert bfs_path(ten, "s1", "s4")[1] == ["s1", "s2", "s4"]            # s2 before s10


def test_ospf_static_cost_is_reference_bandwidth_over_capacity():
    router = make_router("ospf_static", TOPO)
    d = router.decide("F1", "s1", "s11", snap())
    assert d["link_costs"]["s1-s4"] == 5.0 and d["link_costs"]["s3-s6"] == 10.0
    g = nx.Graph()
    for l in TOPO.links:
        g.add_edge(l["a"], l["b"], weight=100.0 / l["bw_mbps"])
    for fid, (a, b) in FLOWS.items():
        got = router.decide(fid, a, b, snap())
        assert got["cost"] == pytest.approx(nx.dijkstra_path_length(g, a, b))
    assert make_router("ospf_static", TOPO, ref_bw_mbps=1000).decide(
        "F1", "s1", "s11", snap())["link_costs"]["s1-s4"] == 50.0


def test_ospf_static_ignores_load_delay_and_loss():
    router = make_router("ospf_static", TOPO)
    run(router, snap(), 1)
    for over in (LOSSY, SLOW, {"s4-s5": dict(util=0.99, status="congested")}):
        d = run(router, snap(over), 5)
        assert d["F1"]["path"] == F1_DEFAULT and d["F3"]["path"] == F3_DEFAULT
    assert router.route_changes == 0


def test_ospf_static_reconverges_around_failures_and_back():
    router = make_router("ospf_static", TOPO)
    run(router, snap(), 1)
    d = router.decide_flows(FLOWS, snap(FAIL))
    assert d["F1"]["changed"] and "unavailable" in d["F1"]["reason"]    # immediate, no hysteresis
    d = router.decide_flows(FLOWS, snap())
    assert d["F1"]["changed"] and d["F1"]["path"] == F1_DEFAULT
    assert "topology changed" in d["F1"]["reason"]


def test_ospf_static_without_failure_reaction_never_reroutes():
    router = make_router("ospf_static", TOPO, react_to_failure=False)
    run(router, snap(), 1)
    d = run(router, snap(FAIL), 3)
    assert d["F1"]["path"] == F1_DEFAULT and router.route_changes == 0


def test_hopcount_never_reroutes_by_default_but_can_react_to_failure():
    router = make_router("hopcount", TOPO)                       # the Week 1 baseline
    run(router, snap(), 1)
    d = run(router, snap(MULTI), 3)
    assert d["F1"]["path"] == F1_DEFAULT and router.route_changes == 0
    reacting = make_router("hopcount", TOPO, react_to_failure=True)
    run(reacting, snap(), 1)
    d = run(reacting, snap(FAIL), 1)
    assert d["F1"]["changed"] and d["F1"]["path"] != F1_DEFAULT


def test_latency_only_ignores_loss_and_utilization_but_adaptive_does_not():
    lat, ada = make_router("latency_only", TOPO), make_router("adaptive", TOPO)
    for r in (lat, ada):
        run(r, snap(), 1)
    hot = {"s4-s5": dict(loss_pct=5.0, util=0.95)}
    assert run(lat, snap(hot), 5)["F1"]["path"] == F1_DEFAULT
    assert run(ada, snap(hot), 5)["F1"]["path"] != F1_DEFAULT
    assert run(lat, snap(SLOW), 5)["F1"]["path"] != F1_DEFAULT   # but it does react to delay


def test_latency_only_cost_is_live_latency_over_reference():
    d = make_router("latency_only", TOPO).decide("F1", "s1", "s11", snap(SLOW))
    assert d["link_costs"]["s4-s5"] == pytest.approx(1.10)       # 110 ms / 100 ms
    assert d["link_costs"]["s1-s4"] == pytest.approx(0.20)


def test_adaptive_accepts_weights_and_cost_parameters():
    util_only = make_router("adaptive", TOPO, weights={"alpha": 0, "beta": 0, "gamma": 1})
    d = util_only.decide("F1", "s1", "s11", snap({"s4-s5": dict(util=0.9)}))
    assert d["link_costs"]["s4-s5"] == pytest.approx(0.81)
    mm1 = make_router("adaptive", TOPO, params={"util_model": "mm1"})
    assert mm1.decide("F1", "s1", "s11", snap({"s4-s5": dict(util=0.5)}))["link_costs"][
        "s4-s5"] == pytest.approx(0.4 * 0.10 + 0.2 * 1.0)


# ------------------------------------------------ the diamond still works too
def test_diamond_topology_with_the_general_interface():
    diamond = load_topology("diamond")
    router = make_router("adaptive", diamond, confirmations=1)
    links = [{"link": l["id"], "latency_ms": 2.0 * l["delay_ms"], "loss_pct": 0.0, "util": 0.1,
              "status": "up"} for l in diamond.links]
    assert router.decide("F", "s1", "s4", links)["path"] == ["s1", "s2", "s4"]
    links[0]["status"] = "down"
    d = router.decide("F", "s1", "s4", links)
    assert d["path"] == ["s1", "s3", "s4"] and d["changed"]
