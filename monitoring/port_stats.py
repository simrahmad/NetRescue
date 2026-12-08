"""Link utilization from port byte counters, for any topology.  OWNER: M3

No link or interface name is written in this file: everything comes from the loaded topology
(topology/loader.py: topo.iface(a, b), link.bw_mbps).

A link has TWO directions and each one has its own transmit counter on the switch that sends:
    a -> b   interface topo.iface(a, b)   (for s4-s5: s4-eth4)
    b -> a   interface topo.iface(b, a)   (for s4-s5: s5-eth2)
The busier direction is the bottleneck, so the link's utilization is the LARGER of the two.

Capacity. Utilization is measured against min(nominal capacity, effective rate), where the
effective rate is the htb rate that Mininet's TCLink (and topology/scenarios/bandwidth.sh)
sets on the interface. Without this a link throttled from 20 to 2 Mbit/s and carrying 2 Mbit/s
would show utilization 0.1 (2/20) and look healthy.
"""
import re
import subprocess

DOWN_STATES = ("down", "lowerlayerdown", "notpresent")
_RATE = re.compile(r"\brate\s+([0-9.]+)\s*([KMG]?)(bit|bps)", re.I)
_UNIT_MBPS = {"": 1e-6, "k": 1e-3, "m": 1.0, "g": 1e3}


# ----------------------------------------------------------------- counters
def throughput_mbps(prev_bytes, curr_bytes, interval_s):
    """Mbps sent between two counter readings. A counter reset (curr < prev) gives 0."""
    if interval_s <= 0 or curr_bytes < prev_bytes:
        return 0.0
    return (curr_bytes - prev_bytes) * 8 / interval_s / 1e6


def compute_utilization(prev_bytes, curr_bytes, interval_s, capacity_mbps):
    """Return utilization as a fraction 0.0..1.0."""
    if capacity_mbps is None or capacity_mbps <= 0:
        return 0.0
    util = throughput_mbps(prev_bytes, curr_bytes, interval_s) / capacity_mbps
    return min(max(util, 0.0), 1.0)


def link_ifaces(topo, link_id):
    """(interface a -> b, interface b -> a) of a link."""
    link = topo.link(link_id)
    return topo.iface(link.a, link.b), topo.iface(link.b, link.a)


def all_ifaces(topo):
    """{link id: (iface a->b, iface b->a)} for every core link."""
    return {l.id: (topo.iface(l.a, l.b), topo.iface(l.b, l.a)) for l in topo.links}


def link_load(prev, curr, interval_s, capacities):
    """Throughput and utilization of one link from its two counters.

    prev, curr    (tx bytes a->b, tx bytes b->a), None for a counter that could not be read
    capacities    (capacity a->b, capacity b->a) in Mbit/s
    Returns (throughput_mbps, util): the larger of the two directions, or (None, None)
    if no direction could be read."""
    rates, utils = [], []
    for p, c, cap in zip(prev, curr, capacities):
        if p is None or c is None:
            continue
        rates.append(throughput_mbps(p, c, interval_s))
        utils.append(compute_utilization(p, c, interval_s, cap))
    if not rates:
        return None, None
    return max(rates), max(utils)


def read_tx_bytes(iface):
    """Transmit byte counter of a switch interface (Mininet switches are in the root namespace)."""
    with open("/sys/class/net/%s/statistics/tx_bytes" % iface) as f:
        return int(f.read())


def iface_is_down(iface):
    """True if the interface is down (e.g. after topology/scenarios/link_fail.sh down)."""
    try:
        with open("/sys/class/net/%s/operstate" % iface) as f:
            return f.read().strip() in DOWN_STATES
    except OSError:
        return True


# ------------------------------------------------------- effective capacity
def parse_htb_rate(text):
    """Rate in Mbit/s of the first htb class in `tc class show dev X` output, or None.

        class htb 5:1 root leaf 10: prio 0 rate 2Mbit ceil 2Mbit burst 1600b cburst 1600b
    """
    for line in text.splitlines():
        if line.startswith("class htb"):
            m = _RATE.search(line)
            if m:
                return float(m.group(1)) * _UNIT_MBPS[m.group(2).lower()] * (1 if m.group(3).lower() == "bit" else 8)
    return None


def read_effective_rate_mbps(iface, run=None):
    """htb rate of an interface in Mbit/s, or None if it cannot be read (no tc, no htb class).

    run(args) -> text is injectable for tests; the default runs `tc` and returns its output."""
    run = run or _run_tc
    try:
        return parse_htb_rate(run(["tc", "class", "show", "dev", iface]))
    except (OSError, subprocess.SubprocessError):
        return None


def _run_tc(args):
    return subprocess.run(args, capture_output=True, text=True, timeout=2).stdout


def effective_capacity(nominal_mbps, effective_mbps):
    """Capacity to measure utilization against: the lower of nominal and effective rate."""
    if effective_mbps is None or effective_mbps <= 0:
        return nominal_mbps
    return min(nominal_mbps, effective_mbps)


# ----------------------------------------------------------- OpenFlow helper
def request_port_stats(datapath):
    """Ask a switch for port statistics (call from the Ryu controller).

    The reply arrives as ofp_event.EventOFPPortStatsReply; pass the datapath id and
    ev.msg.body to tx_bytes_from_reply()."""
    parser = datapath.ofproto_parser
    datapath.send_msg(parser.OFPPortStatsRequest(datapath, 0, datapath.ofproto.OFPP_ANY))


def tx_bytes_from_reply(topo, dpid, body):
    """Port stats reply body -> {iface: tx_bytes} for the core interfaces of that switch."""
    sw = topo.switch_for_dpid(dpid)
    if sw is None:
        return {}
    ports = {topo.port(sw, n): topo.iface(sw, n) for n in topo.neighbours(sw)}
    return {ports[s.port_no]: s.tx_bytes for s in body if s.port_no in ports}
