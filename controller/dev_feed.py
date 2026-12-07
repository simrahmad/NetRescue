#!/usr/bin/env python3
"""Development tool: write a fake metrics snapshot for the adaptive controller.  OWNER: Simrah

NOT the monitoring code (that is M3's monitoring/ folder). This lets the controller be tested
before live metrics exist, on any topology (default isp11, or NETRESCUE_TOPO).

  python controller/dev_feed.py normal      every link healthy
  python controller/dev_feed.py congest     the fault link congested (loss, delay, load)
  python controller/dev_feed.py fail        the fault link down
  python controller/dev_feed.py multi_fail  isp11 only: s4-s5 and s5-s7 down
  python controller/dev_feed.py recover     same as normal

The fault link is s4-s5 on isp11 (where flows F1 and F3 meet) and s1-s2 on the diamond; change
it with --link. The controller re-reads the file every second (make adaptive-dev), so a state
held for 3 seconds counts as 3 consecutive readings, which is what hysteresis needs.
Output file: $NETRESCUE_DEV_FEED or /tmp/netrescue_feed.json
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from topology.loader import load_topology      # noqa: E402

DEFAULT_FILE = "/tmp/netrescue_feed.json"
SCENARIOS = ("normal", "congest", "fail", "multi_fail", "recover")
FAULT_LINK = {"isp11": "s4-s5", "diamond": "s1-s2"}
MULTI_FAIL_LINKS = ("s4-s5", "s5-s7")


def _link(link_id, latency, loss, util, capacity, status="up"):
    return {"link": link_id, "latency_ms": latency, "loss_pct": loss,
            "throughput_mbps": round(util * capacity, 2), "util": util,
            "capacity_mbps": capacity, "status": status}


def fault_link(topo, link=None):
    """The link the scenarios hit: the argument, else the topology's usual one."""
    if link is not None:
        topo.link(link)                              # raises ValueError if unknown
        return link
    return FAULT_LINK.get(topo.name, topo.link_ids[0])


def snapshot(scenario, topo=None, link=None, now=None):
    """Metrics snapshot (docs/api_contract.md) for a scenario, one entry per link."""
    topo = topo or load_topology()
    if scenario not in SCENARIOS:
        raise ValueError("unknown scenario %r (choose from %s)" % (scenario, ", ".join(SCENARIOS)))
    hit = fault_link(topo, link)
    down = set()
    if scenario == "fail":
        down = {hit}
    elif scenario == "multi_fail":
        if not all(l in topo.link_ids for l in MULTI_FAIL_LINKS):
            raise ValueError("multi_fail needs links %s" % " and ".join(MULTI_FAIL_LINKS))
        down = set(MULTI_FAIL_LINKS)
    links = []
    for l in topo.links:
        rtt = 2.0 * l.delay_ms                       # probes measure the round trip
        if l.id in down:
            links.append(_link(l.id, None, 100.0, 0.0, l.bw_mbps, "down"))
        elif scenario == "congest" and l.id == hit:
            links.append(_link(l.id, round(rtt + 135.0, 2), 4.2, 0.92, l.bw_mbps, "congested"))
        else:
            links.append(_link(l.id, rtt, 0.0, 0.10, l.bw_mbps))
    stamp = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"timestamp": stamp, "links": links}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("scenario", choices=SCENARIOS)
    parser.add_argument("--file", default=os.environ.get("NETRESCUE_DEV_FEED", DEFAULT_FILE))
    parser.add_argument("--topo", default=None, help="topology name or file (default NETRESCUE_TOPO or isp11)")
    parser.add_argument("--link", default=None, help="fault link, e.g. s4-s5")
    args = parser.parse_args(argv)
    topo = load_topology(args.topo)
    snap = snapshot(args.scenario, topo, args.link)
    tmp = args.file + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(snap, f, indent=2)
    os.replace(tmp, args.file)           # atomic: the controller never reads half a file
    print("wrote %s scenario (%s, %d links) to %s" % (args.scenario, topo.name,
                                                      len(snap["links"]), args.file))


if __name__ == "__main__":
    main()
