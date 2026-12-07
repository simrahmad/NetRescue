"""Tests for the Ryu app and the REST API, run against a fake Ryu (tests/fake_ryu.py).

The decisions are tested in test_controller_core.py; here we check the OpenFlow messages that
leave the app and the HTTP handlers, so wiring mistakes show up without a VM."""
import json
import os

import pytest

import fake_ryu
from fake_ryu import FakeDatapath, FakeRequest, StopLoop
from controller.dev_feed import snapshot as dev_snapshot
from topology.loader import load_topology

TOPO = load_topology("isp11")


@pytest.fixture
def env(monkeypatch):
    for name in ("NETRESCUE_TOPO", "NETRESCUE_FLOWS", "NETRESCUE_ROUTER", "NETRESCUE_DEV_FEED",
                 "NETRESCUE_METRICS_FILE"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


@pytest.fixture
def ryu(env):
    with fake_ryu.installed(env) as state:
        yield state


def make_app(ryu):
    """The Ryu app, built against the fake Ryu. Returns (module, app)."""
    import sys
    module = ryu.load("controller.adaptive_controller")
    app = module.AdaptiveController(wsgi=sys.modules["ryu.app.wsgi"].WSGIApplication())
    return module, app


def connect(module, app, switches=("s4",)):
    dps = {}
    for sw in switches:
        dp = FakeDatapath(TOPO.dpid(sw))
        ev = type("Ev", (), {})()
        ev.msg = type("Msg", (), {"datapath": dp})()
        app.on_switch_features(ev)
        dps[sw] = dp
    return dps


# ------------------------------------------------------------------- start-up
def test_startup_registers_the_api_and_the_live_feed(ryu):
    module, app = make_app(ryu)
    assert [cls.__name__ for cls, _ in ryu.registered] == ["NetRescueApi"]
    assert ryu.registered[0][1] == {"app": app}
    (fn, args), = ryu.spawned
    assert fn.__name__ == "_feed_loop" and args == ("/tmp/netrescue/metrics.json", True)
    assert app.get_state()["mode"] == "adaptive" and len(app.core.flows) == 3


def test_environment_selects_topology_flows_router_and_feed(ryu, env):
    env.setenv("NETRESCUE_ROUTER", "ospf_static")
    env.setenv("NETRESCUE_FLOWS", "A:h1:h11,B:h3:h10")
    env.setenv("NETRESCUE_METRICS_FILE", "/tmp/x.json")
    module, app = make_app(ryu)
    assert app.core.mode == "ospf_static" and [f.id for f in app.core.flows] == ["A", "B"]
    assert ryu.spawned[0][1] == ("/tmp/x.json", True)
    env.setenv("NETRESCUE_DEV_FEED", "/tmp/dev.json")
    ryu.spawned.clear()
    module, app = make_app(ryu)
    assert ryu.spawned[0][1] == ("/tmp/dev.json", False)             # dev feed: every read counts


def test_the_api_is_registered_in_dev_mode_too(ryu, env):
    """Week 1 registered the API only with the dev feed on; now it is always on."""
    module, app = make_app(ryu)
    assert ryu.registered


def test_bad_flow_or_router_environment_fails_at_startup(ryu, env):
    env.setenv("NETRESCUE_FLOWS", "F1:h1:h99")
    with pytest.raises(ValueError):
        make_app(ryu)
    env.setenv("NETRESCUE_FLOWS", "")
    env.setenv("NETRESCUE_ROUTER", "fast")
    with pytest.raises(ValueError):
        make_app(ryu)


# ------------------------------------------------------------ switch connects
def test_a_connecting_switch_is_wiped_then_gets_default_route_and_probe_rules(ryu, env):
    module, app = make_app(ryu)
    app.core.probe_rules = [("s4", "10.0.0.11", 8, 4)]
    dp = connect(module, app)["s4"]
    first = dp.sent[0]
    assert first.kind == "flowmod" and first.command == dp.ofproto.OFPFC_DELETE
    assert first.table_id == dp.ofproto.OFPTT_ALL and first.out_port == dp.ofproto.OFPP_ANY
    assert len(dp.adds(5)) == 11                                         # hop-count route to every host
    routes = dp.adds(10)
    assert sorted(ip for ip, _, _ in routes) == ["10.0.0.1", "10.0.0.11", "10.0.0.2", "10.0.0.8"]
    assert dict((ip, p) for ip, p, _ in routes)["10.0.0.11"] == TOPO.port("s4", "s5")
    probe = [m for m in dp.sent if m.kind == "flowmod" and getattr(m, "priority", 0) == 20]
    assert len(probe) == 1 and probe[0].match.ip_dscp == 8 and probe[0].match.ip_proto == 1
    assert probe[0].match.ipv4_dst == "10.0.0.11"
    assert probe[0].instructions[0].actions[0].port == 4
    for m in dp.sent[1:]:
        assert m.match.eth_type == 0x0800
    assert "s4" in app.datapaths


def test_unknown_datapath_is_ignored(ryu):
    module, app = make_app(ryu)
    dp = FakeDatapath(99)
    ev = type("Ev", (), {})()
    ev.msg = type("Msg", (), {"datapath": dp})()
    app.on_switch_features(ev)
    assert dp.sent == [] and app.datapaths == {}


def test_disconnect_forgets_the_switch(ryu):
    module, app = make_app(ryu)
    dps = connect(module, app, ("s4", "s5"))
    ev = type("Ev", (), {})()
    ev.state, ev.datapath = "dead", dps["s4"]
    app.on_state_change(ev)
    assert list(app.datapaths) == ["s5"]
    ev.state = "main"
    app.on_state_change(ev)
    assert list(app.datapaths) == ["s5"]


# ----------------------------------------------------------------- rerouting
def test_reroute_sends_only_changed_rules_to_connected_switches(ryu):
    module, app = make_app(ryu)
    dps = connect(module, app, ("s2", "s3", "s4", "s5", "s6", "s9", "s10"))
    for dp in dps.values():
        del dp.sent[:]
    app.handle_snapshot(dev_snapshot("normal", TOPO))
    assert all(not dp.sent for dp in dps.values())                        # first reading: nothing to change
    for _ in range(3):
        app.handle_snapshot(dev_snapshot("congest", TOPO))
    sent = {sw: dp.adds(10) for sw, dp in dps.items() if dp.sent}
    assert sent, "a reroute should have sent rules"
    f2_ips = {"10.0.0.10", "10.0.0.3"}
    assert not any(ip in f2_ips for rules in sent.values() for ip, _, _ in rules)   # F2 untouched
    assert all(m.kind == "flowmod" and not hasattr(m, "command") for dp in dps.values() for m in dp.sent)
    assert app.get_state()["route_changes"] == 2


def test_a_switch_that_connects_after_a_reroute_gets_the_current_table(ryu):
    module, app = make_app(ryu)
    early = connect(module, app, ("s2",))["s2"]                            # s2 is on the new F1/F3 paths
    del early.sent[:]
    for _ in range(3):
        app.handle_snapshot(dev_snapshot("congest", TOPO))
    assert early.adds(10)                                                  # connected: changes were sent
    late = connect(module, app, ("s5",))["s5"]                             # connects after the reroute
    got = {ip: port for ip, port, _ in late.adds(10)}
    want = {ip: port for (sw, ip), port in app.core.rules.items() if sw == "s5"}
    assert got == want and want                                            # the CURRENT table, not the start one


def test_a_switch_off_the_new_paths_is_sent_nothing_on_a_reroute(ryu):
    """s4 carried F1 and F3 before the fault; after the reroute no flow uses it. Its old
    rules stay (harmless) and nothing is sent to it."""
    module, app = make_app(ryu)
    s4 = connect(module, app, ("s4",))["s4"]
    del s4.sent[:]
    for _ in range(3):
        app.handle_snapshot(dev_snapshot("congest", TOPO))
    assert s4.sent == []


def test_invalid_snapshot_raises_and_sends_nothing(ryu):
    module, app = make_app(ryu)
    dp = connect(module, app)["s4"]
    n = len(dp.sent)
    with pytest.raises(ValueError):
        app.handle_snapshot({"links": [{"link": "s9-s99"}]})
    assert len(dp.sent) == n


def test_set_mode_resets_and_sends_the_start_rules(ryu):
    module, app = make_app(ryu)
    dps = connect(module, app, ("s2", "s3", "s4", "s5", "s6", "s9", "s10", "s1", "s7", "s8", "s11"))
    app.handle_snapshot(dev_snapshot("normal", TOPO))
    for _ in range(3):
        app.handle_snapshot(dev_snapshot("congest", TOPO))
    for dp in dps.values():
        del dp.sent[:]
    app.set_mode("hopcount")
    assert app.get_state()["mode"] == "hopcount" and app.get_state()["route_changes"] == 0
    assert any(dp.sent for dp in dps.values())                              # rules back to the start paths
    with pytest.raises(ValueError):
        app.set_mode("nonsense")


# ------------------------------------------------------------------ feed loop
def test_live_file_is_processed_once_per_publication(ryu, tmp_path):
    module, app = make_app(ryu)
    path = tmp_path / "metrics.json"
    path.write_text(json.dumps(dev_snapshot("normal", TOPO)))
    seen = []
    app.handle_snapshot = lambda snap: seen.append(snap)
    ryu.max_sleeps = 4
    with pytest.raises(StopLoop):
        app._feed_loop(str(path), True)
    assert len(seen) == 1                                                  # same file read 4x, used once
    ryu.sleeps = 0


def test_dev_feed_counts_every_read_as_a_reading(ryu, tmp_path):
    module, app = make_app(ryu)
    path = tmp_path / "feed.json"
    path.write_text(json.dumps(dev_snapshot("normal", TOPO)))
    seen = []
    app.handle_snapshot = lambda snap: seen.append(snap)
    ryu.max_sleeps = 3
    with pytest.raises(StopLoop):
        app._feed_loop(str(path), False)
    assert len(seen) == 3


def test_feed_loop_survives_missing_and_broken_files(ryu, tmp_path, caplog):
    module, app = make_app(ryu)
    ryu.max_sleeps = 2
    with pytest.raises(StopLoop):
        app._feed_loop(str(tmp_path / "missing.json"), True)               # not published yet: silent
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    ryu.sleeps = 0
    with caplog.at_level("WARNING"):
        with pytest.raises(StopLoop):
            app._feed_loop(str(bad), False)
    assert "metrics feed error" in caplog.text


def test_feed_drives_a_reroute_end_to_end(ryu, tmp_path):
    """The dev-feed test of the brief: write snapshots to the feed file, the controller
    reroutes one flow and leaves the others alone."""
    module, app = make_app(ryu)
    path = tmp_path / "feed.json"
    path.write_text(json.dumps(dev_snapshot("normal", TOPO)))
    ryu.max_sleeps = 1
    for scenario, reads in (("normal", 2), ("congest", 3)):
        path.write_text(json.dumps(dev_snapshot(scenario, TOPO)))
        ryu.max_sleeps, ryu.sleeps = reads, 0
        with pytest.raises(StopLoop):
            app._feed_loop(str(path), False)
    routes = {r["flow"]: r["switches"] for r in app.get_state()["routes"]}
    assert routes["F1"] != ["s1", "s4", "s5", "s7", "s8", "s11"]
    assert routes["F2"] == ["s3", "s6", "s9", "s10"]


# ------------------------------------------------------------------ REST API
def api(ryu, app):
    module = ryu.load("controller.api")
    return module.NetRescueApi(None, None, {"app": app})


def test_every_endpoint_of_the_contract_is_routed(ryu):
    module = ryu.load("controller.api")
    routes = {(fn.route[0], m) for fn in vars(module.NetRescueApi).values()
              if hasattr(fn, "route") for m in fn.route[1]}
    assert routes == {("/topology", "GET"), ("/metrics", "GET"), ("/metrics", "POST"),
                      ("/current_route", "GET"), ("/events", "GET"), ("/mode", "GET"),
                      ("/mode", "POST")}


def test_get_endpoints(ryu):
    module, app = make_app(ryu)
    a = api(ryu, app)
    topo = a.get_topology(FakeRequest()).json
    assert len(topo["nodes"]) == 22 and topo["name"] == "isp11"
    assert a.get_metrics(FakeRequest()).json == {"timestamp": None, "links": []}
    routes = a.get_current_route(FakeRequest()).json
    assert [r["flow"] for r in routes] == ["F1", "F2", "F3"]
    one = a.get_current_route(FakeRequest(query={"flow": "F2"}))
    assert one.status == 200 and one.json["flow"] == "F2" and one.content_type == "application/json"
    assert a.get_current_route(FakeRequest(query={"flow": "F9"})).status == 404
    assert a.get_events(FakeRequest()).json == []
    assert a.get_mode(FakeRequest()).json["mode"] == "adaptive"


def test_post_mode_switches_between_all_four_routers(ryu):
    module, app = make_app(ryu)
    a = api(ryu, app)
    for name in ("ospf_static", "hopcount", "latency_only", "adaptive"):
        r = a.post_mode(FakeRequest(json.dumps({"mode": name}).encode()))
        assert r.status == 200 and r.json["mode"] == name
        assert a.get_mode(FakeRequest()).json["mode"] == name             # GET confirms
        assert all(x["mode"] == name for x in a.get_current_route(FakeRequest()).json)
    r = a.post_mode(FakeRequest(b'{"mode": "baseline"}'))
    assert r.status == 200 and r.json["mode"] == "hopcount"               # old name still works


def test_post_mode_with_params_and_errors(ryu):
    module, app = make_app(ryu)
    a = api(ryu, app)
    ok = a.post_mode(FakeRequest(b'{"mode": "adaptive", "params": {"margin": 0.1, "confirmations": 2}}'))
    assert ok.status == 200 and ok.json["params"] == {"margin": 0.1, "confirmations": 2}
    for body in (b"", b"nope", b'{"mode": "fast"}', b'{"mode": "adaptive", "params": {"bogus": 1}}',
                 b'{"mode": "adaptive", "params": {"margin": -5}}'):
        r = a.post_mode(FakeRequest(body))
        assert r.status == 400 and "error" in r.json, body
    assert a.get_mode(FakeRequest()).json["params"] == {"margin": 0.1, "confirmations": 2}   # unchanged


def test_post_metrics_and_events_over_the_api(ryu):
    module, app = make_app(ryu)
    a = api(ryu, app)
    snap = json.dumps(dev_snapshot("normal", TOPO)).encode()
    assert a.post_metrics(FakeRequest(snap)).json == {"ok": True, "route_changes": 0}
    for _ in range(3):
        a.post_metrics(FakeRequest(json.dumps(dev_snapshot("congest", TOPO)).encode()))
    assert a.get_metrics(FakeRequest()).json["links"][0]["link"] == "s1-s2"
    events = a.get_events(FakeRequest()).json
    assert any(e["type"] == "route_change" and e["flow"] == "F1" and e["from_path"] for e in events)
    newest = events[-1]["id"]
    assert a.get_events(FakeRequest(query={"since": str(newest)})).json == []
    assert {e["flow"] for e in a.get_events(FakeRequest(query={"flow": "F3"})).json} == {"F3"}
    assert a.get_events(FakeRequest(query={"since": "x"})).status == 400
    for bad in (b"", b"[]", b'{"links": [{"link": "s9-s99"}]}'):
        r = a.post_metrics(FakeRequest(bad))
        assert r.status == 400 and "error" in r.json


def test_no_response_ever_contains_infinity(ryu):
    module, app = make_app(ryu)
    a = api(ryu, app)
    a.post_metrics(FakeRequest(json.dumps(dev_snapshot("normal", TOPO)).encode()))
    a.post_metrics(FakeRequest(json.dumps(dev_snapshot("multi_fail", TOPO)).encode()))
    for resp in (a.get_current_route(FakeRequest()), a.get_events(FakeRequest()), a.get_metrics(FakeRequest())):
        text = resp.body.decode()
        assert "Infinity" not in text and "NaN" not in text
        json.loads(text)


def test_controller_does_not_shadow_ryu_events():
    """RyuApp uses self.events as its own queue; never reuse that name."""
    from pathlib import Path
    src = Path(__file__).resolve().parent.parent / "controller" / "adaptive_controller.py"
    assert "self.events" not in src.read_text(encoding="utf-8")
