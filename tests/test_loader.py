"""Tests for topology/loader.py (gate H2). Pure Python: no Mininet, no Ryu."""
import json
import os

import pytest

from topology.loader import Topology, link_id, load_topology, node_number

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def tiny():
    """A 3-switch line s1 - s2 - s3 with hosts on s1 and s3 (s2 has no host)."""
    return {
        "name": "tiny",
        "switches": [{"id": "s1"}, {"id": "s2"}, {"id": "s3"}],
        "hosts": [{"id": "h1", "switch": "s1", "ip": "10.0.0.1"},
                  {"id": "h3", "switch": "s3", "ip": "10.0.0.3"}],
        "links": [{"id": "s1-s2", "a": "s1", "b": "s2", "bw_mbps": 10, "delay_ms": 5},
                  {"id": "s2-s3", "a": "s2", "b": "s3", "bw_mbps": 20, "delay_ms": 7}],
    }


# ------------------------------------------------------------ tiny 3-switch file
def test_tiny_ports_follow_the_numbering_rule():
    t = Topology(tiny())
    assert t.host_port("s1") == t.host_port("s2") == t.host_port("s3") == 1   # even host-less s2
    assert (t.port("s1", "s2"), t.port("s2", "s1")) == (2, 2)
    assert (t.port("s2", "s3"), t.port("s3", "s2")) == (3, 2)   # s2's second link -> port 3
    assert t.iface("s2", "s3") == "s2-eth3" and t.iface("s3", "s2") == "s3-eth2"


def test_tiny_collections_and_attribute_access():
    t = Topology(tiny())
    assert t.switch_ids == ["s1", "s2", "s3"] and t.host_ids == ["h1", "h3"]
    assert t.link_ids == ["s1-s2", "s2-s3"]
    link = t.links[1]
    assert link.id == link["id"] == "s2-s3" and link.bw_mbps == 20 and link.delay_ms == 7
    assert t.link("s2-s3") is link and t.link("s3", "s2") is link
    assert t.neighbours("s2") == ["s1", "s3"]
    assert t.host_switch("h3") == "s3" and t.host_ip("h3") == "10.0.0.3"
    assert t.host_at("s2") is None and t.host_at("s1").id == "h1"
    assert t.host_by_ip("10.0.0.3").id == "h3"
    assert json.loads(json.dumps(t.links[0]))["bw_mbps"] == 10           # still a plain dict


def test_link_order_in_the_file_decides_ports():
    data = tiny()
    data["links"].reverse()
    t = Topology(data)
    assert t.port("s2", "s3") == 2 and t.port("s2", "s1") == 3            # swapped


def test_unconnected_or_unknown_nodes_are_rejected():
    t = Topology(tiny())
    for call in (lambda: t.port("s1", "s3"), lambda: t.host_port("s9"), lambda: t.link("s1-s3"),
                 lambda: t.host("h9"), lambda: t.neighbours("s9"), lambda: t.host_by_ip("1.2.3.4")):
        with pytest.raises(ValueError):
            call()


@pytest.mark.parametrize("edit, message", [
    (lambda d: d["switches"].append({"id": "s1"}), "duplicate switch"),
    (lambda d: d["switches"].append({"id": "router"}), "bad node name"),
    (lambda d: d["hosts"].append({"id": "h1", "switch": "s2", "ip": "10.0.0.9"}), "duplicate host id"),
    (lambda d: d["hosts"].append({"id": "h9", "switch": "s2", "ip": "10.0.0.1"}), "duplicate host ip"),
    (lambda d: d["hosts"].append({"id": "h9", "switch": "s1", "ip": "10.0.0.9"}), "one host per switch"),
    (lambda d: d["hosts"].append({"id": "h9", "switch": "s7", "ip": "10.0.0.9"}), "unknown switch"),
    (lambda d: d["links"][0].update(id="s2-s1"), "lower-numbered"),
    (lambda d: d["links"][0].update(b="s9"), "bad endpoints"),
    (lambda d: d["links"].append(dict(d["links"][0])), "duplicate link"),
    (lambda d: d["links"][0].update(bw_mbps=0), "bw_mbps"),
    (lambda d: d["links"][0].update(delay_ms=-1), "delay_ms"),
    (lambda d: d["links"][0].pop("delay_ms"), "missing"),
    (lambda d: d.pop("links"), "list 'links'"),
])
def test_invalid_files_are_rejected(edit, message):
    data = tiny()
    edit(data)
    with pytest.raises(ValueError, match=message):
        Topology(data)


def test_helpers():
    assert node_number("s11") == 11 and link_id("s5", "s4") == "s4-s5" and link_id("s9", "s10") == "s9-s10"
    with pytest.raises(ValueError):
        node_number("switch")
    t = Topology(tiny())
    assert t.dpid("s11") == 11 and t.switch_for_dpid(3) == "s3" and t.switch_for_dpid(9) is None


# -------------------------------------------------------------------- isp11
@pytest.fixture(scope="module")
def isp():
    return load_topology(os.path.join(ROOT, "data", "topologies", "isp11.json"))


def test_isp11_shape(isp):
    assert (isp.name, len(isp.switches), len(isp.hosts), len(isp.links)) == ("isp11", 11, 11, 14)
    assert [h.ip for h in isp.hosts] == ["10.0.0.%d" % k for k in range(1, 12)]
    assert {l.bw_mbps for l in isp.links} == {10, 20}


def test_isp11_known_ports_and_interfaces(isp):
    assert isp.iface("s4", "s5") == "s4-eth4" and isp.iface("s5", "s4") == "s5-eth2"   # brief example
    for sw in isp.switch_ids:
        assert isp.host_port(sw) == 1
        core = sorted(isp.port(sw, n) for n in isp.neighbours(sw))
        assert core == list(range(2, 2 + len(core)))                     # 2, 3, 4... no gaps
    # every link is seen from both ends with the port the other end's numbering gives
    for l in isp.links:
        assert isp.iface(l.a, l.b).startswith(l.a + "-eth")
        assert isp.link(l.b, l.a) is l


def test_isp11_agrees_with_zainabs_routing_topology(isp):
    """Two independent implementations of the port rule must agree (the skipped test in
    test_routing_topology.py does this too once the file exists)."""
    from routing.topo import load_topology as routing_topo
    other = routing_topo("isp11")
    assert isp.link_ids == other.link_ids and isp.switch_ids == other.switch_ids
    for l in isp.links:
        for a, b in ((l.a, l.b), (l.b, l.a)):
            assert isp.port(a, b) == other.port(a, b) and isp.iface(a, b) == other.iface(a, b)


def test_diamond_loads_and_routers_accept_it():
    from routing import make_router
    d = load_topology("diamond")
    assert d.link_ids == ["s1-s2", "s1-s3", "s2-s4", "s3-s4"]
    assert d.host_switch("h2") == "s4"
    path = make_router("hopcount", d).decide("F1", "s1", "s4", {"links": []})["path"]
    assert path == ["s1", "s2", "s4"]


def test_default_name_and_environment(monkeypatch):
    monkeypatch.delenv("NETRESCUE_TOPO", raising=False)
    assert load_topology().name == "isp11"
    monkeypatch.setenv("NETRESCUE_TOPO", "diamond")
    assert load_topology().name == "diamond"
    assert load_topology("isp11").name == "isp11"                         # argument beats environment
    assert load_topology("data/topologies/isp11.json").name == "isp11"    # relative to the repo root
    with pytest.raises(FileNotFoundError):
        load_topology("no_such_topology")


def test_routers_work_with_the_loader_topology(isp):
    """The routers accept this loader's objects directly (shared interface, brief 4.2)."""
    from routing import make_router
    for name in ("hopcount", "ospf_static", "latency_only", "adaptive"):
        d = make_router(name, isp).decide("F1", "s1", "s11", {"links": []})
        assert d["path"][0] == "s1" and d["path"][-1] == "s11"
