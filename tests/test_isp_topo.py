"""Tests for topology/isp_topo.py: the plan the Mininet builder follows (no Mininet needed).

The ports in the plan must be the ports the loader, controller and monitoring use, because
the controller's rules name ports and the scenario scripts name interfaces."""
import pytest

from topology.isp_topo import HOST_LINK_BW_MBPS, plan_links
from topology.loader import load_topology


@pytest.fixture(scope="module")
def isp():
    return load_topology("isp11")


def test_plan_has_every_host_link_then_every_core_link_in_file_order(isp):
    plan = plan_links(isp)
    assert len(plan) == 11 + 14
    assert [p["a"] for p in plan[:11]] == isp.host_ids and not any(p["core"] for p in plan[:11])
    assert [(p["a"], p["b"]) for p in plan[11:]] == [(l.a, l.b) for l in isp.links]


def test_host_links_use_port_1_and_core_links_use_the_loaders_ports(isp):
    for p in plan_links(isp):
        if p["core"]:
            assert p["port_a"] == isp.port(p["a"], p["b"]) and p["port_b"] == isp.port(p["b"], p["a"])
            assert p["port_a"] >= 2 and p["port_b"] >= 2
        else:
            assert p["port_b"] == 1 and p["port_a"] is None and p["delay"] is None
            assert p["bw"] == HOST_LINK_BW_MBPS and isp.host_switch(p["a"]) == p["b"]


def test_every_switch_port_is_used_once(isp):
    used = {}
    for p in plan_links(isp):
        for sw, port in ((p["b"], p["port_b"]),) + (((p["a"], p["port_a"]),) if p["core"] else ()):
            assert (sw, port) not in used
            used[(sw, port)] = True
    # port numbering is gap-free: 1 (host), then 2..n core
    for sw in isp.switch_ids:
        ports = sorted(port for (s, port) in used if s == sw)
        assert ports == list(range(1, len(ports) + 1))


def test_bandwidth_and_delay_come_from_the_file(isp):
    for p in plan_links(isp)[11:]:
        link = isp.link(p["a"], p["b"])
        assert p["bw"] == link.bw_mbps and p["delay"] == "%gms" % link.delay_ms
    assert plan_links(isp)[11]["delay"] == "11ms"          # s1-s2 Seattle-Sunnyvale


def test_interface_names_match_the_scenario_scripts(isp):
    """The scenario scripts compute eth names from the same file: s4-s5 -> s4-eth4 / s5-eth2."""
    by = {(p["a"], p["b"]): p for p in plan_links(isp) if p["core"]}
    p = by[("s4", "s5")]
    assert "s4-eth%d" % p["port_a"] == "s4-eth4" and "s5-eth%d" % p["port_b"] == "s5-eth2"


def test_the_diamond_plan_works_too():
    d = load_topology("diamond")
    plan = plan_links(d)
    assert len(plan) == 2 + 4 and plan[2]["port_a"] == 2 and plan[3]["port_a"] == 3
