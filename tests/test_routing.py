"""Unit tests for routing/ using fake metrics (no Mininet, no Ryu).  OWNER: Zainab"""
import json
import math
import os

import pytest

from routing import AdaptiveRouter, PathSelector, build_graph, shortest_path
from routing.cost import (DEFAULT_WEIGHTS, DOWN_COST, MISSING_LATENCY_MS, all_link_costs,
                          cost_breakdown, link_cost, normalize, path_summary, util_penalty)
from routing.graph import (CORE_LINKS, all_path_costs, full_route, link_id,
                           path_cost, path_links)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def link(name, lat=10.0, loss=0.0, util=0.1, status="up"):
    return {"link": name, "latency_ms": lat, "loss_pct": loss, "util": util,
            "capacity_mbps": 10, "status": status}


def snapshot(a_lat=10, a_loss=0.0, a_util=0.1, a_status="up",
             b_lat=24, b_loss=0.0, b_util=0.1, b_status="up"):
    """Healthy diamond by default. Impairments are applied to Path A's first link."""
    return {"timestamp": "2026-11-16T10:30:00Z", "links": [
        link("s1-s2", a_lat, a_loss, a_util, a_status),
        link("s2-s4", 10, 0.0, 0.1),
        link("s1-s3", b_lat, b_loss, b_util, b_status),
        link("s3-s4", 24, 0.0, 0.1),
    ]}


# ---------------------------------------------------------------- cost.py (v2)
def test_normalize_clips_and_handles_missing():
    """normalize() is a version-1 helper kept for old callers; v2 itself does not clip."""
    assert normalize(100, 200) == 0.5
    assert normalize(500, 200) == 1.0
    assert normalize(-5, 200) == 0.0
    assert normalize(None, 200) == 1.0
    assert normalize(float("nan"), 200) == 1.0
    with pytest.raises(ValueError):
        normalize(1, 0)


def test_link_cost_formula():
    # L = 100/100 = 1, P = 1 (5 percent loss is the reference), U = 0.5**2 = 0.25
    m = link("s1-s2", lat=100, loss=5, util=0.5)
    b = cost_breakdown(m)
    assert (b["L"], b["P"], b["U"]) == pytest.approx((1.0, 1.0, 0.25))
    assert link_cost(m) == pytest.approx(0.4 * 1 + 0.4 * 1 + 0.2 * 0.25)
    assert b["latency_term"] + b["loss_term"] + b["util_term"] == pytest.approx(b["cost"])


def test_latency_is_not_clipped():
    """v1 clipped at 200 ms, so 100 ms and 500 ms looked alike. v2 keeps the order."""
    c = [link_cost(link("x", lat=l, loss=0, util=0)) for l in (10, 100, 200, 500, 5000)]
    assert c == sorted(c) and len(set(c)) == len(c)
    assert link_cost(link("x", lat=500, loss=0, util=0)) == pytest.approx(
        5 * link_cost(link("x", lat=100, loss=0, util=0)))


def test_loss_term_is_additive_along_a_path():
    """-ln(1-p) makes two lossy hops cost exactly as much as one hop with the same
    end-to-end loss 1-(1-p1)(1-p2)."""
    w = {"alpha": 0.0, "beta": 1.0, "gamma": 0.0}
    two_hops = link_cost(link("a", loss=5.0), w) + link_cost(link("b", loss=8.0), w)
    end_to_end = 100 * (1 - (1 - 0.05) * (1 - 0.08))
    assert two_hops == pytest.approx(link_cost(link("c", loss=end_to_end), w))
    # a plain sum of percentages would NOT have this property
    assert 5.0 + 8.0 != pytest.approx(end_to_end)


def test_utilization_penalty_is_convex():
    for model in ("square", "mm1"):
        f = lambda u: util_penalty(u, model)
        steps = [f(u / 10) for u in range(0, 10)]
        diffs = [b - a for a, b in zip(steps, steps[1:])]
        assert all(d2 >= d1 - 1e-12 for d1, d2 in zip(diffs, diffs[1:])), model
        assert f(0.9) - f(0.8) > 3 * (f(0.2) - f(0.1)) > 0, model     # a full link is avoided


def test_mm1_penalty_is_capped_and_params_validated():
    assert util_penalty(1.0, "mm1", cap=10) == 10
    assert util_penalty(0.999, "mm1", cap=10) == 10
    assert util_penalty(0.5, "mm1") == pytest.approx(1.0)
    m = link("x", lat=0, loss=0, util=0.5)
    assert link_cost(m, params={"util_model": "mm1"}) == pytest.approx(0.2 * 1.0)
    for bad in (dict(util_model="cubic"), dict(l_ref_ms=0), dict(p_ref_pct=100),
                dict(util_cap=0), dict(unknown=1)):
        with pytest.raises(ValueError):
            link_cost(m, params=bad)


def test_down_link_is_infinite_and_congested_is_not():
    assert link_cost(link("s1-s2", status="down")) == DOWN_COST
    assert link_cost(link("s1-s2", status="congested", util=0.9)) < math.inf


def test_cost_grows_with_each_metric():
    base = link_cost(link("x"))
    assert link_cost(link("x", lat=100)) > base
    assert link_cost(link("x", loss=3)) > base
    assert link_cost(link("x", util=0.9)) > base


def test_costs_are_non_negative_and_up_links_finite_for_any_input():
    """Gate H1b: all costs non-negative; up/congested finite; down infinite."""
    import random
    rnd = random.Random(3)
    odd = [None, float("nan"), float("inf"), -5, 0, 1e9, 100, 250, "x"]
    for _ in range(2000):
        m = {"link": "s1-s2", "status": rnd.choice(["up", "congested", "down", "UP"]),
             "latency_ms": rnd.choice(odd + [rnd.uniform(0, 500)]),
             "loss_pct": rnd.choice(odd[:-1] + [rnd.uniform(0, 100)]),
             "util": rnd.choice(odd[:-1] + [rnd.random()])}
        for model in ("square", "mm1"):
            c = link_cost(m, params={"util_model": model})
            if m["status"] == "down":
                assert c == math.inf
            else:
                assert 0 <= c < math.inf, m


def test_missing_latency_is_pessimistic_but_missing_util_is_not():
    m = {"link": "s1-s2", "latency_ms": None, "loss_pct": 100, "status": "up"}
    b = cost_breakdown(m)
    assert b["L"] == pytest.approx(MISSING_LATENCY_MS / 100.0) and b["U"] == 0.0
    assert b["cost"] < math.inf                       # 100 percent loss but "up": still finite
    assert b["cost"] > link_cost(link("x", lat=200, loss=0, util=0))


def test_weights_are_validated():
    with pytest.raises(ValueError):
        link_cost(link("x"), {"alpha": 1, "beta": 1})
    with pytest.raises(ValueError):
        link_cost(link("x"), {"alpha": -1, "beta": 1, "gamma": 1})
    with pytest.raises(ValueError):
        link_cost(link("x"), {"alpha": float("inf"), "beta": 1, "gamma": 1})


def test_zero_weight_removes_a_term():
    m = link("x", lat=80, loss=5, util=0.7)
    assert link_cost(m, {"alpha": 1, "beta": 0, "gamma": 0}) == pytest.approx(0.8)


def test_path_summary_composes_loss_and_takes_the_bottleneck():
    by_id = {"s1-s2": link("s1-s2", lat=10, loss=5, util=0.3),
             "s2-s4": link("s2-s4", lat=20, loss=8, util=0.9)}
    s = path_summary(by_id, ["s1-s2", "s2-s4"])
    assert s["latency_ms"] == 30
    assert s["loss_pct"] == pytest.approx(100 * (1 - 0.95 * 0.92))
    assert s["bottleneck_util"] == 0.9 and not s["down"]
    by_id["s2-s4"]["status"] = "down"
    assert path_summary(by_id, ["s1-s2", "s2-s4"])["down"]


def test_all_link_costs_accepts_snapshot_and_list():
    s = snapshot()
    assert set(all_link_costs(s)) == set(CORE_LINKS)
    assert all_link_costs(s["links"]) == all_link_costs(s)


def test_mock_metrics_file_works():
    with open(os.path.join(ROOT, "data", "mock_metrics.json")) as f:
        mock = json.load(f)["metrics"]
    costs = all_link_costs(mock)
    from topology.loader import load_topology
    assert set(costs) == set(load_topology("isp11").link_ids)       # the mock is the isp11 network (14 links)
    assert all(c < 1 for c in costs.values())                       # a healthy network: nothing down or hot


# ---------------------------------------------------------------- graph.py
def test_link_id_is_lower_number_first():
    assert link_id("s4", "s2") == "s2-s4"
    assert link_id("s1", "s3") == "s1-s3"


def test_path_links_and_reverse():
    assert path_links(["s1", "s2", "s4"]) == ["s1-s2", "s2-s4"]
    assert path_links(["s4", "s2", "s1"]) == ["s2-s4", "s1-s2"]


def test_build_graph_is_bidirectional():
    g = build_graph({"s1-s2": 0.3, "s2-s4": 0.2})
    assert g["s1"]["s2"] == g["s2"]["s1"] == 0.3
    assert g["s4"]["s2"] == 0.2
    with pytest.raises(ValueError):
        build_graph({"bad": 1})


def test_path_cost_missing_link_is_infinite():
    assert path_cost({"s1-s2": 0.1}, ["s1", "s2", "s4"]) == math.inf


def test_full_route():
    assert full_route("B") == ["h1", "s1", "s3", "s4", "h2"]


# ------------------------------------------------------------- dijkstra.py
def test_dijkstra_picks_cheapest():
    g = build_graph({"s1-s2": 0.3, "s2-s4": 0.3, "s1-s3": 0.1, "s3-s4": 0.1})
    cost, nodes = shortest_path(g, "s1", "s4")
    assert nodes == ["s1", "s3", "s4"] and cost == pytest.approx(0.2)


def test_dijkstra_tie_prefers_path_a():
    g = build_graph({"s1-s2": 0.2, "s2-s4": 0.2, "s1-s3": 0.2, "s3-s4": 0.2})
    assert shortest_path(g, "s1", "s4")[1] == ["s1", "s2", "s4"]


def test_dijkstra_ignores_down_links():
    inf = math.inf
    g = build_graph({"s1-s2": inf, "s2-s4": 0.1, "s1-s3": 0.5, "s3-s4": 0.5})
    assert shortest_path(g, "s1", "s4")[1] == ["s1", "s3", "s4"]


def test_dijkstra_no_path_and_unknown_nodes():
    inf = math.inf
    g = build_graph({"s1-s2": inf, "s2-s4": 0.1, "s1-s3": inf, "s3-s4": 0.5})
    assert shortest_path(g, "s1", "s4") == (inf, [])
    assert shortest_path(g, "s1", "s9") == (inf, [])
    assert shortest_path(g, "s1", "s1") == (0.0, ["s1"])


def test_dijkstra_rejects_negative_cost():
    with pytest.raises(ValueError):
        shortest_path(build_graph({"s1-s2": -1, "s2-s4": 1}), "s1", "s4")


# ------------------------------------------------------------ PathSelector
SRC, DST = "s1", "s4"
PA, PB = ["s1", "s2", "s4"], ["s1", "s3", "s4"]


def dg(a, b):
    """Diamond graph where Path A costs `a` and Path B costs `b` in total."""
    return build_graph({"s1-s2": a / 2, "s2-s4": a / 2, "s1-s3": b / 2, "s3-s4": b / 2})


def test_selector_first_reading_picks_cheapest():
    s = PathSelector()
    assert s.update(dg(0.9, 0.4), SRC, DST).path == PB
    sel = PathSelector().update(dg(0.4, 0.4), SRC, DST)
    assert sel.path == PA and sel.initial and not sel.changed and sel.action == "initial"


def test_selector_needs_consecutive_confirmations():
    s = PathSelector(margin=0.2, confirmations=3)
    s.update(dg(0.2, 0.5), SRC, DST)                                  # start on A
    assert s.update(dg(0.9, 0.4), SRC, DST).path == PA                # 1st reading
    assert s.update(dg(0.9, 0.4), SRC, DST).path == PA                # 2nd
    sel = s.update(dg(0.9, 0.4), SRC, DST)                            # 3rd -> switch
    assert sel.path == PB and sel.changed and sel.action == "switch" and sel.old_path == PA
    assert s.switches == 1


def test_selector_streak_resets_when_condition_breaks():
    s = PathSelector(margin=0.2, confirmations=3)
    s.update(dg(0.2, 0.5), SRC, DST)
    s.update(dg(0.9, 0.4), SRC, DST)
    s.update(dg(0.9, 0.4), SRC, DST)
    s.update(dg(0.3, 0.4), SRC, DST)                                  # spike over: streak reset
    assert s.update(dg(0.9, 0.4), SRC, DST).path == PA
    assert s.switches == 0


def test_selector_margin_blocks_small_gains():
    s = PathSelector(margin=0.2, confirmations=1)
    s.update(dg(0.5, 0.9), SRC, DST)
    assert s.update(dg(0.5, 0.45), SRC, DST).path == PA               # only 10% cheaper
    assert s.update(dg(0.5, 0.39), SRC, DST).path == PB               # 22% cheaper


def test_selector_reevaluates_the_current_path():
    """The current path is compared at ITS current cost, not at the cost it had when chosen."""
    s = PathSelector(margin=0.2, confirmations=1)
    s.update(dg(0.1, 0.5), SRC, DST)                                  # A is clearly best
    sel = s.update(dg(0.8, 0.5), SRC, DST)                            # A got expensive, B did not move
    assert sel.path == PB and sel.old_cost == pytest.approx(0.8)


def test_selector_failure_switches_immediately():
    s = PathSelector(margin=0.2, confirmations=5, cooldown=10)
    s.update(dg(0.2, 0.5), SRC, DST)
    sel = s.update(dg(math.inf, 0.5), SRC, DST)
    assert sel.path == PB and sel.action == "failover" and sel.changed
    assert s.switches == 1


def test_selector_all_paths_down_keeps_current_and_recovers():
    s = PathSelector()
    s.update(dg(0.2, 0.5), SRC, DST)
    sel = s.update(dg(math.inf, math.inf), SRC, DST)
    assert sel.path == PA and sel.action == "no_route" and sel.cost == math.inf
    assert s.update(dg(math.inf, 0.5), SRC, DST).path == PB


def test_selector_waits_for_a_first_route():
    s = PathSelector()
    sel = s.update(dg(math.inf, math.inf), SRC, DST)
    assert sel.path is None and sel.action == "no_route" and s.current is None
    sel = s.update(dg(math.inf, 0.4), SRC, DST)
    assert sel.path == PB and sel.initial


def test_selector_cooldown_delays_cost_based_switch():
    s = PathSelector(margin=0.1, confirmations=1, cooldown=3)
    s.update(dg(0.9, 0.1), SRC, DST)                                  # starts on B
    s.update(dg(0.1, 0.9), SRC, DST)                                  # allowed: nothing switched yet
    assert s.current == PA
    for _ in range(3):                                                # within cooldown
        sel = s.update(dg(0.9, 0.1), SRC, DST)
        assert sel.path == PA and sel.action == "cooldown"
    assert s.update(dg(0.9, 0.1), SRC, DST).path == PB


def test_selector_cooldown_does_not_delay_failover():
    s = PathSelector(margin=0.1, confirmations=1, cooldown=100)
    s.update(dg(0.9, 0.1), SRC, DST)
    s.update(dg(0.1, 0.9), SRC, DST)                                  # switch to A
    assert s.update(dg(math.inf, 0.9), SRC, DST).path == PB           # immediate


def test_selector_follows_dijkstra_best_when_alternatives_flicker():
    """Two good alternatives take turns being best; the switch must still happen."""
    s = PathSelector(margin=0.2, confirmations=3)
    # three parallel routes s1-sX-s4 with X in 2,3,5
    def g(a, b, c):
        return build_graph({"s1-s2": a / 2, "s2-s4": a / 2, "s1-s3": b / 2, "s3-s4": b / 2,
                            "s1-s5": c / 2, "s4-s5": c / 2})
    s.update(g(0.2, 0.9, 0.9), SRC, DST)
    out = [s.update(g(0.9, 0.3, 0.31) if i % 2 else g(0.9, 0.31, 0.3), SRC, DST)
           for i in range(3)]
    assert [o.changed for o in out] == [False, False, True]
    assert s.switches == 1


def test_selector_reset_and_validation():
    s = PathSelector()
    s.update(dg(0.1, 0.2), SRC, DST)
    s.reset()
    assert s.current is None and s.switches == 0
    for bad in (dict(margin=1.0), dict(margin=-0.1), dict(confirmations=0), dict(cooldown=-1)):
        with pytest.raises(ValueError):
            PathSelector(**bad)


def test_no_flapping_under_noise():
    """Costs jittering around equal values must not cause route changes."""
    s = PathSelector(margin=0.2, confirmations=3)
    s.update(dg(0.40, 0.42), SRC, DST)
    for i in range(50):
        wobble = 0.03 if i % 2 else -0.03
        s.update(dg(0.40 + wobble, 0.42 - wobble), SRC, DST)
    assert s.switches == 0


def test_no_flapping_when_cost_oscillates_across_the_margin_every_reading():
    """Worst case for hysteresis: the best path alternates EVERY reading by far more
    than the margin. With 2+ confirmations nothing may ever switch."""
    s = PathSelector(margin=0.2, confirmations=2)
    s.update(dg(0.3, 0.9), SRC, DST)
    for i in range(100):
        s.update(dg(0.9, 0.3) if i % 2 == 0 else dg(0.3, 0.9), SRC, DST)
    assert s.switches == 0 and s.current == PA


# ------------------------------------------------------------ AdaptiveRouter
def run(router, snap, n):
    return [router.decide(snap) for _ in range(n)]


def test_router_starts_on_path_a_when_healthy():
    r = AdaptiveRouter()
    d = r.decide(snapshot())
    assert d["path_name"] == "A" and d["best_path"] == "A"
    assert d["path"] == ["h1", "s1", "s2", "s4", "h2"]
    assert d["changed"] is False and d["from_path"] is None
    assert d["events"][0]["type"] == "route_change"


@pytest.mark.parametrize("scenario", [
    dict(a_lat=110),                      # delay +100 ms on Path A
    dict(a_loss=5.0),                     # 5 percent loss on Path A
    dict(a_util=0.95, a_lat=60),          # saturated Path A
])
def test_router_reroutes_on_degradation(scenario):
    r = AdaptiveRouter(confirmations=3)
    r.decide(snapshot())
    decisions = run(r, snapshot(**scenario), 3)
    assert [d["changed"] for d in decisions] == [False, False, True]
    assert decisions[-1]["path_name"] == "B"
    assert decisions[-1]["best_path"] == "B"
    assert r.route_changes == 1
    assert "path A cost" in decisions[-1]["reason"]


def test_router_failure_is_immediate_and_reports_link_down():
    r = AdaptiveRouter(confirmations=5)
    r.decide(snapshot())
    d = r.decide(snapshot(a_status="down"))
    assert d["changed"] and d["path_name"] == "B"
    types = [e["type"] for e in d["events"]]
    assert "link_down" in types and "route_change" in types
    assert "unavailable" in d["reason"] and d["path_costs"]["A"] is None


def test_router_congestion_is_not_failure():
    r = AdaptiveRouter(confirmations=3)
    r.decide(snapshot())
    d = r.decide(snapshot(a_status="congested", a_util=0.85))
    assert d["path_name"] == "A"          # congestion alone: hysteresis holds
    assert [e["type"] for e in d["events"]] == ["congestion"]


def test_router_switches_back_after_restoration_only_when_cheaper():
    r = AdaptiveRouter(confirmations=2)
    r.decide(snapshot())
    r.decide(snapshot(a_status="down"))                # failover to B
    assert r.current == "B"
    run(r, snapshot(), 2)                              # A is back and cheaper
    assert r.current == "A"
    assert r.route_changes == 2


def test_router_decisions_are_json_safe():
    r = AdaptiveRouter()
    d = r.decide(snapshot(a_status="down", b_status="down"))
    json.dumps(d, allow_nan=False)                     # no Infinity/NaN anywhere
    json.dumps(r.route_object(d), allow_nan=False)


def test_router_route_object_matches_contract():
    r = AdaptiveRouter()
    obj = r.route_object(r.decide(snapshot()))
    assert set(obj) == {"timestamp", "mode", "path", "path_name", "cost"}
    assert obj["mode"] == "adaptive"


def test_router_tolerates_missing_links_and_reset():
    r = AdaptiveRouter()
    d = r.decide({"links": [link("s1-s2")]})           # incomplete snapshot
    assert d["path_name"] == "A"                       # default path, no crash
    r.reset()
    assert r.current is None and r.route_changes == 0


def test_router_dijkstra_always_agrees_with_cheapest_path():
    import random
    rnd = random.Random(7)
    for _ in range(200):
        snap = snapshot(a_lat=rnd.uniform(5, 300), a_loss=rnd.uniform(0, 20),
                        a_util=rnd.random(), b_lat=rnd.uniform(5, 300),
                        b_loss=rnd.uniform(0, 20), b_util=rnd.random())
        d = AdaptiveRouter().decide(snap)
        costs = d["path_costs"]
        assert d["best_path"] == min(costs, key=lambda n: (costs[n], n))
