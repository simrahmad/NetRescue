"""Tests for controller/core.py: the whole decision chain of the controller without Ryu.

snapshot -> router.decide() for every flow -> rule changes. These are the tests behind the
brief's acceptance criterion "a route change for one flow does not interrupt the other flows".
"""
import random

import pytest

from controller import flow_install as fi
from controller.core import ControllerCore, canonical_mode, mode_names, validate_snapshot
from controller.dev_feed import snapshot as dev_snapshot
from controller.flow_install import Flow
from controller.api_payloads import to_json
from topology.loader import load_topology

F1_DEFAULT = ["s1", "s4", "s5", "s7", "s8", "s11"]
F2_DEFAULT = ["s3", "s6", "s9", "s10"]
F3_DEFAULT = ["s2", "s4", "s5", "s7", "s8"]
F1_IPS, F2_IPS, F3_IPS = {"10.0.0.11", "10.0.0.1"}, {"10.0.0.10", "10.0.0.3"}, {"10.0.0.8", "10.0.0.2"}


@pytest.fixture
def topo():
    return load_topology("isp11")


@pytest.fixture
def core(topo):
    return ControllerCore(topo)


def snap(topo, scenario="normal", **link_overrides):
    """Dev-feed snapshot with some links replaced: snap(topo, **{"s2-s4": {...}})."""
    s = dev_snapshot(scenario, topo)
    for link in s["links"]:
        key = link["link"].replace("-", "_")
        if key in link_overrides:
            link.update(link_overrides[key])
    return s


CONGESTED = {"latency_ms": 145.0, "loss_pct": 4.2, "util": 0.92, "status": "congested"}
DOWN = {"latency_ms": None, "loss_pct": 100.0, "util": 0.0, "status": "down"}


def feed(core, snapshot, times=1):
    result = None
    for _ in range(times):
        result = core.handle_snapshot(snapshot)
    return result


def paths(core):
    return {r["flow"]: r["switches"] for r in core.get_state()["routes"]}


class Switches:
    """What the switches hold: starts from the controller's table, then applies the changes."""

    def __init__(self, core):
        self.table = dict(core.rules)

    def apply(self, changes):
        for sw, ip, port in changes:
            self.table[(sw, ip)] = port

    def assert_all_flows_deliver(self, core):
        topo = core.topo
        for f in core.flows:
            src, dst = fi.flow_switches(topo, f)
            for start, ip in ((src, topo.host_ip(f.dst)), (dst, topo.host_ip(f.src))):
                visited, ok = fi.follow_rules(topo, self.table, start, ip)
                assert ok, (f.id, start, ip, visited)


# ------------------------------------------------------------------ start-up
def test_startup_state(core):
    state = core.get_state()
    assert state["mode"] == "adaptive" and state["route_changes"] == 0 and state["events"] == []
    assert [f["id"] for f in state["flows"]] == ["F1", "F2", "F3"]
    assert paths(core) == {"F1": F1_DEFAULT, "F2": F2_DEFAULT, "F3": F3_DEFAULT}
    assert len(core.rules) == 30                         # 12 + 8 + 10 route rules
    route = state["routes"][0]
    assert route["path"] == ["h1"] + F1_DEFAULT + ["h11"] and route["path_name"] == "s1-s4-s5-s7-s8-s11"
    assert route["cost"] is None and route["timestamp"] is None and route["no_route"] is False


def test_rules_for_a_connecting_switch(core):
    r = core.rules_for_switch("s4")
    assert len(r["defaults"]) == 11                      # a hop-count route to every host
    assert sorted(ip for ip, _ in r["routes"]) == ["10.0.0.1", "10.0.0.11", "10.0.0.2", "10.0.0.8"]
    assert dict(r["routes"])["10.0.0.11"] == core.topo.port("s4", "s5")
    assert r["probes"] == []
    assert core.rules_for_switch("s11")["routes"] == [("10.0.0.1", core.topo.port("s11", "s8")),
                                                      ("10.0.0.11", 1)]
    probe = ("s4", "10.0.0.11", 8, 4)
    c2 = ControllerCore(core.topo, probe_rules=[probe])
    assert c2.rules_for_switch("s4")["probes"] == [("10.0.0.11", 8, 4)]
    assert c2.rules_for_switch("s5")["probes"] == []


def test_first_adaptive_decision_matches_the_brief_and_is_not_a_route_change(topo, core):
    result = feed(core, snap(topo))
    assert {k: d["path"] for k, d in result.decisions.items()} == {
        "F1": F1_DEFAULT, "F2": F2_DEFAULT, "F3": F3_DEFAULT}
    assert all(d["initial"] for d in result.decisions.values())
    assert result.changes == [] and core.get_state()["route_changes"] == 0
    assert all(r["cost"] > 0 and r["timestamp"] for r in core.get_state()["routes"])
    assert [e["type"] for e in core.event_log] == ["route_change"] * 3          # one initial event per flow


# ------------------------------------------------------- hysteresis and reroute
def test_congestion_reroutes_after_three_readings_and_f2_is_untouched(topo, core):
    hw = Switches(core)
    bad = snap(topo, "normal", s4_s5=CONGESTED)
    feed(core, snap(topo), 2)
    for _ in range(2):
        r = core.handle_snapshot(bad)
        assert r.changes == [] and paths(core)["F1"] == F1_DEFAULT          # hysteresis: not yet
    r = core.handle_snapshot(bad)                                           # third reading
    hw.apply(r.changes)
    now = paths(core)
    assert "s4-s5" not in "-".join(now["F1"]) and now["F1"] != F1_DEFAULT
    assert now["F3"] != F3_DEFAULT and now["F2"] == F2_DEFAULT
    assert {ip for sw, ip, _ in r.changes} <= F1_IPS | F3_IPS               # F2's rules never re-sent
    hw.assert_all_flows_deliver(core)
    assert core.get_state()["route_changes"] == 2


def test_a_reroute_of_one_flow_does_not_touch_the_others(topo, core):
    """s2-s4 is used by F3 only. Congesting it moves F3; F1 and F2 keep their paths AND
    none of their rules is sent again."""
    hw = Switches(core)
    feed(core, snap(topo), 1)
    r = feed(core, snap(topo, "normal", s2_s4=CONGESTED), 3)
    hw.apply(r.changes)
    now = paths(core)
    assert now["F3"] != F3_DEFAULT and now["F1"] == F1_DEFAULT and now["F2"] == F2_DEFAULT
    assert r.changes and {ip for sw, ip, _ in r.changes} <= F3_IPS
    assert core.router.route_changes_for("F3") == 1
    assert core.router.route_changes_for("F1") == core.router.route_changes_for("F2") == 0
    hw.assert_all_flows_deliver(core)


def test_flow_returns_to_its_default_path_after_recovery(topo, core):
    feed(core, snap(topo), 1)
    feed(core, snap(topo, "normal", s4_s5=CONGESTED), 3)
    feed(core, snap(topo), 2)
    assert paths(core)["F1"] != F1_DEFAULT                                  # still confirming
    feed(core, snap(topo), 1)
    assert paths(core) == {"F1": F1_DEFAULT, "F2": F2_DEFAULT, "F3": F3_DEFAULT}
    assert core.get_state()["route_changes"] == 4


def test_link_failure_reroutes_at_once(topo, core):
    hw = Switches(core)
    feed(core, snap(topo), 1)
    r = core.handle_snapshot(snap(topo, "normal", s4_s5=DOWN))
    hw.apply(r.changes)
    assert paths(core)["F1"] != F1_DEFAULT and paths(core)["F3"] != F3_DEFAULT
    assert {"link_down", "route_change"} <= {e["type"] for e in core.event_log}
    assert all("flow" in e and "id" in e for e in core.event_log)
    hw.assert_all_flows_deliver(core)


def test_multi_failure_still_finds_a_route_for_every_flow(topo, core):
    hw = Switches(core)
    feed(core, snap(topo), 1)
    r = core.handle_snapshot(dev_snapshot("multi_fail", topo))
    hw.apply(r.changes)
    for flow_id, path in paths(core).items():
        assert not {"s4-s5", "s5-s7"} & {"-".join(sorted(p, key=lambda s: int(s[1:])))
                                         for p in zip(path, path[1:])}
    assert core.get_state()["routes"][0]["no_route"] is False
    hw.assert_all_flows_deliver(core)


def test_no_route_keeps_old_rules_reports_once_and_recovers(topo, core):
    """Both links of s11 down: F1 (to h11) has no path. Its rules stay, one no_route event is
    logged, the other flows are unaffected, and F1 routes again when a link returns."""
    feed(core, snap(topo), 1)
    before = dict(core.rules)
    cut = snap(topo, "normal", s8_s11=DOWN, s10_s11=DOWN)
    r = feed(core, cut, 3)
    d = r.decisions["F1"]
    assert d["cost"] is None and "no usable path" in d["reason"] and r.changes == []
    assert dict(core.rules) == before
    assert paths(core)["F2"] == F2_DEFAULT
    assert [e["type"] for e in core.event_log if e["type"] == "no_route"] == ["no_route"]   # once, not 3x
    route = core.get_state()["routes"][0]
    assert route["no_route"] is True and route["cost"] is None and route["switches"] == F1_DEFAULT
    feed(core, snap(topo), 1)
    assert core.get_state()["routes"][0]["no_route"] is False and core.get_state()["routes"][0]["cost"]


def test_rules_stay_consistent_through_random_fault_sequences(topo):
    """After every reading of a random mix of normal/congest/fail/multi_fail/recover, the
    switches' physical rule tables deliver every flow both ways (loop-free, ends at host)."""
    rng = random.Random(11)
    for _ in range(12):
        core = ControllerCore(topo, router=rng.choice(["adaptive", "latency_only", "ospf_static"]))
        hw = Switches(core)
        for _ in range(25):
            scenario = rng.choice(["normal", "normal", "congest", "fail", "multi_fail", "recover"])
            r = core.handle_snapshot(dev_snapshot(scenario, topo))
            hw.apply(r.changes)
            hw.assert_all_flows_deliver(core)
            assert all(hw.table[k] == v for k, v in core.rules.items())      # switches hold what flows need


def test_every_change_is_a_real_change(topo, core):
    """A rule is only sent when it differs from what the switch holds."""
    hw = Switches(core)
    feed(core, snap(topo), 1)
    for scenario in ("congest",) * 3 + ("normal",) * 3 + ("fail",) + ("normal",) * 3:
        r = core.handle_snapshot(dev_snapshot(scenario, topo))
        for sw, ip, port in r.changes:
            assert hw.table.get((sw, ip)) != port
        hw.apply(r.changes)


# --------------------------------------------------------------------- modes
def test_mode_names_and_aliases():
    assert mode_names() == ["hopcount", "ospf_static", "latency_only", "adaptive", "baseline"]
    assert canonical_mode("baseline") == "hopcount" and canonical_mode("adaptive") == "adaptive"
    with pytest.raises(ValueError, match="mode must be one of"):
        canonical_mode("fast")


@pytest.mark.parametrize("name", ["hopcount", "ospf_static", "latency_only", "adaptive", "baseline"])
def test_every_mode_can_be_selected_and_routes_all_flows(topo, name):
    core = ControllerCore(topo, router="adaptive")
    hw = Switches(core)
    hw.apply(core.set_mode(name))
    assert core.get_state()["mode"] == canonical_mode(name)
    feed(core, snap(topo), 2)
    hw.assert_all_flows_deliver(core)
    assert all(r["mode"] == canonical_mode(name) for r in core.get_state()["routes"])


def test_invalid_mode_changes_nothing(topo, core):
    feed(core, snap(topo, "normal", s4_s5=CONGESTED), 4)
    before = (core.get_state()["mode"], dict(core.rules), list(core.event_log), paths(core))
    for bad in ("fast", "", None):
        with pytest.raises(ValueError):
            core.set_mode(bad)
    with pytest.raises(TypeError):
        core.set_mode("adaptive", no_such_option=1)
    assert (core.get_state()["mode"], dict(core.rules), list(core.event_log), paths(core)) == before


def test_set_mode_resets_state_and_restores_start_paths(topo, core):
    hw = Switches(core)
    feed(core, snap(topo), 1)
    hw.apply(feed(core, snap(topo, "normal", s4_s5=CONGESTED), 3).changes)
    assert core.get_state()["route_changes"] == 2 and core.event_log
    last_id = core.event_log[-1]["id"]
    changes = core.set_mode("hopcount")
    hw.apply(changes)
    state = core.get_state()
    assert changes and paths(core) == {"F1": F1_DEFAULT, "F2": F2_DEFAULT, "F3": F3_DEFAULT}
    assert state["route_changes"] == 0 and state["events"] == [] and state["metrics"] is None
    hw.assert_all_flows_deliver(core)
    feed(core, snap(topo), 1)
    assert core.event_log == []                                              # static router: no initial events
    feed(core, snap(topo, "normal", s4_s5=DOWN), 1)                          # hopcount ignores it, but it is logged
    assert core.event_log and core.event_log[0]["id"] > last_id              # ids never restart


def test_set_same_mode_starts_a_fresh_run(topo, core):
    feed(core, snap(topo), 1)
    feed(core, snap(topo, "normal", s4_s5=DOWN), 1)
    assert core.get_state()["route_changes"] >= 1
    core.set_mode("adaptive")
    assert core.get_state()["route_changes"] == 0 and paths(core)["F1"] == F1_DEFAULT


def test_hopcount_ignores_congestion_and_failures(topo):
    core = ControllerCore(topo, router="hopcount")
    feed(core, snap(topo, "normal", s4_s5=CONGESTED), 6)
    assert paths(core)["F1"] == F1_DEFAULT
    feed(core, snap(topo, "normal", s4_s5=DOWN), 3)
    assert paths(core)["F1"] == F1_DEFAULT and core.get_state()["route_changes"] == 0


def test_ospf_static_ignores_congestion_but_reroutes_on_failure(topo):
    core = ControllerCore(topo, router="ospf_static")
    start = paths(core)
    feed(core, snap(topo, "normal", s4_s5=CONGESTED), 6)
    assert paths(core) == start and core.get_state()["route_changes"] == 0
    feed(core, snap(topo, "normal", s4_s5=DOWN), 1)
    assert paths(core)["F1"] != start["F1"] and core.get_state()["route_changes"] >= 1


def test_ospf_static_starts_on_its_own_static_path_and_hopcount_on_fewest_hops(topo):
    ospf = ControllerCore(topo, router="ospf_static")
    hop = ControllerCore(topo, router="hopcount")
    for core in (ospf, hop):
        for f in core.flows:
            path = paths(core)[f.id]
            assert path[0] == topo.host_switch(f.src) and path[-1] == topo.host_switch(f.dst)
    assert len(paths(hop)["F1"]) <= len(paths(ospf)["F1"])                  # BFS minimises hops


def test_latency_only_reacts_to_delay_but_not_to_loss(topo):
    slow = {"latency_ms": 245.0}                       # +200 ms RTT, nothing else wrong
    lossy = {"loss_pct": 8.0}
    core = ControllerCore(topo, router="latency_only")
    feed(core, snap(topo), 1)
    feed(core, snap(topo, "normal", s4_s5=lossy), 5)
    assert paths(core)["F1"] == F1_DEFAULT
    feed(core, snap(topo, "normal", s4_s5=slow), 3)
    assert paths(core)["F1"] != F1_DEFAULT


def test_router_params_are_passed_through(topo):
    core = ControllerCore(topo, router="adaptive", router_params={"confirmations": 1, "margin": 0.0})
    feed(core, snap(topo), 1)
    feed(core, snap(topo, "normal", s4_s5=CONGESTED), 1)
    assert paths(core)["F1"] != F1_DEFAULT                                  # one reading is enough now
    assert core.get_state()["params"] == {"confirmations": 1, "margin": 0.0}
    core.set_mode("adaptive")
    assert core.get_state()["params"] == {}


# ------------------------------------------------------ input validation, state
def test_bad_snapshots_are_rejected_without_side_effects(topo, core):
    good = snap(topo)
    feed(core, good, 1)
    state_before = (dict(core.rules), len(core.event_log), core.get_state()["metrics"])
    other_topology = dev_snapshot("normal", load_topology("diamond"))
    for bad in (None, [], {}, {"links": "x"}, {"links": [1]}, {"links": [{"latency_ms": 1}]},
                {"links": [{"link": 5}]}, other_topology):
        with pytest.raises(ValueError):
            core.handle_snapshot(bad)
    assert (dict(core.rules), len(core.event_log), core.get_state()["metrics"]) == state_before
    validate_snapshot(topo, {"timestamp": "t", "links": []})               # warming up: allowed


def test_state_is_strict_json_and_routes_carry_the_documented_fields(topo, core):
    import json
    feed(core, snap(topo, "normal", s4_s5=DOWN), 1)
    state = core.get_state()
    text = to_json({k: v for k, v in state.items() if k != "topology"})
    assert "Infinity" not in text and "NaN" not in text
    route = json.loads(text)["routes"][0]
    assert set(route) == {"flow", "src", "dst", "timestamp", "mode", "path", "switches", "path_name",
                          "cost", "route_changes", "no_route", "links"}
    assert route["path"][0] == "h1" and route["path"][-1] == "h11"


def test_event_ids_are_unique_and_increasing_and_the_log_is_capped(topo, core):
    for i in range(120):
        feed(core, snap(topo, "normal", s4_s5=DOWN if i % 2 else {}), 1)
    ids = [e["id"] for e in core.event_log]
    assert ids == sorted(set(ids)) and len(ids) <= 200
    assert all("flow" in e for e in core.event_log)


def test_flow_conflicts_and_unknown_hosts_are_rejected_at_start(topo):
    with pytest.raises(ValueError, match="10.0.0.11"):
        ControllerCore(topo, flows=[Flow("A", "h1", "h11"), Flow("B", "h2", "h11")])
    with pytest.raises(ValueError, match="unknown host"):
        ControllerCore(topo, flows=[Flow("A", "h1", "h99")])


def test_custom_flows_and_the_diamond():
    d = load_topology("diamond")
    core = ControllerCore(d)
    hw = Switches(core)
    assert paths(core) == {"F1": ["s1", "s2", "s4"]}
    feed(core, dev_snapshot("normal", d), 2)
    r = feed(core, dev_snapshot("congest", d), 3)
    hw.apply(r.changes)
    assert paths(core)["F1"] == ["s1", "s3", "s4"]                           # week-1 behaviour: A -> B
    assert sorted(r.changes) == sorted([("s1", "10.0.0.2", d.port("s1", "s3")),
                                        ("s3", "10.0.0.2", d.port("s3", "s4")),
                                        ("s3", "10.0.0.1", d.port("s3", "s1")),
                                        ("s4", "10.0.0.1", d.port("s4", "s3"))])
    hw.assert_all_flows_deliver(core)


def test_decisions_are_deterministic(topo):
    seq = ["normal", "normal", "congest", "congest", "congest", "fail", "recover", "recover", "recover"]
    runs = []
    for _ in range(2):
        core = ControllerCore(topo)
        out = []
        for s in seq:
            r = core.handle_snapshot(dev_snapshot(s, topo, now="2026-12-07T10:00:00Z"))
            out.append((sorted(r.changes), {k: d["path"] for k, d in r.decisions.items()}))
        runs.append(out)
    assert runs[0] == runs[1]


def test_a_reconnected_switch_gets_its_leftover_rules_again_when_a_flow_returns(topo, core):
    """s4 holds leftover rules after F1/F3 leave it. If s4 reconnects it is wiped; when the
    flows come back through s4 its rules must be sent again (else: black hole)."""
    hw = Switches(core)
    feed(core, snap(topo), 1)
    hw.apply(feed(core, snap(topo, "normal", s4_s5=CONGESTED), 3).changes)
    assert not any(sw == "s4" for sw, _ in core.rules)                       # flows avoid s4 now
    core.rules_for_switch("s4")                                              # s4 reconnects: wiped
    hw.table = {k: v for k, v in hw.table.items() if k[0] != "s4"}           # the real switch lost them
    hw.apply(feed(core, snap(topo), 3).changes)                              # recovery: back via s4
    assert paths(core)["F1"] == F1_DEFAULT
    assert any(sw == "s4" for sw, _ in core.rules)
    hw.assert_all_flows_deliver(core)


# ---- cost explanation for the dashboard (route["links"])
def test_route_links_empty_before_the_first_snapshot(core):
    assert core.route_object(core.flows[0])["links"] == []


def test_route_links_follow_the_path_with_weighted_terms(topo, core):
    feed(core, snap(topo, "normal"), 1)
    r = core.route_object(core.flows[0])
    assert [l["link"] for l in r["links"]] == [topo.link(a, b).id for a, b in zip(r["switches"], r["switches"][1:])]
    for l in r["links"]:
        assert l["status"] == "up" and l["cost"] == pytest.approx(l["latency_term"] + l["loss_term"] + l["util_term"], abs=1e-3)
        assert l["router_cost"] == pytest.approx(l["cost"], abs=1e-3)       # adaptive uses this very model


def test_route_links_show_a_degraded_link_and_a_down_link(topo, core):
    feed(core, snap(topo, "normal", s4_s5=DOWN), 1)
    ids = {l["link"] for r in core.get_state()["routes"] for l in r["links"]}
    assert "s4-s5" not in ids                                              # the flows left the dead link
    core2 = ControllerCore(topo, router="hopcount")                        # static: stays on the dead link
    feed(core2, snap(topo, "normal", s4_s5=DOWN), 1)
    link = next(l for r in core2.get_state()["routes"] for l in r["links"] if l["link"] == "s4-s5")
    assert link["status"] == "down" and link["cost"] is None and link["router_cost"] is not None


def test_route_links_mark_unmeasured_links(topo, core):
    s = snap(topo, "normal")
    s["links"] = [l for l in s["links"] if l["link"] != "s4-s5"]
    feed(core, s, 1)
    for r in core.get_state()["routes"]:
        for l in r["links"]:
            if l["link"] == "s4-s5":
                assert l["status"] == "unmeasured" and l["latency_term"] is None
