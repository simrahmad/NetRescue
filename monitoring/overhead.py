"""Cost of monitoring and the probe-count / accuracy trade-off.  OWNER: M3

    python3 -m monitoring.overhead                 # table + figure into docs/report/
    python3 -m monitoring.overhead --cpu           # also measure this machine's parsing CPU

Analytic part (exact, from the constants in publisher.py and the topology):
  probes per second   = links x PROBE_COUNT / PUBLISH_INTERVAL_S
  bytes per second    = probes/s x 2 x (84 B echo request + reply on the wire, 98 B with Ethernet)
  share of capacity   = bytes/s on one link versus its capacity (a probe crosses only its own link)
Simulated part: the measured loss of N probes is Binomial(N, p). For each N and true loss p we
report the mean absolute error and the chance that the reading is on the wrong side of the 2 percent
"congested" threshold, with and without the 3-reading moving average.
Measured CPU of the publisher on the VM (top -p <pid>) must be added to the report by hand.
"""
import argparse
import os
import random
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monitoring import publisher                                    # noqa: E402
from monitoring.probe_plan import make_plan                        # noqa: E402
from topology.loader import load_topology                          # noqa: E402

PACKET_BYTES = 98            # 84 B IP packet (56 B payload) + 14 B Ethernet, per direction


def analytic(topo, count=publisher.PROBE_COUNT, interval_s=publisher.PUBLISH_INTERVAL_S):
    probes = len(make_plan(topo).probes)
    pps = probes * count / interval_s
    per_link_bps = count / interval_s * 2 * PACKET_BYTES * 8
    slowest = min(l.bw_mbps for l in topo.links)
    return {"links_probed": probes, "probe_packets_per_s": pps,
            "bytes_per_s_total": pps * 2 * PACKET_BYTES,
            "kbit_per_s_per_link": per_link_bps / 1e3,
            "share_of_slowest_link_pct": per_link_bps / 1e6 / slowest * 100}


def loss_accuracy(counts=(5, 10, 20, 50), losses=(0.0, 1.0, 2.0, 5.0, 10.0), trials=4000,
                  threshold=publisher.THRESHOLDS["congested_loss_pct"], window=publisher.SMOOTHING_WINDOW,
                  seed=1):
    rng = random.Random(seed)
    rows = []
    for n in counts:
        for p in losses:
            err_raw = err_avg = wrong_raw = wrong_avg = 0
            for _ in range(trials):
                reads = [100.0 * sum(rng.random() < p / 100 for _ in range(n)) / n for _ in range(window)]
                raw, avg = reads[-1], sum(reads) / window
                err_raw += abs(raw - p); err_avg += abs(avg - p)
                wrong_raw += (raw >= threshold) != (p >= threshold)
                wrong_avg += (avg >= threshold) != (p >= threshold)
            rows.append({"probes": n, "true_loss_pct": p, "mae_raw": err_raw / trials,
                         "mae_avg": err_avg / trials, "wrong_raw_pct": 100 * wrong_raw / trials,
                         "wrong_avg_pct": 100 * wrong_avg / trials,
                         "seconds_per_reading": n * publisher.PROBE_INTERVAL_S})
    return rows


def parse_cpu(repeats=2000):
    """CPU seconds to parse and classify one snapshot worth of data on this machine (parsing only)."""
    from monitoring.probe import parse_ping
    text = "10 packets transmitted, 9 received, 10% packet loss\nrtt min/avg/max/mdev = 1/2/3/1 ms"
    t = time.process_time()
    for _ in range(repeats * 14):
        publisher.classify_status(**parse_ping(text), util=0.1, missed_probes=0)
    return (time.process_time() - t) / repeats


def markdown(topo, rows):
    a = analytic(topo)
    out = ["| quantity | value |", "|---|---|",
           "| links probed | %d |" % a["links_probed"],
           "| probe packets per second (all links) | %.1f |" % a["probe_packets_per_s"],
           "| monitoring traffic, total | %.1f kB/s |" % (a["bytes_per_s_total"] / 1e3),
           "| monitoring traffic, per link | %.1f kbit/s (%.2f %% of the slowest link) |"
           % (a["kbit_per_s_per_link"], a["share_of_slowest_link_pct"]), "",
           "| probes per reading | true loss % | MAE raw | MAE 3-avg | wrong side of 2 % raw | wrong side 3-avg | s/reading |",
           "|---|---|---|---|---|---|---|"]
    for r in rows:
        out.append("| %d | %g | %.2f | %.2f | %.1f %% | %.1f %% | %.1f |" % (
            r["probes"], r["true_loss_pct"], r["mae_raw"], r["mae_avg"], r["wrong_raw_pct"],
            r["wrong_avg_pct"], r["seconds_per_reading"]))
    return "\n".join(out) + "\n"


def figure(rows, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(1, 2, figsize=(9, 3.6))
    for p in sorted({r["true_loss_pct"] for r in rows if r["true_loss_pct"] > 0}):
        sel = [r for r in rows if r["true_loss_pct"] == p]
        ax[0].plot([r["probes"] for r in sel], [r["mae_avg"] for r in sel], marker="o", label="true loss %g %%" % p)
    ax[0].set_xlabel("probes per reading"); ax[0].set_ylabel("mean abs. error of loss (pts, 3-reading avg)")
    ax[0].legend(fontsize=7); ax[0].grid(alpha=.3)
    sel = [r for r in rows if r["true_loss_pct"] in (1.0, 5.0)]
    for p in (1.0, 5.0):
        s = [r for r in sel if r["true_loss_pct"] == p]
        ax[1].plot([r["probes"] for r in s], [r["wrong_avg_pct"] for r in s], marker="s", label="true %g %%" % p)
    ax[1].set_xlabel("probes per reading"); ax[1].set_ylabel("wrong congested/up verdict (%)")
    ax[1].legend(fontsize=7); ax[1].grid(alpha=.3)
    fig.tight_layout(); fig.savefig(path, dpi=200); plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--topo", default=None)
    ap.add_argument("--out", default=os.path.join(ROOT, "docs", "report"))
    ap.add_argument("--cpu", action="store_true")
    ap.add_argument("--trials", type=int, default=2000)
    args = ap.parse_args(argv)
    topo = load_topology(args.topo)
    rows = loss_accuracy(trials=args.trials)
    os.makedirs(os.path.join(args.out, "data"), exist_ok=True)
    os.makedirs(os.path.join(args.out, "figures"), exist_ok=True)
    md = markdown(topo, rows)
    if args.cpu:
        md += "\nParsing + classification CPU per snapshot on this machine: %.2f ms\n" % (parse_cpu() * 1e3)
    with open(os.path.join(args.out, "data", "monitoring_overhead.md"), "w") as f:
        f.write(md)
    figure(rows, os.path.join(args.out, "figures", "monitoring_overhead.png"))
    print(md)


if __name__ == "__main__":
    main()
