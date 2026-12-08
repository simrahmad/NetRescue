"""Probe plan: which host pings which host for each link, and the rules that pin it.  OWNER: M3

Pure Python (no Mininet, no Ryu): everything is computed from the loaded topology.

THE IDEA. To measure ONE link, send a ping between the hosts of its two end switches and make
sure the packet crosses exactly that link. For link a-b (a is the lower-numbered switch):

    probe      host at a  ->  host at b,  marked with a DSCP value unique to this link
    rule on a  ICMP to ip(host b) with this DSCP  -> output the port toward b
    rule on b  ICMP to ip(host a) with this DSCP  -> output the port toward a   (the reply)

The host links are fast (100 Mbit/s, no delay), so the round-trip time of the probe is the
link's round-trip time plus a fraction of a millisecond. The echo reply carries the same
DSCP as the request (the Linux kernel copies the ToS byte), which is why the reply can be pinned
by the same value. 14 links give 14 probes and 28 static rules. The rules never change while
the controller runs; the controller installs them at priority 20, above all flow rules
(controller/probes.py loads this module).

Direction. The scenario scripts impair the interface that carries a -> b (NR_IF_DATA, e.g.
s4-eth4 for s4-s5), and the probe goes out a -> b, so every impairment is seen by the probe
exactly once in the round trip (a 5 percent loss fault shows as about 5 percent probe loss, not 10).

Limits. A link can be probed only if BOTH of its end switches have a host (true for isp11, one host
per switch). Other links are listed in Plan.unmeasurable and published as "not measured".
DSCP values are 1..63 (0 is ordinary traffic), so at most 63 links are supported.

    plan = make_plan(topo)
    plan.probes          [Probe(link, src_host, dst_host, src_ip, dst_ip, dscp, ...)]
    plan.rules           [(switch, dst_ip, dscp, port), ...]   (also: probe_rules(topo))
"""
from collections import namedtuple

MAX_DSCP = 63

Probe = namedtuple("Probe", "link src_host dst_host src_switch dst_switch src_ip dst_ip dscp")
Plan = namedtuple("Plan", "probes rules unmeasurable")


def tos_of(dscp):
    """The IP ToS byte for a DSCP value (the DSCP occupies the upper six bits): 8 -> 0x20."""
    return dscp << 2


def make_plan(topo):
    """Build the probe plan of a topology (anything with the loader interface)."""
    if len(topo.links) > MAX_DSCP:
        raise ValueError("%d links need more than %d DSCP values" % (len(topo.links), MAX_DSCP))
    probes, rules, unmeasurable = [], [], []
    for index, link in enumerate(topo.links):
        dscp = index + 1                                 # link-file order: stable and unique
        host_a, host_b = topo.host_at(link.a), topo.host_at(link.b)
        if host_a is None or host_b is None:
            unmeasurable.append(link.id)
            continue
        probes.append(Probe(link.id, host_a.id, host_b.id, link.a, link.b,
                            host_a.ip, host_b.ip, dscp))
        rules.append((link.a, host_b.ip, dscp, topo.port(link.a, link.b)))      # the probe
        rules.append((link.b, host_a.ip, dscp, topo.port(link.b, link.a)))      # the reply
    return Plan(probes, rules, unmeasurable)


def probe_rules(topo):
    """The interface the controller expects (docs/api_contract.md, "Probe rules"):
    a list of (switch, dst_ip, dscp, output_port)."""
    return list(make_plan(topo).rules)
