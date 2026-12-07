"""Tests for routing/bench.py and routing/sweep.py.  OWNER: Zainab

The numbers they produce go into the report, so the helpers must be right: the log-log
fit, the trace physics, and the way "time to reroute" is measured (a flow that never
reroutes must be penalised, a flow that was not on the faulted link must not be counted).
"""
import math
import os

import pytest

from routing import load_topology, make_router
from routing import bench, sweep

TOPO = load_topology("isp11")


# ------------------------------------------------------------------- bench
def test_fit_loglog_recovers_exact_power_laws():
    xs = [10, 20, 40, 80, 160]
    slope, intercept, r2 = bench.fit_loglog(xs, [3 * x ** 2 for x in xs])
    assert slope == pytest.approx(2.0) and math.exp(intercept) == pytest.approx(3.0) and r2 == pytest.approx(1.0)
    slope, _, _ = bench.fit_loglog(xs, [5.0 * x for x in xs])
    assert slope == pytest.approx(1.0)
    c, r2 = bench.fit_through_origin([1, 2, 3, 4], [2.5, 5.0, 7.5, 10.0])
    assert c == pytest.approx(2.5) and r2 == pytest.approx(1.0)


def test_random_graph_is_connected_with_the_requested_density():
    g, edges = bench.random_graph(200, avg_degree=6, seed=3)
    assert edges == 600 and sum(len(v) for v in g.values()) == 2 * edges
    dist, _ = bench.single_source(g, "s0")
    assert len(dist) == 200                               # connected
    assert bench.random_graph(50, seed=7)[0] == bench.random_graph(50, seed=7)[0]     # reproducible
    g, edges = bench.random_graph(5, avg_degree=100, seed=1)    # cannot exceed the complete graph
    assert edges == 10
    assert bench.default_sizes()[0] == 10 and bench.default_sizes()[-1] == 1000


def test_time_call_returns_positive_median_and_min():
    med, best = bench.time_call(lambda: sum(range(100)), min_total_s=0.005, repeats=3)
    assert 0 < best <= med


def test_bench_quick_run_writes_files_and_a_sane_slope(tmp_path):
    result = bench.run(str(tmp_path), quick=True, plot=True)
    for name in ("data/bench_shortest_path.csv", "data/bench_decide.csv", "data/bench_summary.md",
                 "figures/bench_shortest_path.png"):
        assert os.path.getsize(tmp_path / name) > 0, name
    assert 0.5 < result["slope"] < 2.2                    # near-linear for sparse graphs
    assert [r["router"] for r in result["decide"]] == ["hopcount", "ospf_static", "latency_only", "adaptive"]
    assert all(0 < r["round_median_ms"] < 50 for r in result["decide"])    # well inside a 1.5 s cycle
    assert "slope" in result["summary"] and "Python" in result["summary"]


# ------------------------------------------------------------------- sweep
def test_trace_physics_without_noise():
    import random
    link = TOPO.link("s4-s5")                             # 20 Mbit/s, 5 ms
    m = sweep.link_metrics(link, 0.0, {}, random.Random(0), noise=0.0)
    assert m["latency_ms"] == pytest.approx(10.0) and m["loss_pct"] == 0 and m["util"] == 0
    assert m["status"] == "up"
    m = sweep.link_metrics(link, 10.0, {}, random.Random(0), noise=0.0)       # half loaded
    assert m["util"] == pytest.approx(0.5) and m["latency_ms"] == pytest.approx(10 + 30 * 0.125)
    m = sweep.link_metrics(link, 19.5, {}, random.Random(0), noise=0.0)
    assert m["status"] == "congested"
    m = sweep.link_metrics(link, 0.0, {"add_latency_ms": 100.0, "add_loss_pct": 5.0}, random.Random(0), 0.0)
    assert m["latency_ms"] == pytest.approx(110.0) and m["loss_pct"] == pytest.approx(5.0)
    m = sweep.link_metrics(link, 6.0, {"cap_mbps": 2.0}, random.Random(0), noise=0.0)    # overloaded
    assert m["util"] == 1.0 and m["loss_pct"] > 10 and m["latency_ms"] > 50
    m = sweep.link_metrics(link, 6.0, {"down": True}, random.Random(0), noise=0.0)
    assert m["status"] == "down" and m["latency_ms"] is None


def test_snapshot_puts_load_on_the_links_of_the_current_paths():
    import random
    paths = {"F1": ["s1", "s4", "s5", "s7", "s8", "s11"], "F3": ["s2", "s4", "s5", "s7", "s8"]}
    snap = sweep.build_snapshot(TOPO, paths, {}, random.Random(0), 0.0, "t")
    util = {l["link"]: l["util"] for l in snap["links"]}
    assert util["s4-s5"] == pytest.approx((3.0 + 3.0) / 20)          # F1 and F3 share it
    assert util["s1-s4"] == pytest.approx(3.0 / 20) and util["s3-s6"] == 0
    assert len(snap["links"]) == 14


def test_simulation_is_reproducible_and_the_control_run_is_calm():
    def run(seed, **kw):
        return sweep.simulate(TOPO, make_router("adaptive", TOPO, **kw), "link_fail", seed)
    assert run(3) == run(3)
    control = sweep.simulate(TOPO, make_router("adaptive", TOPO), "none", seed=1)
    assert control["route_changes"] == 0 and control["n_affected"] == 0


def test_link_failure_is_rerouted_in_the_same_reading_whatever_the_hysteresis():
    for conf in (1, 3, 5):
        r = sweep.simulate(TOPO, make_router("adaptive", TOPO, confirmations=conf, margin=0.4),
                           "link_fail", seed=0)
        assert r["n_affected"] == 2 and r["n_rerouted"] == 2 and r["readings_to_reroute"] == 0
    r = sweep.simulate(TOPO, make_router("adaptive", TOPO), "multi_fail", seed=0)
    assert r["readings_to_reroute"] == 0


def test_confirmations_delay_a_soft_reroute_by_that_many_readings():
    for conf in (1, 3, 5):
        r = sweep.simulate(TOPO, make_router("adaptive", TOPO, confirmations=conf), "delay", seed=0, noise=0.0)
        assert r["readings_to_reroute"] == conf - 1


def test_a_router_that_never_reroutes_is_penalised_not_ignored():
    """With a huge margin a 5 percent loss is never worth leaving s4-s5: time = whole fault."""
    r = sweep.simulate(TOPO, make_router("adaptive", TOPO, margin=0.95), "loss", seed=0, noise=0.0)
    assert r["n_affected"] == 2 and r["n_rerouted"] == 0
    assert r["readings_to_reroute"] == (75 - 15) / 1.5            # the 60 s fault, in readings


def test_flows_already_off_the_faulted_link_are_not_counted():
    """A flow that is not on s4-s5 when the fault starts (here: only F2, which never uses
    it) is not 'affected', so it cannot make the router look fast or slow."""
    r = sweep.simulate(TOPO, make_router("hopcount", TOPO), "none", seed=0)
    assert r["n_affected"] == 0 and math.isnan(r["readings_to_reroute"])


def test_hysteresis_matters_in_the_closed_loop():
    """No margin and one confirmation flap constantly; the defaults do not."""
    eager = sweep.simulate(TOPO, make_router("adaptive", TOPO, margin=0.0, confirmations=1), "none", seed=0)
    calm = sweep.simulate(TOPO, make_router("adaptive", TOPO), "none", seed=0)
    assert eager["route_changes"] > 10 and calm["route_changes"] == 0


def test_summarise_and_tables_on_a_tiny_sweep(tmp_path):
    result = sweep.run(str(tmp_path), quick=True, seeds=1, plot=True)
    rows, summary = result["rows"], result["summary"]
    assert {r["grid"] for r in rows} == {"hysteresis", "weights", "constants", "cooldown"}
    assert {r["scenario"] for r in rows} == set(sweep.SCENARIOS)
    cell = sweep.pick(summary, "hysteresis", "margin 20% conf 3", "delay")[0]
    assert cell["runs"] == 1 and cell["seconds_to_reroute_mean"] == pytest.approx(3.0)
    for name in ("data/sweep_runs.csv", "data/sweep_summary.csv", "data/sweep_tables.md",
                 "figures/sweep_margin_confirmations.png", "figures/sweep_weights.png",
                 "figures/sweep_constants_cooldown.png"):
        assert os.path.getsize(tmp_path / name) > 0, name
    text = (tmp_path / "data" / "sweep_tables.md").read_text()
    assert "False route changes" in text and "Link failures at the default setting" in text
    assert "nan" not in text.split("Link failures")[1].lower()


def test_default_constants_cover_p_ref_l_ref_and_the_util_model():
    labels = [l for l, _ in sweep.default_constants()]
    assert "P_ref 5%" in labels and "L_ref 100 ms" in labels and "util M/M/1" in labels
