"""Tests for the REST API response builders (contract v2, no Ryu needed)."""
import json
import os

import pytest

from controller.api_payloads import (clean, events_payload, metrics_payload, mode_payload,
                                     parse_int, parse_mode_body, route_payload, to_json,
                                     topology_payload)
from controller.core import ControllerCore
from topology.loader import load_topology

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


@pytest.fixture(scope="module")
def isp():
    return load_topology("isp11")


def state_of(topo):
    return ControllerCore(topo).get_state()


# ------------------------------------------------------------------ /topology
def test_topology_of_isp11(isp):
    t = topology_payload(isp)
    assert t["name"] == "isp11"
    switches = [n for n in t["nodes"] if n["type"] == "switch"]
    hosts = [n for n in t["nodes"] if n["type"] == "host"]
    assert len(switches) == 11 and len(hosts) == 11
    assert switches[0] == {"id": "s1", "type": "switch", "name": "Seattle", "pos": switches[0]["pos"]}
    assert hosts[0] == {"id": "h1", "type": "host", "switch": "s1", "ip": "10.0.0.1"}
    routed = [l for l in t["links"] if l["routed"]]
    other = [l for l in t["links"] if not l["routed"]]
    assert [l["id"] for l in routed] == isp.link_ids and len(other) == 11
    assert routed[0] == {"id": "s1-s2", "a": "s1", "b": "s2", "bw_mbps": 20, "delay_ms": 11,
                         "capacity_mbps": 20, "routed": True}
    assert other[0] == {"id": "h1-s1", "a": "h1", "b": "s1", "routed": False}
    json.loads(to_json(t))


def test_topology_works_for_any_topology_and_keeps_the_week1_fields():
    d = load_topology("isp11")
    t = topology_payload(d)
    mock = json.load(open(os.path.join(ROOT, "data", "mock_metrics.json"), encoding="utf-8"))["topology"]
    # the dashboard's mock (isp11, made by dashboard/make_mock.py) lists the same nodes and the same routed links
    assert {(n["id"], n["type"]) for n in t["nodes"]} == {(n["id"], n["type"]) for n in mock["nodes"]}
    assert {l["id"] for l in t["links"] if l["routed"]} == {l["id"] for l in mock["links"] if l["routed"]}
    assert all({"id", "routed"} <= set(l) for l in t["links"])


# ------------------------------------------------------- /metrics, /current_route
def test_empty_state_gives_safe_defaults(isp):
    state = state_of(isp)
    assert metrics_payload(state) == {"timestamp": None, "links": []}
    routes = route_payload(state)
    assert [r["flow"] for r in routes] == ["F1", "F2", "F3"]
    assert routes[0]["path"] == ["h1", "s1", "s4", "s5", "s7", "s8", "s11", "h11"]
    assert routes[0]["cost"] is None
    assert events_payload(state) == []


def test_route_payload_for_one_flow_is_a_single_object(isp):
    state = state_of(isp)
    one = route_payload(state, "F3")
    assert isinstance(one, dict) and one["flow"] == "F3" and one["dst"] == "h8"
    with pytest.raises(KeyError):
        route_payload(state, "F9")


def test_metrics_and_routes_are_passed_through(isp):
    state = {"metrics": {"timestamp": "t", "links": [{"link": "s1-s2"}]}, "routes": [{"flow": "F1"}],
             "events": [{"id": 1}], "mode": "adaptive", "modes": [], "params": {}, "route_changes": 0}
    assert metrics_payload(state) is state["metrics"]
    assert route_payload(state) is state["routes"]
    assert events_payload(state) == [{"id": 1}]


# ---------------------------------------------------------------------- /events
def test_events_filters():
    events = [{"id": 1, "flow": "F1"}, {"id": 2, "flow": "F3"}, {"id": 3, "flow": "F1"}]
    state = {"events": events}
    assert events_payload(state) == events
    assert events_payload(state, since=1) == events[1:]
    assert events_payload(state, since=3) == []
    assert events_payload(state, flow="F1") == [events[0], events[2]]
    assert events_payload(state, since=1, flow="F1") == [events[2]]
    assert parse_int("7", "since") == 7
    for bad in ("x", "", None, "1.5"):
        with pytest.raises(ValueError, match="since"):
            parse_int(bad, "since")


# ------------------------------------------------------------------------ /mode
def test_mode_payload(isp):
    p = mode_payload(state_of(isp))
    assert p["mode"] == "adaptive" and p["params"] == {} and p["route_changes"] == 0
    assert p["modes"] == ["hopcount", "ospf_static", "latency_only", "adaptive", "baseline"]


def test_parse_mode_body():
    assert parse_mode_body(b'{"mode": "ospf_static"}') == ("ospf_static", {})
    assert parse_mode_body('{"mode": "baseline"}') == ("baseline", {})
    assert parse_mode_body(b'{"mode": "adaptive", "params": {"margin": 0.1}}') == (
        "adaptive", {"margin": 0.1})
    for bad in (b"", b"not json", b'{"mode": "fast"}', b'{"x": 1}', b"[1]",
                b'{"mode": "adaptive", "params": 3}', b'\xff\xfe'):
        with pytest.raises(ValueError):
            parse_mode_body(bad)


# ------------------------------------------------------------------------- JSON
def test_infinity_never_reaches_json():
    text = to_json({"cost": float("inf"), "x": [float("nan"), 1.5], "t": (1, float("-inf"))})
    assert json.loads(text) == {"cost": None, "x": [None, 1.5], "t": [1, None]}
    assert clean(3) == 3
