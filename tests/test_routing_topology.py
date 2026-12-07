"""Tests for data/topologies/*.json and routing/topo.py.  OWNER: Zainab

Gate H1a: the file loads with json.load and has 11 switches, 11 hosts, 14 links.
The expected table below is copied from the Week 2 brief, section 4.1.
"""
import copy
import json
import os
import re

import networkx as nx
import pytest

from routing.topo import Topology, canonical_link_id, load_topology

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TOPO_DIR = os.path.join(ROOT, "data", "topologies")

CITIES = {"s1": "Seattle", "s2": "Sunnyvale", "s3": "Los Angeles", "s4": "Denver",
          "s5": "Kansas City", "s6": "Houston", "s7": "Indianapolis", "s8": "Chicago",
          "s9": "Atlanta", "s10": "Washington", "s11": "New York"}
# link id: (Mbps, delay ms), in the order of the brief's table (this order fixes the ports)
BRIEF_LINKS = [("s1-s2", 20, 11), ("s1-s4", 20, 10), ("s2-s3", 20, 4), ("s2-s4", 20, 9),
               ("s3-s6", 10, 12), ("s4-s5", 20, 5), ("s5-s6", 10, 6), ("s5-s7", 20, 4),
               ("s6-s9", 10, 7), ("s7-s8", 20, 2), ("s7-s9", 10, 5), ("s8-s11", 20, 7),
               ("s9-s10", 10, 5), ("s10-s11", 20, 2)]


def raw(name):
    with open(os.path.join(TOPO_DIR, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


# -------------------------------------------------------------------- isp11
def test_isp11_loads_with_json_load_and_has_the_right_size():
    d = raw("isp11")
    assert d["name"] == "isp11"
    assert (len(d["switches"]), len(d["hosts"]), len(d["links"])) == (11, 11, 14)


def test_isp11_matches_the_brief_table_exactly():
    d = raw("isp11")
    assert {s["id"]: s["name"] for s in d["switches"]} == CITIES
    assert [(l["id"], l["bw_mbps"], l["delay_ms"]) for l in d["links"]] == BRIEF_LINKS
    for l in d["links"]:
        assert l["id"] == "%s-%s" % (l["a"], l["b"])


def test_isp11_hosts_one_per_switch_with_the_ip_scheme():
    for k, h in enumerate(raw("isp11")["hosts"], start=1):
        assert h == {"id": "h%d" % k, "switch": "s%d" % k, "ip": "10.0.0.%d" % k}


def test_isp11_switch_positions_are_valid_and_distinct():
    pos = [tuple(s["pos"]) for s in raw("isp11")["switches"]]
    assert len(set(pos)) == 11
    assert all(0 <= x <= 1000 and 0 <= y <= 500 for x, y in pos)


def test_isp11_is_connected_and_has_alternative_paths():
    g = nx.Graph([(l["a"], l["b"]) for l in raw("isp11")["links"]])
    assert nx.is_connected(g) and nx.node_connectivity(g) >= 2      # survives any one switch loss
    assert nx.edge_connectivity(g, "s1", "s11") >= 2                # and any one link failure
    # even after the multi_fail scenario every flow still has a route
    g.remove_edges_from([("s4", "s5"), ("s5", "s7")])
    assert nx.is_connected(g)


def test_isp11_default_paths_of_the_three_flows():
    """F1 and F3 cross s4-s5 on their default (fewest hops) path, F2 does not."""
    g = nx.Graph([(l["a"], l["b"]) for l in raw("isp11")["links"]])
    assert nx.shortest_path(g, "s1", "s11") == ["s1", "s4", "s5", "s7", "s8", "s11"]
    assert nx.shortest_path(g, "s2", "s8") == ["s2", "s4", "s5", "s7", "s8"]
    assert "s5" not in nx.shortest_path(g, "s3", "s10")


# --------------------------------------------------------- port numbering rule
def test_port_numbers_follow_the_file_order_with_host_on_port_1():
    topo = load_topology("isp11")
    for s in topo.switch_ids:
        assert topo.host_port(s) == 1
        ports = sorted(topo.port(s, n) for n in topo.neighbours(s))
        assert ports == list(range(2, 2 + len(ports)))              # 2, 3, 4 ... no gaps
    assert [topo.port("s4", n) for n in ("s1", "s2", "s5")] == [2, 3, 4]
    assert topo.iface("s4", "s5") == "s4-eth4" and topo.iface("s5", "s4") == "s5-eth2"
    assert topo.iface("s1", "s2") == "s1-eth2"


def test_every_interface_name_is_unique_on_its_switch():
    topo = load_topology("isp11")
    names = [topo.iface(l["a"], l["b"]) for l in topo.links] + \
            [topo.iface(l["b"], l["a"]) for l in topo.links]
    assert len(names) == len(set(names)) == 28


def test_port_errors():
    topo = load_topology("isp11")
    with pytest.raises(ValueError):
        topo.port("s1", "s11")                                      # not connected
    with pytest.raises(ValueError):
        topo.host_port("s99")
    with pytest.raises(ValueError):
        topo.link("s4-s2")                                          # ids are lower number first
    assert topo.link("s2-s4")["bw_mbps"] == 20 and topo.host_switch("h5") == "s5"


def test_canonical_link_id_is_numeric_not_alphabetical():
    assert canonical_link_id("s4", "s2") == "s2-s4"
    assert canonical_link_id("s10", "s9") == "s9-s10"               # "s10" < "s9" as text
    assert canonical_link_id("s11", "s1") == "s1-s11"


# ------------------------------------------------------------------ validation
@pytest.mark.parametrize("mutate", [
    lambda d: d["links"][0].update(id="s2-s1", a="s2", b="s1"),     # not lower number first
    lambda d: d["links"][0].update(id="s1-s3"),                     # id does not match a-b
    lambda d: d["links"].append(copy.deepcopy(d["links"][0])),      # duplicate link
    lambda d: d["links"][0].update(b="s99", id="s1-s99"),           # unknown switch
    lambda d: d["links"][0].update(bw_mbps=0),
    lambda d: d["links"][0].update(delay_ms=-1),
    lambda d: d["hosts"][0].update(switch="s99"),
    lambda d: d["switches"].append(copy.deepcopy(d["switches"][0])),
    lambda d: d["links"][0].pop("bw_mbps"),
])
def test_invalid_topologies_are_rejected(mutate):
    d = raw("isp11")
    mutate(d)
    with pytest.raises(ValueError):
        Topology(d)


# --------------------------------------------------------------------- diamond
def test_diamond_matches_diamond_topo_py():
    d = raw("diamond")
    assert [s["id"] for s in d["switches"]] == ["s1", "s2", "s3", "s4"]
    assert [(h["id"], h["switch"], h["ip"]) for h in d["hosts"]] == [
        ("h1", "s1", "10.0.0.1"), ("h2", "s4", "10.0.0.2")]
    src = open(os.path.join(ROOT, "topology", "diamond_topo.py"), encoding="utf-8").read()
    a = re.search(r'PATH_A\s*=\s*dict\(bw=(\d+),\s*delay="(\d+)ms"\)', src)
    b = re.search(r'PATH_B\s*=\s*dict\(bw=(\d+),\s*delay="(\d+)ms"\)', src)
    want = {"s1-s2": a.groups(), "s2-s4": a.groups(), "s1-s3": b.groups(), "s3-s4": b.groups()}
    got = {l["id"]: (str(l["bw_mbps"]), str(l["delay_ms"])) for l in d["links"]}
    assert got == want


def test_diamond_ports_for_the_first_switch_match_the_old_builder():
    topo = load_topology("diamond")
    assert (topo.port("s1", "s2"), topo.port("s1", "s3")) == (2, 3)  # as in diamond_topo.py


# ------------------------------------------- agreement with the shared loader
def test_agrees_with_the_shared_loader_when_it_exists():
    """Simrah's topology/loader.py (gate H2) must give the same ports and interfaces."""
    loader_file = os.path.join(ROOT, "topology", "loader.py")
    if not os.path.exists(loader_file):
        pytest.skip("topology/loader.py not merged yet (gate H2)")
    import sys
    sys.path.insert(0, ROOT)
    from topology.loader import load_topology as shared_load       # noqa: E402
    for name in ("isp11", "diamond"):
        mine = load_topology(name)
        theirs = shared_load(os.path.join(TOPO_DIR, name + ".json"))
        for l in mine.links:
            for a, b in ((l["a"], l["b"]), (l["b"], l["a"])):
                assert theirs.port(a, b) == mine.port(a, b)
                assert theirs.iface(a, b) == mine.iface(a, b)
        for s in mine.switch_ids:
            assert theirs.host_port(s) == 1
