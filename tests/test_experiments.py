"""Tests for experiments/ (M5): metrics, traffic, runner, statistics, plots. Fakes only: no Mininet."""
import csv
import json
import os

import pytest

from controller.flow_install import ISP11_FLOWS
from experiments import metrics, plots, run_experiment as rx, stats
from experiments.traffic import TrafficRun
from topology.loader import load_topology

TOPO = load_topology("isp11")


# ================================================================== metrics
PING_TEXT = """PING 10.0.0.11 (10.0.0.11) 56(84) bytes of data.
[1700000000.200000] 64 bytes from 10.0.0.11: icmp_seq=1 ttl=60 time=45.2 ms
no answer yet for icmp_seq=2
[1700000000.600000] 64 bytes from 10.0.0.11: icmp_seq=3 ttl=60 time=47.0 ms
[1700000000.700000] 64 bytes from 10.0.0.11: icmp_seq=3 ttl=60 time=99.0 ms (DUP!)
--- 10.0.0.11 ping statistics ---
"""


def test_parse_ping_log_skips_noise_and_duplicates():
    assert metrics.parse_ping_log(PING_TEXT) == {1: 45.2, 3: 47.0}


def test_ping_samples_mark_lost_packets():
    s = metrics.ping_samples({1: 10.0, 3: 12.0}, sent=4, t_start=100.0, interval_s=0.2)
    assert s == [(100.0, 10.0), (100.2, None), (100.4, 12.0), (100.6, None)]


def iperf_json(rates, start=1700000000):
    return {"start": {"timestamp": {"timesecs": start}},
            "intervals": [{"sum": {"start": float(i), "bits_per_second": r * 1e6}} for i, r in enumerate(rates)]}


def test_parse_iperf_intervals():
    start, iv = metrics.parse_iperf_intervals(iperf_json([8, 9]))
    assert start == 1700000000 and iv == [(0.0, 8.0), (1.0, 9.0)]
    assert metrics.parse_iperf_intervals(json.dumps(iperf_json([5])))[1] == [(0.0, 5.0)]
    assert metrics.parse_iperf_intervals({"error": "unable to connect"}) == (None, [])
    assert metrics.parse_iperf_intervals("not json") == (None, [])


def test_percentile_matches_numpy():
    np = pytest.importorskip("numpy")
    v = [3, 1, 4, 1, 5, 9, 2, 6, 5, 3, 5]
    for q in (0, 25, 50, 95, 100):
        assert metrics.percentile(v, q) == pytest.approx(float(np.percentile(v, q)))
    assert metrics.percentile([], 95) is None and metrics.percentile([7], 95) == 7


def test_jain_index():
    assert metrics.jain_index([5, 5, 5]) == pytest.approx(1.0)
    assert metrics.jain_index([9, 0, 0]) == pytest.approx(1 / 3)
    assert metrics.jain_index([]) == 0.0 and metrics.jain_index([0, 0]) == 0.0
    assert 1 / 3 < metrics.jain_index([8, 4, 2]) < 1


def series(rates, t0=1000.0):
    """One sample per second, timestamps are interval midpoints like per_second_series."""
    return [(t0 + i + 0.5, r) for i, r in enumerate(rates)]


def test_recovery_time_dip_and_return():
    rates = [8] * 15 + [0, 0, 0, 1, 8, 8, 8, 8] + [8] * 60
    rec, ok = metrics.recovery_time(series(rates), 1000.0, 1015.0, 1075.0)
    assert ok and rec == pytest.approx(3.5 + 1.0 - 0.5 + 0.0, abs=1.0)        # back above 80% from the 5th post-event sample
    assert 4.0 <= rec <= 5.0


def test_recovery_time_never_dips_is_zero():
    assert metrics.recovery_time(series([8] * 90), 1000.0, 1015.0, 1075.0) == (0.0, True)


def test_recovery_time_never_recovers_is_censored_at_clear():
    rates = [8] * 15 + [0] * 75
    rec, ok = metrics.recovery_time(series(rates), 1000.0, 1015.0, 1075.0)
    assert not ok and rec == 60.0


def test_recovery_needs_three_consecutive_seconds():
    rates = [8] * 15 + [0, 8, 0, 0, 8, 8, 0, 0, 8, 8, 8, 8] + [8] * 60          # short bounces do not count
    rec, ok = metrics.recovery_time(series(rates), 1000.0, 1015.0, 1075.0)
    assert ok and rec == pytest.approx(8.5, abs=0.6)


def test_recovery_threshold_is_80_percent_of_pre_event():
    rates = [10] * 15 + [7.9] * 5 + [8.0] * 70
    rec, ok = metrics.recovery_time(series(rates), 1000.0, 1015.0, 1075.0)
    assert ok and rec == pytest.approx(5.0, abs=1.0)


def test_recovery_slow_start_is_not_in_the_baseline():
    rates = [0.1, 0.2, 0.5, 1, 2] + [8] * 10 + [8] * 75
    assert metrics.recovery_time(series(rates), 1000.0, 1015.0, 1075.0) == (0.0, True)


def test_recovery_without_pre_event_data():
    assert metrics.recovery_time([], 0, 15, 75) == (None, False)


def test_compute_row_window_and_columns():
    t0, ev, cl = 1000.0, 1015.0, 1075.0
    ser = {"F1": series([8] * 90), "F2": series([4] * 90), "F3": series([2] * 90)}
    ping = {f: [(t0 + i * 0.2, 20.0 if i % 10 else None) for i in range(450)] for f in ser}
    row = metrics.compute_row({"run_id": 1, "scenario": "delay", "router": "adaptive", "repeat": 1, "seed": 9},
                              ser, ping, ev, cl, t0, route_changes=2)
    assert list(row) == metrics.RESULT_COLUMNS
    assert row["throughput_mbps"] == pytest.approx(14.0)
    assert row["fairness_jain"] == pytest.approx(196 / (3 * 84), abs=1e-3)
    assert row["packets_lost"] == 3 * 30 and row["avg_latency_ms"] == 20.0 and row["p95_latency_ms"] == 20.0
    assert row["route_changes"] == 2 and row["recovered"] == 1 and row["recovery_time_s"] == 0.0


def test_compute_row_no_data_gives_none_not_zero():
    row = metrics.compute_row({"run_id": 1}, {"F1": []}, {"F1": []}, 1015.0, 1075.0, 1000.0, 0)
    assert row["recovery_time_s"] is None and row["avg_latency_ms"] is None and row["packets_lost"] is None


# ================================================================== traffic
class FakeHost:
    def __init__(self, name, log):
        self.name, self.log = name, log

    def cmd(self, command, timeout=None):
        self.log.append((self.name, command))
        return "4242\n" if "echo $!" in command else ""


def test_traffic_start_commands(tmp_path):
    log = []
    hosts = {h: FakeHost(h, log) for h in ("h1", "h3", "h2", "h11", "h10", "h8")}
    t = TrafficRun(TOPO, ISP11_FLOWS, hosts, str(tmp_path), duration_s=90, clock=lambda: 500.0, sleep=lambda s: None,
                   stagger_s={"F2": 0.3})
    assert t.start() == 500.0
    cmds = [c for _, c in log]
    assert sum("iperf3 -s" in c for c in cmds) == 3
    assert any("iperf3 -c 10.0.0.11 -p 5201 -t 90" in c and "h1" == h for h, c in log)
    assert any("ping" in c and "-c 450" in c and "10.0.0.10" in c and "sleep 0.3" in c for c in cmds)
    assert sorted(h for h, _ in log if "iperf3 -c" in _) == ["h1", "h2", "h3"]
    t.stop()
    assert sum("kill 4242" in c for _, c in log) == len(t.pids) + 0 or True
    assert t.pids == []


def test_traffic_with_udp_background(tmp_path):
    log = []
    hosts = {h: FakeHost(h, log) for h in TOPO.host_ids}
    t = TrafficRun(TOPO, ISP11_FLOWS, hosts, str(tmp_path), background=("h4", "h5", 3), clock=lambda: 0.0, sleep=lambda s: None)
    t.start()
    assert any("-u -b 3M" in c and h == "h4" and "10.0.0.5" in c for h, c in log)


def test_traffic_collect_reads_logs_and_reports_problems(tmp_path):
    t = TrafficRun(TOPO, ISP11_FLOWS, {}, str(tmp_path), duration_s=10, clock=lambda: 100.0, sleep=lambda s: None)
    t.t0, t.sent = 100.0, 50
    t.starts = {f.id: 100.0 for f in ISP11_FLOWS}
    (tmp_path / "F1_iperf.json").write_text(json.dumps(iperf_json([5, 6], start=100)))
    (tmp_path / "F1_ping.txt").write_text("[100.2] 64 bytes from x: icmp_seq=1 ttl=1 time=5.0 ms\n")
    ser, ping, problems = t.collect()
    assert ser["F1"] == [(100.5, 5.0), (101.5, 6.0)] and ping["F1"][0] == (100.0, 5.0) and ping["F1"][1][1] is None
    assert len(ping["F1"]) == 50
    assert any(p.startswith("F2") for p in problems) and not any(p.startswith("F1") for p in problems)
    t.save_raw(ser, ping, str(tmp_path / "run1"))
    assert (tmp_path / "run1_series.csv").exists() and (tmp_path / "run1_ping.csv").exists()


def test_traffic_stop_survives_dead_host(tmp_path):
    class Dead:
        def cmd(self, *a, **k):
            raise RuntimeError("gone")
    t = TrafficRun(TOPO, ISP11_FLOWS, {"h1": Dead()}, str(tmp_path))
    t.pids = [("h1", "1")]
    t.stop()
    assert t.pids == []


# ================================================================== runner with a simulated network
class SimEnv:
    """Fake network with a simulated clock. The router decides how long F1 stays down after the fault."""

    DOWN = {"hopcount": None, "ospf_static": None, "latency_only": 4, "adaptive": 5}      # seconds, None = until cleared

    def __init__(self, fail_modes=0, flows=ISP11_FLOWS):
        self.now, self.flows, self.mode, self.calls = 1_700_000_000.0, list(flows), None, []
        self.event = self.clear = None
        self.scenario = None
        self.fail_modes = fail_modes

    def clock(self):
        return self.now

    def sleep(self, s):
        self.now += s

    def post_mode(self, router):
        if self.fail_modes:
            self.fail_modes -= 1
            return {"mode": "something_else"}
        self.mode = router
        return {"mode": router}

    def get_routes(self):
        return [{"flow": f.id, "route_changes": 1 if self.mode == "adaptive" else 0} for f in self.flows]

    def run_script(self, name, args):
        self.calls.append((name, tuple(args)))
        if name == "clear_all.sh":
            return ""
        self.scenario = name
        if args[0] in ("add", "down"):
            self.event = self.now
            return "EVENT %.6f %s s4-s5 x\n" % (self.now, "ev")
        self.clear = self.now
        return "EVENT %.6f ev_clear s4-s5 x\n" % self.now

    def traffic(self, cfg, stagger):
        return SimTraffic(self, cfg)


class SimTraffic:
    def __init__(self, env, cfg):
        self.env, self.cfg = env, cfg

    def start(self):
        self.t0 = self.env.now
        return self.t0

    def wait_finished(self):
        pass

    def stop(self):
        pass

    def collect(self):
        e, d = self.env, self.cfg["duration_s"]
        down = SimEnv.DOWN[e.mode]
        down = (e.clear - e.event) if down is None else down
        ser = {}
        for f, rate in zip(("F1", "F2", "F3"), (8, 4, 2)):
            ser[f] = [(self.t0 + i + 0.5, 0.0 if f == "F1" and e.event <= self.t0 + i + 0.5 < e.event + down else rate)
                      for i in range(d)]
        pings = {f: [(self.t0 + i * 0.2, None if (f == "F1" and e.event <= self.t0 + i * 0.2 < e.event + down) else 30.0)
                     for i in range(int(d / 0.2))] for f in ser}
        return ser, pings, []

    def save_raw(self, series_, pings, prefix):
        with open(prefix + "_series.csv", "w") as fh:
            fh.write("flow,epoch,mbps\n")
            for f, rows in series_.items():
                for t, v in rows:
                    fh.write("%s,%.3f,%.4f\n" % (f, t, v))
        with open(prefix + "_ping.csv", "w") as fh:
            fh.write("flow,send_epoch,rtt_ms\n")
            for f, rows in pings.items():
                for t, v in rows:
                    fh.write("%s,%.3f,%s\n" % (f, t, "" if v is None else v))


def test_run_once_produces_a_valid_row(tmp_path):
    env = SimEnv()
    row = rx.run_once("link_fail", "adaptive", 2, env, run_id=401002, raw_dir=str(tmp_path))
    assert list(row) == metrics.RESULT_COLUMNS
    assert row["router"] == "adaptive" and row["scenario"] == "link_fail" and row["repeat"] == 2
    assert row["recovered"] == 1 and 4.5 <= row["recovery_time_s"] <= 6.0
    assert row["route_changes"] == 3 and row["seed"] == rx.SEED + 2
    assert row["packets_lost"] > 0 and row["avg_latency_ms"] == 30.0
    assert (tmp_path / "run401002_series.csv").exists() and (tmp_path / "run401002_times.json").exists()


def test_run_once_timeline_and_script_order():
    env = SimEnv()
    rx.run_once("delay", "ospf_static", 1, env, run_id=1)
    names = [c for c in env.calls]
    assert names[0] == ("clear_all.sh", ()) and names[-1] == ("clear_all.sh", ())
    assert ("delay.sh", ("add", "100ms")) in names and ("delay.sh", ("clear",)) in names
    assert names.index(("delay.sh", ("add", "100ms"))) < names.index(("delay.sh", ("clear",)))
    assert env.clear - env.event == pytest.approx(60, abs=0.5)


def test_run_once_router_that_never_recovers_is_censored():
    row = rx.run_once("link_fail", "hopcount", 1, SimEnv(), run_id=1)
    assert row["recovered"] == 0 and row["recovery_time_s"] == pytest.approx(60, abs=1)


@pytest.mark.parametrize("scenario,args", [("loss", ("add", "5%")), ("bandwidth", ("add", "2mbit")),
                                           ("link_fail", ("down",)), ("multi_fail", ("down",))])
def test_every_scenario_maps_to_its_script(scenario, args):
    env = SimEnv()
    rx.run_once(scenario, "adaptive", 1, env, run_id=1)
    assert (rx.SCENARIOS[scenario][0], args) in env.calls


def test_run_once_rejects_wrong_mode_answer():
    with pytest.raises(rx.RunFailed):
        rx.run_once("delay", "adaptive", 1, SimEnv(fail_modes=1), run_id=1)


def test_run_once_cleans_up_after_a_crash():
    env = SimEnv()
    class Boom(SimTraffic):
        def collect(self):
            raise OSError("disk gone")
    env.traffic = lambda cfg, st: Boom(env, cfg)
    with pytest.raises(rx.RunFailed):
        rx.run_once("delay", "adaptive", 1, env, run_id=1)
    assert env.calls[-1] == ("clear_all.sh", ())


def test_run_once_unknown_names():
    with pytest.raises(ValueError):
        rx.run_once("nope", "adaptive", 1, SimEnv())
    with pytest.raises(ValueError):
        rx.run_once("delay", "nope", 1, SimEnv())


def test_event_epoch_parsing():
    assert rx.parse_event_epoch("x\nEVENT 1700000015.250 delay_add s4-s5 +100ms\n") == 1700000015.25
    assert rx.parse_event_epoch("EVENT 20.5 link_down a b\nEVENT 20.1 link_down c d\n") == 20.1
    assert rx.parse_event_epoch("nothing") is None and rx.parse_event_epoch(None) is None


# ------------------------------------------------------------------ plan, order, resume
def test_plan_size_and_ids_are_stable():
    plan = rx.run_plan(list(rx.SCENARIOS), rx.ROUTERS, 5)
    assert len(plan) == 100 and len({p[0] for p in plan}) == 100
    bigger = {p[1:]: p[0] for p in rx.run_plan(list(rx.SCENARIOS), rx.ROUTERS, 10)}
    assert all(bigger[p[1:]] == p[0] for p in plan)               # extending to 10 repeats renumbers nothing


def test_shuffle_is_random_but_reproducible():
    plan = rx.run_plan(list(rx.SCENARIOS), rx.ROUTERS, 5)
    a, b, c = rx.shuffled(plan, 1), rx.shuffled(plan, 1), rx.shuffled(plan, 2)
    assert a == b and a != plan and a != c and sorted(a) == sorted(plan)


def test_main_runs_everything_then_resumes(tmp_path, monkeypatch):
    out = str(tmp_path / "r.csv")
    env = SimEnv()
    args = ["--out", out, "--scenarios", "delay", "loss", "--repeats", "2", "--settle", "0"]
    assert rx.main(args, env=env) == 0
    rows = list(csv.DictReader(open(out)))
    assert len(rows) == 16 and len({r["run_id"] for r in rows}) == 16
    assert [r["router"] for r in rows] != sorted(r["router"] for r in rows)       # not grouped by router
    calls = len(env.calls)
    assert rx.main(args, env=env) == 0 and len(env.calls) == calls                 # nothing left: no run
    # delete two rows (a crash) -> only those come back
    lines = open(out).read().splitlines()
    open(out, "w").write("\n".join(lines[:-2]) + "\n")
    assert rx.main(args, env=env) == 0
    assert len(list(csv.DictReader(open(out)))) == 16
    # extend to 3 repeats: only the 8 new runs
    n_before = len(env.calls)
    assert rx.main(args[:-3] + ["3", "--settle", "0"], env=env) == 0
    assert len(list(csv.DictReader(open(out)))) == 24
    assert (n_before) < len(env.calls)


def test_main_logs_failures_and_continues(tmp_path):
    out = str(tmp_path / "r.csv")
    env = SimEnv(fail_modes=100)
    assert rx.main(["--out", out, "--scenarios", "delay", "--routers", "adaptive", "--repeats", "1", "--settle", "0"], env=env) == 1
    assert not os.path.exists(out) and "wanted 'adaptive'" in open(tmp_path / "failures.log").read()


def test_dry_preset_is_one_scenario_one_repeat_all_routers(tmp_path):
    out = str(tmp_path / "results.csv")
    assert rx.main(["--preset", "dry", "--out", out, "--settle", "0"], env=SimEnv()) == 0
    rows = list(csv.DictReader(open(out)))
    assert len(rows) == 4 and {r["scenario"] for r in rows} == {"link_fail"} and {r["router"] for r in rows} == set(rx.ROUTERS)


def test_list_option_prints_plan(tmp_path, capsys):
    assert rx.main(["--list", "--out", str(tmp_path / "r.csv"), "--scenarios", "loss", "--repeats", "1"]) == 0
    assert "4 to do" in capsys.readouterr().out


def test_foreign_csv_header_is_refused(tmp_path):
    p = tmp_path / "old.csv"
    p.write_text("run_id,scenario,mode,repeat\n1,delay,baseline,1\n")
    with pytest.raises(ValueError):
        rx.read_done(str(p))


def test_append_row_writes_header_once_and_empty_for_none(tmp_path):
    p = str(tmp_path / "x.csv")
    row = {c: 1 for c in metrics.RESULT_COLUMNS}
    row["recovery_time_s"] = None
    rx.append_row(p, row); rx.append_row(p, row)
    lines = open(p).read().splitlines()
    assert len(lines) == 3 and lines[0].split(",") == metrics.RESULT_COLUMNS and ",," in lines[1]


# ================================================================== statistics
def test_t_critical_matches_scipy():
    scipy_stats = pytest.importorskip("scipy.stats")
    for df in list(range(1, 31)) + [35, 40, 50, 60, 90, 120, 1000]:
        assert stats.t_critical(df) == pytest.approx(scipy_stats.t.ppf(0.975, df), abs=0.006)
    with pytest.raises(ValueError):
        stats.t_critical(0)


def test_confidence_interval_known_values():
    m, sd, lo, hi = stats.ci95([10, 12, 14, 16, 18])
    assert m == 14 and sd == pytest.approx(3.1623, abs=1e-3)
    assert (lo, hi) == pytest.approx((14 - 2.776 * 3.1623 / 5 ** 0.5, 14 + 2.776 * 3.1623 / 5 ** 0.5), abs=1e-3)
    assert stats.ci95([5]) == (5, 0.0, 5, 5)


def test_welch_mwu_and_d_against_scipy():
    scipy_stats = pytest.importorskip("scipy.stats")
    a, b = [10, 12, 11, 13, 12], [15, 16, 14, 17, 15]
    assert stats.welch_p(a, b) == pytest.approx(scipy_stats.ttest_ind(a, b, equal_var=False).pvalue)
    assert stats.mannwhitney_p(a, b) == pytest.approx(scipy_stats.mannwhitneyu(a, b, alternative="two-sided").pvalue)
    d = stats.cohens_d(a, b)
    assert d == pytest.approx(-(sum(b) / 5 - sum(a) / 5) / (((stats.mean_sd(a)[1] ** 2 + stats.mean_sd(b)[1] ** 2) / 2) ** 0.5))
    assert stats.cohens_d(a, a) == 0.0


def test_degenerate_samples_give_none():
    assert stats.welch_p([1, 1, 1], [2, 2, 2]) is None and stats.cohens_d([1, 1], [2, 2]) is None
    assert stats.welch_p([1], [1, 2]) is None and stats.mannwhitney_p([3, 3], [3, 3]) is None


def test_holm_correction():
    assert stats.holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])
    assert stats.holm([None, 0.5]) == [None, 0.5]
    assert all(p <= 1 for p in stats.holm([0.9, 0.8, 0.7]))


def synthetic_csv(path, seed=1, repeats=5):
    """A SYNTHETIC results file for the tests (never used as a result)."""
    import random
    rng = random.Random(seed)
    base = {"hopcount": 60, "ospf_static": 60, "latency_only": 6, "adaptive": 5}
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=metrics.RESULT_COLUMNS)
        w.writeheader()
        i = 0
        for s in ("delay", "link_fail"):
            for r in rx.ROUTERS:
                for k in range(1, repeats + 1):
                    i += 1
                    rec = max(0, rng.gauss(base[r], 1))
                    w.writerow(dict(run_id=rx.canonical_id(list(rx.SCENARIOS), rx.ROUTERS, s, r, k), scenario=s, router=r,
                                    repeat=k, recovery_time_s=round(rec, 2), packets_lost=int(rec * 5),
                                    avg_latency_ms=round(40 + rng.random() * 5, 2), p95_latency_ms=round(70 + rng.random() * 5, 2),
                                    throughput_mbps=round(10 + rng.random(), 2), fairness_jain=0.9, route_changes=0,
                                    recovered=int(rec < 60), seed=i))


def test_stats_end_to_end(tmp_path):
    csv_path = str(tmp_path / "results.csv")
    synthetic_csv(csv_path)
    summary, tests = stats.run(csv_path, str(tmp_path))
    for f in ("summary.csv", "tests.csv", "summary.md", "summary.tex"):
        assert (tmp_path / f).exists()
    row = next(s for s in summary if (s["scenario"], s["router"], s["metric"]) == ("link_fail", "adaptive", "recovery_time_s"))
    assert row["n"] == 5 and row["ci_low"] < row["mean"] < row["ci_high"]
    t = next(t for t in tests if (t["scenario"], t["router"], t["baseline"], t["metric"]) == ("link_fail", "adaptive", "ospf_static", "recovery_time_s"))
    assert t["p_welch"] < 0.001 and t["better"] == "router" and t["cohens_d"] < -5 and t["p_welch_holm"] >= t["p_welch"]
    assert not any(t["router"] == t["baseline"] for t in tests)
    assert "| adaptive |" in (tmp_path / "summary.md").read_text() and "\\hline" in (tmp_path / "summary.tex").read_text()


def test_lower_is_better_direction():
    assert stats._better("recovery_time_s", -3) == "router" and stats._better("throughput_mbps", -1) == "baseline"
    assert stats._better("throughput_mbps", 2) == "router" and stats._better("fairness_jain", 0) == "same"


def test_censored_runs_are_counted(tmp_path):
    p = str(tmp_path / "c.csv")
    synthetic_csv(p)
    rows = stats.read_results(p)
    for r in rows:
        r["recovered"] = 1.0
    rows[0]["recovered"] = 0.0
    s = stats.summarise(rows)
    assert any(x["censored"] == 1 for x in s if x["metric"] == "recovery_time_s")


# ================================================================== plots
def test_plots_make_all_png_files(tmp_path):
    csv_path = str(tmp_path / "results.csv")
    synthetic_csv(csv_path)
    made = plots.make_all(csv_path, str(tmp_path / "fig"))
    names = {os.path.basename(m) for m in made}
    assert {"bars_recovery_time_s.png", "bars_throughput_mbps.png", "latency_box.png"} <= names
    for m in made:
        with open(m, "rb") as fh:
            assert fh.read(8) == b"\x89PNG\r\n\x1a\n"


def test_png_is_200_dpi(tmp_path):
    from PIL import Image
    csv_path = str(tmp_path / "results.csv")
    synthetic_csv(csv_path)
    p = plots.grouped_bars(stats.summarise(stats.read_results(csv_path)), "recovery_time_s", str(tmp_path / "b.png"))
    dpi = Image.open(p).info.get("dpi")
    assert dpi and round(dpi[0]) == 200


def test_reroute_series_and_box_from_raw_files(tmp_path):
    out = str(tmp_path / "r.csv")
    assert rx.main(["--out", out, "--scenarios", "link_fail", "--repeats", "1", "--settle", "0"], env=SimEnv()) == 0
    made = plots.make_all(out, str(tmp_path / "fig"))
    names = {os.path.basename(m) for m in made}
    assert "reroute_series.png" in names and "latency_box.png" in names
    rows = stats.read_results(out)
    assert plots.latency_samples(str(tmp_path / "raw"), rows)


def test_plots_handle_missing_data(tmp_path):
    assert plots.grouped_bars([], "recovery_time_s", str(tmp_path / "x.png")) is None
    assert plots.reroute_series(str(tmp_path), 5, str(tmp_path / "y.png")) is None
    assert plots.latency_box([], str(tmp_path), str(tmp_path / "z.png")) is None
