#!/usr/bin/env python3
"""Generate the dashboard's offline data from the real controller logic.  OWNER: M4

    python3 dashboard/make_mock.py            # writes data/mock_metrics.json and data/demo_run.json

Both files are SIMULATED (nothing is measured): the link metrics are made up from a simple load model
(constant flow rates, delay = twice the link delay, small seeded noise), but every route, cost, event and
route change in them comes from controller/core.py running the real routers, so the formats can never drift
from the contract (docs/api_contract.md). Re-run this script whenever the topology file or the API changes.

data/mock_metrics.json   the four contract keys: topology, metrics, current_route (a list, one route per flow), events
data/demo_run.json       a recorded 90 s link_fail run for USE_MOCK=replay: {"simulated": true, "frames": [...]};
                         every frame holds metrics, current_route, events and mode as of that moment
"""
import argparse
import json
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from controller.api_payloads import clean, topology_payload          # noqa: E402
from controller.core import ControllerCore                           # noqa: E402
from controller.flow_install import ISP11_FLOWS                      # noqa: E402
from topology.loader import load_topology                            # noqa: E402

MOCK_FILE = os.path.join(ROOT, "data", "mock_metrics.json")
REPLAY_FILE = os.path.join(ROOT, "data", "demo_run.json")
FLOW_MBPS = {"F1": 2.5, "F2": 1.5, "F3": 2.0}      # offered load of the three flows in the simulation
INTERVAL_S = 1.5                                    # the monitor's publish interval
RUN_S, EVENT_S, CLEAR_S = 90, 15, 75                # the experiment timeline (experiments/PROTOCOL.md)
FAULT_LINK = "s4-s5"
SCENARIO_NOTE = ("SIMULATED recording for demos: link s4-s5 fails at 15 s and is restored at 75 s. Metrics are made up; "
                 "routes, costs and events come from the real controller logic (controller/core.py).")


def path_links(topo, switches):
    return [topo.link(a, b).id for a, b in zip(switches, switches[1:])]


def make_snapshot(topo, core, rng, t, down=(), stamp="2026-12-07T10:00:00Z"):
    """One simulated metrics snapshot for the flows' current paths."""
    load = {l.id: 0.0 for l in topo.links}
    for flow in core.flows:
        for link in path_links(topo, core.paths[flow.id]):
            load[link] += FLOW_MBPS.get(flow.id, 2.0)
    links = []
    for l in topo.links:
        if l.id in down:
            links.append({"link": l.id, "latency_ms": None, "loss_pct": 100.0, "throughput_mbps": 0.0, "util": 0.0,
                          "capacity_mbps": l.bw_mbps, "status": "down"})
            continue
        carried = min(load[l.id], l.bw_mbps)
        util = round(min(1.0, carried / l.bw_mbps + rng.uniform(-0.02, 0.02)) if carried else 0.0, 3)
        util = max(0.0, util)
        loss = round(max(0.0, (load[l.id] - l.bw_mbps) / max(load[l.id], 1e-9) * 100), 2)
        queue = 8.0 * max(0.0, util - 0.7) ** 2 * 10
        links.append({"link": l.id, "latency_ms": round(2 * l.delay_ms * rng.uniform(0.97, 1.05) + queue, 2),
                      "loss_pct": loss, "throughput_mbps": round(carried, 2), "util": util,
                      "capacity_mbps": l.bw_mbps, "status": "congested" if util >= 0.8 or loss >= 2 else "up"})
    return {"timestamp": stamp, "links": links}


def stamp_of(seconds):
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return "2026-12-07T%02d:%02d:%02dZ" % (10 + h, m, s)


def build_mock(topo=None, seed=7):
    """The four-key mock file content (a healthy network with the flows on their first paths)."""
    topo = topo or load_topology("isp11")
    rng = random.Random(seed)
    core = ControllerCore(topo, router="adaptive")
    core.handle_snapshot(make_snapshot(topo, core, rng, 0, stamp=stamp_of(0)))
    snap = make_snapshot(topo, core, rng, 1, stamp=stamp_of(1.5))
    core.handle_snapshot(snap)
    state = core.get_state()
    return clean({"topology": topology_payload(topo), "metrics": snap,
                  "current_route": state["routes"], "events": state["events"]})


def build_replay(topo=None, router="adaptive", seed=11, scenario_link=FAULT_LINK):
    """Recorded run: frames every INTERVAL_S seconds from 0 to RUN_S."""
    topo = topo or load_topology("isp11")
    rng = random.Random(seed)
    core = ControllerCore(topo, router=router)
    frames, k = [], 0
    while k * INTERVAL_S <= RUN_S:
        t = k * INTERVAL_S
        down = {scenario_link} if EVENT_S <= t < CLEAR_S else set()
        snap = make_snapshot(topo, core, rng, t, down, stamp_of(t))
        core.handle_snapshot(snap)
        state = core.get_state()
        frames.append({"t": round(t, 2), "mode": core.mode, "metrics": snap,
                       "current_route": state["routes"], "events": state["events"]})
        k += 1
    return clean({"simulated": True, "note": SCENARIO_NOTE, "scenario": "link_fail", "router": router,
                  "interval_s": INTERVAL_S, "topology": topology_payload(topo), "frames": frames})


SAMPLE_FILE = os.path.join(ROOT, "dashboard", "sample_results.csv")


def build_sample_results(seed=3, repeats=5):
    """MADE-UP rows in the results schema v2 (experiments/PROTOCOL.md) so the comparison page can be built and
    shown before real results exist. The page labels this file SAMPLE DATA; it must never appear in the report."""
    from experiments.metrics import RESULT_COLUMNS
    rng = random.Random(seed)
    scenarios = ["delay", "loss", "bandwidth", "link_fail", "multi_fail"]
    routers = ["hopcount", "ospf_static", "latency_only", "adaptive"]
    base = {"hopcount": 1.0, "ospf_static": 0.95, "latency_only": 0.5, "adaptive": 0.4}
    rows = []
    for si, sc in enumerate(scenarios, 1):
        for ri, r in enumerate(routers, 1):
            for k in range(1, repeats + 1):
                f = base[r]
                rec = max(0.0, rng.gauss(20 * f, 2))
                rows.append({"run_id": si * 100000 + ri * 1000 + k, "scenario": sc, "router": r, "repeat": k,
                             "recovery_time_s": round(rec, 2), "packets_lost": int(rec * 8 + rng.random() * 20),
                             "avg_latency_ms": round(rng.gauss(90 * f + 30, 5), 2),
                             "p95_latency_ms": round(rng.gauss(140 * f + 40, 8), 2),
                             "throughput_mbps": round(rng.gauss(14 - 3 * f, 0.5), 3),
                             "fairness_jain": round(min(1.0, rng.gauss(0.9, 0.03)), 4),
                             "route_changes": 0 if r in ("hopcount", "ospf_static") else int(rng.random() * 3) + 1,
                             "recovered": 1, "seed": 2026 + k})
    return RESULT_COLUMNS, rows


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--topo", default="isp11")
    ap.add_argument("--mock", default=MOCK_FILE)
    ap.add_argument("--replay", default=REPLAY_FILE)
    args = ap.parse_args(argv)
    topo = load_topology(args.topo)
    for path, data in ((args.mock, build_mock(topo)), (args.replay, build_replay(topo))):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1, allow_nan=False)
            fh.write("\n")
        print("wrote", path)
    import csv
    columns, rows = build_sample_results()
    with open(SAMPLE_FILE, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)
    print("wrote", SAMPLE_FILE, "(MADE-UP sample data)")


if __name__ == "__main__":
    main()
