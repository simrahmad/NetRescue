"""Tests for dashboard/ (M4): sources, Flask routes, results summary, mock generator, dev API."""
import csv
import json
from pathlib import Path

import pytest

from dashboard import make_mock, sources
from dashboard.app import create_app, read_results, summarize
from dashboard.dev_api import create_dev_app
from experiments.metrics import RESULT_COLUMNS
from topology.loader import load_topology

ROOT = Path(__file__).resolve().parent.parent
MOCK = ROOT / "data" / "mock_metrics.json"
REPLAY = ROOT / "data" / "demo_run.json"
TOPO = load_topology("isp11")


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


# ------------------------------------------------------------------ mock file and generator
def test_mock_file_has_the_contract_keys_and_isp11_content():
    d = json.loads(MOCK.read_text())
    assert set(d) == {"topology", "metrics", "current_route", "events"}
    assert len([n for n in d["topology"]["nodes"] if n["type"] == "switch"]) == 11
    assert all("pos" in n for n in d["topology"]["nodes"] if n["type"] == "switch")
    assert len([l for l in d["topology"]["links"] if l["routed"]]) == 14 and len(d["metrics"]["links"]) == 14
    assert [r["flow"] for r in d["current_route"]] == ["F1", "F2", "F3"]
    assert all(r["links"] for r in d["current_route"])


def test_committed_files_match_the_generator():
    assert json.loads(MOCK.read_text()) == json.loads(json.dumps(make_mock.build_mock(TOPO)))
    assert json.loads(REPLAY.read_text()) == json.loads(json.dumps(make_mock.build_replay(TOPO)))


def test_replay_recording_shows_the_reroute_and_the_return():
    d = json.loads(REPLAY.read_text())
    assert d["simulated"] is True and "SIMULATED" in d["note"]
    f1 = [(f["t"], f["current_route"][0]["path_name"]) for f in d["frames"]]
    before = next(p for t, p in f1 if t == 0)
    during = next(p for t, p in f1 if t == 30)
    after = next(p for t, p in f1 if t == 90)
    assert before != during and before == after
    assert "s4-s5" not in during
    assert d["frames"][-1]["t"] == 90
    assert any(l["status"] == "down" for l in d["frames"][20]["metrics"]["links"])


def test_sample_results_are_in_schema_v2():
    with open(ROOT / "dashboard" / "sample_results.csv", newline="") as fh:
        r = csv.DictReader(fh)
        assert r.fieldnames == RESULT_COLUMNS
        assert len(list(r)) == 100


# ------------------------------------------------------------------ sources
def test_mock_source_reroutes_f1_over_time():
    c = Clock()
    m = sources.MockSource(MOCK, c, jitter=False)
    first = m.current_route()[0]
    c.t += 13
    second = m.current_route()[0]
    assert first["switches"] != second["switches"] and second["route_changes"] == 1
    assert [e["type"] for e in m.events()][-1] == "route_change" and m.events()[-1]["flow"] == "F1"
    c.t += 12
    assert m.current_route()[0]["switches"] == first["switches"]
    assert second["links"] and second["cost"] > 0


def test_mock_source_time_stamps_move_and_jitter_stays_valid():
    c = Clock()
    m = sources.MockSource(MOCK, c, jitter=True, seed=1)
    a = m.metrics()
    c.t += 2
    b = m.metrics()
    assert a["timestamp"] != b["timestamp"]
    assert all(0 <= l["util"] <= 1 for l in b["links"])


def test_mock_set_mode_validates_and_alias():
    m = sources.MockSource(MOCK, Clock())
    assert m.set_mode("baseline")["mode"] == "hopcount"
    assert m.current_route()[0]["mode"] == "hopcount"
    with pytest.raises(sources.SourceError):
        m.set_mode("nonsense")


def test_replay_source_loops_and_follows_the_clock():
    c = Clock()
    r = sources.ReplaySource(REPLAY, c)
    p0 = r.current_route()[0]["path_name"]
    c.t += 30
    assert r.current_route()[0]["path_name"] != p0
    assert r.position()["t"] == 30
    c.t += 61.5
    assert r.position()["t"] < 5                        # wrapped around
    assert r.set_mode("ospf_static")["mode"] == "ospf_static"


def test_replay_missing_or_empty_file(tmp_path):
    with pytest.raises(sources.SourceError):
        sources.ReplaySource(tmp_path / "none.json")
    (tmp_path / "e.json").write_text('{"frames": []}')
    with pytest.raises(sources.SourceError):
        sources.ReplaySource(tmp_path / "e.json")


class FakeResp:
    def __init__(self, data, ok=True):
        self.data, self.ok = data, ok

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError("HTTP 500")

    def json(self):
        return self.data


class FakeHttp:
    def __init__(self, route):
        self.calls, self.route = [], route

    def request(self, method, url, json=None, timeout=None):
        self.calls.append((method, url, json))
        if url.endswith("/boom"):
            raise OSError("refused")
        return FakeResp(self.route if url.endswith("current_route") else {"mode": "adaptive"})


def test_live_source_normalises_week1_route_and_posts_mode():
    http = FakeHttp({"mode": "adaptive", "path": ["h1", "s1", "h2"], "path_name": "A", "cost": 0.2})
    live = sources.LiveSource("http://x:8080/", http)
    r = live.current_route()
    assert isinstance(r, list) and r[0]["flow"] == "F1" and r[0]["links"] == []
    live.set_mode("baseline", {"margin": 0.1})
    assert http.calls[-1] == ("POST", "http://x:8080/mode", {"mode": "hopcount", "params": {"margin": 0.1}})


def test_live_source_wraps_every_failure():
    class Down:
        def request(self, *a, **k):
            raise ConnectionError("refused")
    with pytest.raises(sources.SourceError, match="controller at"):
        sources.LiveSource("http://x", Down()).metrics()


def test_make_source_kinds():
    assert sources.make_source("1", ROOT, "u").kind == "mock"
    assert sources.make_source("replay", ROOT, "u").kind == "replay"
    assert sources.make_source("0", ROOT, "u").kind == "live"
    with pytest.raises(ValueError):
        sources.make_source("what", ROOT, "u")


# ------------------------------------------------------------------ Flask app
@pytest.fixture
def client(tmp_path):
    return create_app(sources.MockSource(MOCK, Clock(), jitter=False), tmp_path).test_client()


def test_all_data_routes_answer(client):
    for name in ("topology", "metrics", "current_route", "events", "source", "mode"):
        r = client.get("/api/" + name)
        assert r.status_code == 200, name
    assert client.get("/api/nope").status_code == 404
    assert isinstance(client.get("/api/current_route").json, list)
    assert client.get("/").status_code == 200 and client.get("/comparison").status_code == 200


def test_pages_load_chart_library_locally(client):
    for page in ("/", "/comparison"):
        html = client.get(page).get_data(as_text=True)
        assert "vendor/chart.umd.js" in html and "cdnjs" not in html
    assert (ROOT / "dashboard" / "static" / "vendor" / "chart.umd.js").is_file()


def test_mode_post_validation(client):
    assert client.post("/api/mode", json={"mode": "latency_only"}).json["mode"] == "latency_only"
    assert client.get("/api/mode").json["mode"] == "latency_only"
    assert client.post("/api/mode", json={"mode": "zzz"}).status_code == 400
    assert client.post("/api/mode", json={"nomode": 1}).status_code == 400
    assert client.post("/api/mode", data="not json", content_type="text/plain").status_code == 400


def test_source_failure_is_a_502_with_a_message():
    class Down(sources.LiveSource):
        def _request(self, *a, **k):
            raise sources.SourceError("controller at x: refused")
    c = create_app(Down("http://x")).test_client()
    r = c.get("/api/metrics")
    assert r.status_code == 502 and "refused" in r.json["error"]
    assert c.post("/api/mode", json={"mode": "adaptive"}).status_code == 502


def test_replay_source_info_has_position(tmp_path):
    c = create_app(sources.ReplaySource(REPLAY, Clock()), tmp_path).test_client()
    info = c.get("/api/source").json
    assert info["kind"] == "replay" and info["simulated"] and "SIMULATED" in info["note"] and info["duration"] == 90


# ------------------------------------------------------------------ results
def write_results(path, rows):
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=RESULT_COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in RESULT_COLUMNS})


def rows(router="adaptive", scenario="delay", values=(4, 5, 6, 5, 5), recovered=1):
    return [dict(run_id=i, scenario=scenario, router=router, repeat=i + 1, recovery_time_s=v, packets_lost=10 + i,
                 avg_latency_ms=50, p95_latency_ms=80, throughput_mbps=12, fairness_jain=0.9, route_changes=1,
                 recovered=recovered, seed=1) for i, v in enumerate(values)]


def test_no_files_means_sample(client):
    j = client.get("/api/results").json
    assert j["kind"] == "sample" and j["sample"] is True and len(j["summary"]) == 20


def test_full_file_is_preferred_and_dry_run_is_labelled(tmp_path):
    write_results(tmp_path / "dry_run.csv", rows(values=(5,)))
    c = create_app(sources.MockSource(MOCK, Clock()), tmp_path).test_client()
    assert c.get("/api/results").json["kind"] == "dry"
    write_results(tmp_path / "results.csv", rows())
    j = c.get("/api/results").json
    assert j["kind"] == "full" and j["runs"] == 5 and not j["sample"]


def test_summary_has_ci_and_censored_count(tmp_path):
    r = rows(values=(10, 12, 14, 16, 18))
    r[0]["recovered"] = 0
    s = summarize(r)[0]
    m = s["recovery_time_s"]
    assert m["mean"] == 14 and m["n"] == 5 and m["ci_low"] < 14 < m["ci_high"]
    assert m["ci_high"] == pytest.approx(14 + 2.776 * 3.1623 / 5 ** 0.5, abs=0.01)
    assert s["censored"] == 1


def test_single_run_has_no_interval_and_blank_cells_are_skipped():
    r = rows(values=(5,))
    r[0]["packets_lost"] = ""
    s = summarize(r)[0]
    assert s["recovery_time_s"]["ci_low"] == s["recovery_time_s"]["ci_high"] == 5
    assert s["packets_lost"]["mean"] is None and s["packets_lost"]["n"] == 0


def test_empty_results_file_falls_back_to_sample(tmp_path):
    (tmp_path / "results.csv").write_text("")
    _, kind = read_results(tmp_path)
    assert kind == "sample"


def test_header_only_file_gives_empty_summary(tmp_path):
    write_results(tmp_path / "results.csv", [])
    (tmp_path / "results.csv").write_text(",".join(RESULT_COLUMNS) + "\n")
    # a header-only file has size > 0 but no rows: the page must show its empty state, not crash
    c = create_app(sources.MockSource(MOCK, Clock()), tmp_path).test_client()
    j = c.get("/api/results").json
    assert j["kind"] == "full" and j["summary"] == []


def test_week1_csv_with_mode_column_is_still_readable(tmp_path):
    (tmp_path / "results.csv").write_text("run_id,scenario,mode,repeat,recovery_time_s\n1,delay,baseline,1,17.4\n2,delay,adaptive,1,6\n")
    c = create_app(sources.MockSource(MOCK, Clock()), tmp_path).test_client()
    assert {s["router"] for s in c.get("/api/results").json["summary"]} == {"hopcount", "adaptive"}


def test_stats_summary_agrees_with_the_experiments_package(tmp_path):
    from experiments import stats
    r = rows(values=(3, 5, 4, 8, 6))
    write_results(tmp_path / "results.csv", r)
    ours = summarize(read_results(tmp_path)[0])[0]["recovery_time_s"]
    ref = stats.ci95([3, 5, 4, 8, 6])
    assert (ours["mean"], ours["sd"]) == pytest.approx(ref[:2], abs=1e-3) and ours["ci_low"] == pytest.approx(ref[2], abs=1e-3)


# ------------------------------------------------------------------ fake controller API
def test_dev_api_runs_the_real_routers():
    c = create_dev_app(clock=Clock()).test_client()
    assert len(c.get("/metrics").json["links"]) == 14
    routes = c.get("/current_route").json
    assert [r["flow"] for r in routes] == ["F1", "F2", "F3"] and routes[0]["links"]
    assert c.get("/current_route?flow=F2").json["flow"] == "F2"
    assert c.get("/current_route?flow=F9").status_code == 404
    assert c.post("/mode", json={"mode": "hopcount"}).json["mode"] == "hopcount"
    assert c.post("/mode", json={"mode": "bogus"}).status_code == 400
    assert c.get("/dev/scenario/nope").status_code == 404


def test_dev_api_fail_scenario_reroutes_and_dashboard_can_read_it():
    clock = Clock()
    dev = create_dev_app(clock=clock).test_client()
    c = create_dev_app  # noqa: F841
    before = dev.get("/current_route").json[0]["path_name"]
    dev.get("/dev/scenario/fail")
    clock.t += 2
    after = dev.get("/current_route").json[0]
    assert after["path_name"] != before and "s4-s5" not in after["path_name"]
    assert any(e["type"] == "link_down" for e in dev.get("/events").json)
    # the dashboard's live source normalises the same payload
    class Http:
        def request(self, method, url, json=None, timeout=None):
            r = dev.open(url.replace("http://dev", ""), method=method, json=json)
            return FakeResp(r.json, r.status_code < 400)
    live = sources.LiveSource("http://dev", Http())
    assert live.current_route()[0]["path_name"] == after["path_name"]
    assert live.set_mode("adaptive")["mode"] == "adaptive"


def test_mock_marks_the_abandoned_link_congested_after_the_reroute():
    c = Clock()
    m = sources.MockSource(MOCK, c, jitter=False)
    banned = "s4-s5"                                         # second link of F1's first path
    assert next(l for l in m.metrics()["links"] if l["link"] == banned)["status"] == "up"
    c.t += 13
    assert next(l for l in m.metrics()["links"] if l["link"] == banned)["status"] == "congested"
