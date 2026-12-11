#!/usr/bin/env python3
"""Mininet builder for any topology file (isp11 by default).  OWNER: M5

    sudo venv/bin/python topology/isp_topo.py                  # isp11 (or $NETRESCUE_TOPO)
    sudo venv/bin/python topology/isp_topo.py --topo diamond
    sudo venv/bin/python topology/isp_topo.py --no-cli         # start, print summary, stop

Everything comes from data/topologies/<name>.json through topology/loader.py:
  * switch s<k> gets datapath id k (Mininet's default for the name), host h<k> gets
    ip 10.0.0.k/24 and mac 00:00:00:00:00:<k> (autoSetMacs)
  * the PORT NUMBERS are passed to addLink explicitly: host port 1, core ports 2, 3, 4...
    in the file's link order, so s4-eth4 really is the s4-s5 link (the loader, the
    controller, monitoring and the scenario scripts all rely on this)
  * every core link has bandwidth and delay from the file (TCLink: htb + netem)
  * secure fail mode and OpenFlow 1.3; static ARP (the network has loops)

plan_links() is pure (no Mininet import): tests/test_isp_topo.py checks the plan on any
machine. Mininet is imported only when a network is actually built.
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from topology.loader import load_topology       # noqa: E402

HOST_LINK_BW_MBPS = 100          # host links: fast, no extra delay


def plan_links(topo):
    """The links to create, in the order to create them, with explicit port numbers.

    Returns dicts {"a", "b", "port_a", "port_b", "bw", "delay", "core"}. For a host link
    a is the host and port_a is None (Mininet numbers the host side itself); delay is a
    string such as "11ms" or None."""
    plan = []
    for h in topo.hosts:
        plan.append({"a": h.id, "b": h.switch, "port_a": None,
                     "port_b": topo.host_port(h.switch), "bw": HOST_LINK_BW_MBPS,
                     "delay": None, "core": False})
    for l in topo.links:
        plan.append({"a": l.a, "b": l.b, "port_a": topo.port(l.a, l.b),
                     "port_b": topo.port(l.b, l.a), "bw": l.bw_mbps,
                     "delay": "%gms" % l.delay_ms, "core": True})
    return plan


def build_net(topo=None, controller_ip="127.0.0.1", controller_port=6653):
    """Create (but do not start) the network for a topology and return it."""
    from mininet.link import TCLink
    from mininet.net import Mininet
    from mininet.node import OVSKernelSwitch, RemoteController

    topo = topo or load_topology()
    net = Mininet(controller=None, switch=OVSKernelSwitch, link=TCLink,
                  autoSetMacs=True, autoStaticArp=True)
    net.addController("c0", controller=RemoteController, ip=controller_ip, port=controller_port)
    for h in topo.hosts:
        net.addHost(h.id, ip="%s/24" % h.ip)
    for s in topo.switches:
        net.addSwitch(s.id, protocols="OpenFlow13", failMode="secure")
    for link in plan_links(topo):
        params = {"bw": link["bw"]}
        if link["delay"]:
            params["delay"] = link["delay"]
        kwargs = dict(params)
        kwargs["max_queue_size"] = 50      # avoid bufferbloat: about 60 ms of queue at 10 Mbit
        if link["port_a"] is not None:
            kwargs["port1"] = link["port_a"]
        kwargs["port2"] = link["port_b"]
        net.addLink(link["a"], link["b"], **kwargs)
    return net


def main(argv=None):
    from mininet.cli import CLI
    from mininet.log import info, setLogLevel

    parser = argparse.ArgumentParser(description="NetRescue topology from a JSON file")
    parser.add_argument("--topo", default=None, help="name or file (default NETRESCUE_TOPO or isp11)")
    parser.add_argument("--controller-ip", default="127.0.0.1")
    parser.add_argument("--controller-port", type=int, default=6653)
    parser.add_argument("--no-cli", action="store_true", help="start, print a summary, and stop")
    args = parser.parse_args(argv)

    topo = load_topology(args.topo)
    setLogLevel("info")
    net = build_net(topo, args.controller_ip, args.controller_port)
    net.start()
    info("*** %s up: %d switches, %d hosts, %d core links. Controller expected at %s:%d\n"
         % (topo.name, len(topo.switches), len(topo.hosts), len(topo.links),
            args.controller_ip, args.controller_port))
    if not args.no_cli:
        CLI(net)
    net.stop()


if __name__ == "__main__":
    main()
