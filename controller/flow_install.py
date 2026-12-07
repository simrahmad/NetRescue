"""Hop-by-hop flow installation for ANY topology.  OWNER: Simrah

Replaces the hardcoded plan_for("A"/"B") of week 1. No Ryu or Mininet imports, so every
function here is unit-tested anywhere (tests/test_flow_install.py).

A RULE is a tuple (switch, dst_ip, port): "on <switch>, IPv4 traffic for <dst_ip> leaves
through <port>". Rules match the destination address only (like the old plan), so the
rules of one flow are:
  forward   one rule per switch of the path, toward the destination host
  reverse   the same path backwards, toward the source host (replies, TCP ACKs, ping)

    flow  = Flow("F1", "h1", "h11")
    rules = path_to_rules(topo, flow, ["s1", "s4", "s5", "s7", "s8", "s11"])
    # [("s11", "10.0.0.11", 1), ("s8", "10.0.0.11", 4), ..., ("s1", "10.0.0.1", 1)]
    changed_rules(old_rules, new_rules)      # only what must be (re)sent on a route change

ORDER. Rules are listed downstream first (destination end of each direction first). A
controller that sends them in this order never points a switch at a next hop that does not
know the way yet, so a reroute does not black-hole packets while it is being installed.

LIMITATION. Because rules match the destination only, two flows must not need different
ports for the same (switch, destination ip). check_flows() reports such conflicts; with
the standard flows of the brief (F1 h1->h11, F2 h3->h10, F3 h2->h8) there are none, since
every flow ends at its own host. Flows that share a destination would need a source match.

LOW-PRIORITY DEFAULT ROUTES. default_rules() gives every switch a hop-count route to every
host (a BFS tree per destination), installed at a lower priority than the flow rules. They
make the whole network reachable (pingall, probes to any host) before and after the flows'
own rules exist, and are overridden wherever a flow rule exists.
"""
from collections import deque, namedtuple

Flow = namedtuple("Flow", "id src dst")      # src and dst are HOST ids: Flow("F1", "h1", "h11")

# The three flows of the brief (section 4.4), used when the topology is isp11.
ISP11_FLOWS = (Flow("F1", "h1", "h11"), Flow("F2", "h3", "h10"), Flow("F3", "h2", "h8"))


# ---------------------------------------------------------------- flows
def default_flows(topo):
    """Standard flows: F1/F2/F3 of the brief if the topology has those hosts, otherwise a
    single flow F1 between the first and the last host."""
    hosts = set(topo.host_ids)
    if all(f.src in hosts and f.dst in hosts for f in ISP11_FLOWS):
        return list(ISP11_FLOWS)
    ids = list(topo.host_ids)
    if len(ids) < 2:
        raise ValueError("topology %s needs at least two hosts for a flow" % topo.name)
    return [Flow("F1", ids[0], ids[-1])]


def parse_flows(text, topo):
    """Flows from text such as "F1:h1:h11,F2:h3:h10" (the NETRESCUE_FLOWS variable)."""
    flows = []
    for item in text.replace(";", ",").split(","):
        item = item.strip()
        if not item:
            continue
        parts = item.split(":")
        if len(parts) != 3 or not all(parts):
            raise ValueError("bad flow %r (expected ID:SRC_HOST:DST_HOST)" % item)
        flows.append(Flow(*parts))
    if not flows:
        raise ValueError("no flows given")
    problems = check_flows(topo, flows)
    if problems:
        raise ValueError("; ".join(problems))
    return flows


def flow_switches(topo, flow):
    """(source switch, destination switch) of a flow."""
    return topo.host_switch(flow.src), topo.host_switch(flow.dst)


def check_flows(topo, flows):
    """List of problems (empty = fine): unknown hosts, src == dst, repeated flow ids, and
    destination conflicts (see the module docstring)."""
    problems = []
    ids = [f.id for f in flows]
    for fid in {i for i in ids if ids.count(i) > 1}:
        problems.append("flow id %s is used twice" % fid)
    known = set(topo.host_ids)
    wanted = {}                                  # destination ip -> flows that end there
    for f in flows:
        bad = [h for h in (f.src, f.dst) if h not in known]
        if bad:
            problems.append("flow %s uses unknown host %s" % (f.id, ", ".join(bad)))
            continue
        if f.src == f.dst:
            problems.append("flow %s has the same source and destination" % f.id)
            continue
        for ip in (topo.host_ip(f.dst), topo.host_ip(f.src)):
            wanted.setdefault(ip, []).append(f.id)
    for ip, owners in sorted(wanted.items()):
        if len(owners) > 1:
            problems.append("flows %s all need rules for destination %s; destination-only "
                            "rules cannot give them different paths" % (", ".join(owners), ip))
    return problems


# ---------------------------------------------------------------- rules
def _check_path(topo, flow, path):
    path = list(path)
    src_sw, dst_sw = flow_switches(topo, flow)
    if not path:
        raise ValueError("empty path for flow %s" % flow.id)
    if path[0] != src_sw or path[-1] != dst_sw:
        raise ValueError("path %s does not go from %s to %s (flow %s)"
                         % ("-".join(path), src_sw, dst_sw, flow.id))
    if len(set(path)) != len(path):
        raise ValueError("path %s visits a switch twice (loop)" % "-".join(path))
    for a, b in zip(path, path[1:]):
        topo.port(a, b)                          # raises ValueError if not connected
    return path


def _direction(topo, path, dst_ip):
    """Rules that carry traffic for dst_ip along path (listed last switch first)."""
    rules = [(path[-1], dst_ip, topo.host_port(path[-1]))]
    for here, nxt in zip(reversed(path[:-1]), reversed(path[1:])):
        rules.append((here, dst_ip, topo.port(here, nxt)))
    return rules


def path_to_rules(topo, flow, path):
    """All rules of one flow on a switch path: forward (to the destination host) and
    reverse (to the source host). Returns a list of (switch, dst_ip, port), downstream
    first. Raises ValueError if the path is not a loop-free route from the flow's source
    switch to its destination switch."""
    path = _check_path(topo, flow, path)
    forward = _direction(topo, path, topo.host_ip(flow.dst))
    reverse = _direction(topo, list(reversed(path)), topo.host_ip(flow.src))
    return forward + reverse


def changed_rules(old_rules, new_rules):
    """Rules of new_rules that are missing or different in old_rules, in new_rules order.

    Both arguments are lists of (switch, dst_ip, port) (None counts as empty). The result
    is exactly what must be (re)sent: a rule on a switch that appears on both paths with
    the same port is not touched."""
    old = {}
    for sw, ip, port in old_rules or ():
        old[(sw, ip)] = port
    return [(sw, ip, port) for sw, ip, port in new_rules or () if old.get((sw, ip)) != port]


def rules_by_switch(rules):
    """{switch: {dst_ip: port}} view of a rule list."""
    table = {}
    for sw, ip, port in rules:
        table.setdefault(sw, {})[ip] = port
    return table


def merge_rules(rule_lists):
    """Combine the rules of several flows into one {(switch, ip): port} table.

    Raises ValueError if two flows ask for different ports for the same (switch, ip)."""
    table = {}
    for rules in rule_lists:
        for sw, ip, port in rules:
            if table.setdefault((sw, ip), port) != port:
                raise ValueError("conflict on %s for %s: ports %s and %s"
                                 % (sw, ip, table[(sw, ip)], port))
    return table


# ------------------------------------------------------- default routes
def default_rules(topo):
    """Hop-count routes from every switch to every host, as (switch, dst_ip, port).

    One BFS per destination, neighbours tried in link-file order, so the result is
    deterministic. Every switch moves strictly closer to the host, so there are no loops.
    Installed at a lower priority than the flow rules (see AdaptiveController)."""
    rules = []
    for host in topo.hosts:
        dst_sw = host.switch
        dist = {dst_sw: 0}
        queue = deque([dst_sw])
        while queue:
            sw = queue.popleft()
            for nb in topo.neighbours(sw):
                if nb not in dist:
                    dist[nb] = dist[sw] + 1
                    queue.append(nb)
        rules.append((dst_sw, host.ip, topo.host_port(dst_sw)))
        for sw in topo.switch_ids:
            if sw == dst_sw or sw not in dist:
                continue
            nxt = next(n for n in topo.neighbours(sw) if dist.get(n) == dist[sw] - 1)
            rules.append((sw, host.ip, topo.port(sw, nxt)))
    return rules


# ------------------------------------------------------------ checking
def follow_rules(topo, table, src_switch, dst_ip, max_hops=None):
    """Walk a rule table from src_switch for packets to dst_ip.

    table: {(switch, ip): port} or a rule list. Returns (switches visited, delivered):
    delivered is True when the packet leaves through the host port of the switch the host
    is attached to. Stops (delivered False) on a missing rule, a rule that points at a
    port with no link, or a loop. This is the test oracle for "loop-free route that ends
    at the destination host"."""
    if not isinstance(table, dict):
        table = {(sw, ip): port for sw, ip, port in table}
    peer = {}
    for l in topo.links:
        peer[(l.a, topo.port(l.a, l.b))] = l.b
        peer[(l.b, topo.port(l.b, l.a))] = l.a
    host = topo.host_by_ip(dst_ip)
    limit = max_hops or len(topo.switch_ids) + 1
    here, visited = src_switch, [src_switch]
    for _ in range(limit):
        port = table.get((here, dst_ip))
        if port is None:
            return visited, False
        if port == topo.host_port(here):
            return visited, here == host.switch
        nxt = peer.get((here, port))
        if nxt is None or nxt in visited:
            return visited, False
        visited.append(nxt)
        here = nxt
    return visited, False
