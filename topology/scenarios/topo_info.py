#!/usr/bin/env python3
"""Topology facts for the scenario scripts (standard library only).  OWNER: Zainab Fatima

  topo_info.py link <link_id>    shell assignments for one core link, for `eval`:
                                   NR_IF_DATA   interface that carries the low-number -> high-number
                                                direction (the switch named FIRST in the link id)
                                   NR_IF_PEER   interface on the other end
                                   NR_BASE_DELAY_MS, NR_BASE_RATE_MBIT   the healthy values from the JSON
  topo_info.py links             every core link id, one per line, in file order

The topology comes from env NR_TOPOLOGY (a name such as "isp11" or "diamond", or a path to a
JSON file; default isp11), or from --topology. Interface names follow the port rule in
data/topologies/README.md: <switch>-eth<port>, port numbers 2, 3, 4... in file order.
Errors go to stderr as "ERROR: ..." with exit status 1.
"""
import argparse
import importlib.util
import os
import shlex
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))


def _load_topo_module():
    """Import routing/topo.py as a stand-alone module (no package, no dependencies)."""
    spec = importlib.util.spec_from_file_location("nr_topo", os.path.join(REPO, "routing", "topo.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _num(value):
    return "%g" % value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--topology", default=os.environ.get("NR_TOPOLOGY", "isp11"))
    sub = parser.add_subparsers(dest="cmd", required=True)
    one = sub.add_parser("link")
    one.add_argument("link_id")
    sub.add_parser("links")
    args = parser.parse_args(argv)

    try:
        topo_mod = _load_topo_module()
        topo = topo_mod.load_topology(args.topology)
        if args.cmd == "links":
            print("\n".join(topo.link_ids))
            return 0
        link = topo.link(args.link_id)                     # ValueError lists the known links
        values = {
            "NR_IF_DATA": topo.iface(link["a"], link["b"]),
            "NR_IF_PEER": topo.iface(link["b"], link["a"]),
            "NR_BASE_DELAY_MS": _num(link["delay_ms"]),
            "NR_BASE_RATE_MBIT": _num(link["bw_mbps"]),
        }
        for key, value in values.items():
            print("%s=%s" % (key, shlex.quote(value)))
        return 0
    except (OSError, ValueError, KeyError) as exc:
        print("ERROR: %s (topology %s)" % (exc, args.topology), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
