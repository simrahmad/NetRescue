"""Tests for controller/flow_install.py: rules must form loop-free routes that reach the host."""
import itertools
import random

import pytest

from controller import flow_install as fi
from controller.flow_install import Flow
from topology.loader import load_topology


@pytest.fixture(scope="module")
def isp():
    return load_topology("isp11")


def all_simple_paths(topo, src, dst, limit=60):
    """Simple switch paths src -> dst (depth-first, capped) as a test input generator."""
    out, stack = [], [(src, [src])]
    while stack and len(out) < limit:
        here, path = stack.pop()
        if here == dst:
            out.append(path)
            continue
        for nb in topo.neighbours(here):
            if nb not in path:
                stack.append((nb, path + [nb]))
    return out


# ------------------------------------------------------------------- one flow
def test_rules_of_f1_on_its_default_path(isp):
    rules = fi.path_to_rules(isp, Flow("F1", "h1", "h11"), ["s1", "s4", "s5", "s7", "s8", "s11"])
    assert len(rules) == 12
    table = {(sw, ip): port for sw, ip, port in rules}
    assert table[("s11", "10.0.0.11")] == 1                      # last switch: host port
    assert table[("s4", "10.0.0.11")] == isp.port("s4", "s5") == 4
    assert table[("s5", "10.0.0.1")] == isp.port("s5", "s4") == 2   # reverse direction
    assert table[("s1", "10.0.0.1")] == 1


def test_rules_are_listed_downstream_first(isp):
    path = ["s1", "s4", "s5", "s7", "s8", "s11"]
    rules = fi.path_to_rules(isp, Flow("F1", "h1", "h11"), path)
    forward = [sw for sw, ip, _ in rules if ip == "10.0.0.11"]
    reverse = [sw for sw, ip, _ in rules if ip == "10.0.0.1"]
    assert forward == list(reversed(path)) and reverse == path


def test_every_host_pair_of_isp11_gets_a_loop_free_route_that_ends_at_the_host(isp):
    """The brief's acceptance test for task 4: all 110 ordered host pairs, shortest AND
    alternative paths."""
    checked = 0
    for a, b in itertools.permutations(isp.host_ids, 2):
        flow = Flow("X", a, b)
        src, dst = isp.host_switch(a), isp.host_switch(b)
        for path in all_simple_paths(isp, src, dst, limit=4):
            table = fi.merge_rules([fi.path_to_rules(isp, flow, path)])
            for s, d, ip_to, ip_from in ((src, dst, isp.host_ip(b), isp.host_ip(a)),
                                         (dst, src, isp.host_ip(a), isp.host_ip(b))):
                visited, delivered = fi.follow_rules(isp, table, s, ip_to)
                assert delivered, (a, b, path)
                assert len(set(visited)) == len(visited)          # loop-free
                assert visited == (path if s == src else path[::-1])
            checked += 1
    assert checked >= 110


@pytest.mark.parametrize("path, message", [
    ([], "empty"),
    (["s2", "s4", "s5", "s7", "s8", "s11"], "does not go from"),          # wrong start
    (["s1", "s4", "s5", "s7", "s8"], "does not go from"),                 # wrong end
    (["s1", "s4", "s5", "s4", "s5", "s7", "s8", "s11"], "twice"),         # loop
    (["s1", "s5", "s7", "s8", "s11"], "not directly connected"),          # s1-s5 is no link
])
def test_bad_paths_are_rejected(isp, path, message):
    with pytest.raises(ValueError, match=message):
        fi.path_to_rules(isp, Flow("F1", "h1", "h11"), path)


# --------------------------------------------------------------------- diff
def test_changed_rules_returns_only_what_differs(isp):
    flow = Flow("F1", "h1", "h11")
    old = fi.path_to_rules(isp, flow, ["s1", "s4", "s5", "s7", "s8", "s11"])
    new = fi.path_to_rules(isp, flow, ["s1", "s2", "s3", "s6", "s9", "s10", "s11"])
    assert fi.changed_rules(old, old) == [] and fi.changed_rules(None, []) == []
    assert fi.changed_rules(None, new) == new                              # nothing installed yet
    diff = fi.changed_rules(old, new)
    old_port = {(sw, ip): p for sw, ip, p in old}
    assert diff == [r for r in new if old_port.get((r[0], r[1])) != r[2]]      # exactly the differing ones
    assert 0 < len(diff) < len(new)               # s1 and s11 keep their host/neighbour ports where equal
    assert ("s11", "10.0.0.11", 1) not in diff    # the destination host rule is shared by both paths


def test_a_reroute_touches_only_the_branch_and_keeps_shared_rules(isp):
    """Diamond: A -> B changes exactly the two branch-point rules (as in week 1)."""
    d = load_topology("diamond")
    flow = Flow("F1", "h1", "h2")
    a = fi.path_to_rules(d, flow, ["s1", "s2", "s4"])
    b = fi.path_to_rules(d, flow, ["s1", "s3", "s4"])
    assert sorted(fi.changed_rules(a, b)) == sorted([
        ("s1", "10.0.0.2", d.port("s1", "s3")),
        ("s3", "10.0.0.2", d.port("s3", "s4")),
        ("s3", "10.0.0.1", d.port("s3", "s1")),
        ("s4", "10.0.0.1", d.port("s4", "s3")),
    ])


def test_rules_by_switch_and_merge(isp):
    rules = [("s1", "10.0.0.1", 1), ("s1", "10.0.0.2", 2), ("s2", "10.0.0.1", 3)]
    assert fi.rules_by_switch(rules) == {"s1": {"10.0.0.1": 1, "10.0.0.2": 2}, "s2": {"10.0.0.1": 3}}
    assert fi.merge_rules([rules, rules[:1]]) == {("s1", "10.0.0.1"): 1, ("s1", "10.0.0.2"): 2,
                                                  ("s2", "10.0.0.1"): 3}
    with pytest.raises(ValueError, match="conflict"):
        fi.merge_rules([rules, [("s1", "10.0.0.1", 9)]])


# ------------------------------------------------------------------- flows
def test_default_flows(isp):
    assert [(f.id, f.src, f.dst) for f in fi.default_flows(isp)] == [
        ("F1", "h1", "h11"), ("F2", "h3", "h10"), ("F3", "h2", "h8")]
    assert fi.default_flows(load_topology("diamond")) == [Flow("F1", "h1", "h2")]
    assert fi.check_flows(isp, fi.default_flows(isp)) == []


def test_parse_flows(isp):
    assert fi.parse_flows("F1:h1:h11, F2:h3:h10;F3:h2:h8", isp) == list(fi.ISP11_FLOWS)
    for bad in ("", "F1:h1", "F1:h1:h99", "F1:h1:h1", "F1:h1:h11,F1:h3:h10",
                "F1:h1:h11,F2:h11:h3"):           # F2 ends where F1 ends: destination conflict
        with pytest.raises(ValueError):
            fi.parse_flows(bad, isp)


def test_destination_conflicts_are_reported(isp):
    problems = fi.check_flows(isp, [Flow("A", "h1", "h11"), Flow("B", "h2", "h11")])
    assert any("10.0.0.11" in p for p in problems)
    # the reverse direction counts too: A's replies go to h1, B ends at h1
    assert fi.check_flows(isp, [Flow("A", "h1", "h11"), Flow("B", "h3", "h1")])


# ------------------------------------------------------------ default routes
def test_default_routes_reach_every_host_from_every_switch(isp):
    rules = fi.default_rules(isp)
    assert len(rules) == 11 * 11
    table = fi.merge_rules([rules])
    for sw in isp.switch_ids:
        for h in isp.hosts:
            visited, ok = fi.follow_rules(isp, table, sw, h.ip)
            assert ok, (sw, h.id)
    # hop-count shortest: Seattle to New York takes s1-s4-s5-s7-s8-s11? (5 hops) or fewer
    visited, _ = fi.follow_rules(isp, table, "s1", "10.0.0.11")
    from routing.routers import bfs_path
    from routing.graph import topology_graph
    g = topology_graph(isp, {l.id: 1.0 for l in isp.links})
    assert len(visited) - 1 == bfs_path(g, "s1", "s11")[0]


def test_follow_rules_detects_loops_and_black_holes(isp):
    ip = "10.0.0.11"
    loop = {("s1", ip): isp.port("s1", "s2"), ("s2", ip): isp.port("s2", "s1")}
    assert fi.follow_rules(isp, loop, "s1", ip)[1] is False
    assert fi.follow_rules(isp, {}, "s1", ip) == (["s1"], False)               # no rule
    wrong_host = {("s1", ip): 1}                                                # host port, wrong switch
    assert fi.follow_rules(isp, wrong_host, "s1", ip)[1] is False
    assert fi.follow_rules(isp, {("s1", ip): 9}, "s1", ip)[1] is False         # port with no link


# ------------------------------------------- stale rules are safe (property)
def test_stale_rules_left_on_abandoned_hops_never_create_a_loop(isp):
    """The controller installs only changed rules and never deletes the others. After ANY
    sequence of reroutes every switch that still holds a rule for the destination must
    deliver the packet (stale rules are harmless). Checked on random path sequences."""
    rng = random.Random(7)
    flow = Flow("F1", "h1", "h11")
    candidates = all_simple_paths(isp, "s1", "s11", limit=400)
    assert len(candidates) >= 10
    for _ in range(40):
        physical = {}                                   # what the switch tables hold, never cleaned
        installed = []
        for _ in range(8):
            new = fi.path_to_rules(isp, flow, rng.choice(candidates))
            for sw, ip, port in fi.changed_rules(installed, new):
                physical[(sw, ip)] = port
            installed = new
            for ip in ("10.0.0.11", "10.0.0.1"):
                for sw in {s for (s, i) in physical if i == ip}:
                    visited, ok = fi.follow_rules(isp, physical, sw, ip, max_hops=40)
                    assert ok, (sw, ip, visited)
