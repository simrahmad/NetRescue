#!/usr/bin/env python3
"""Figures of the results chapter, all from one command.  OWNER: M5

    python3 experiments/plots.py                  # results.csv -> experiments/results/figures/*.png (200 dpi)
    python3 experiments/plots.py --csv x.csv --out dir --series-run 204003

Figures:
  bars_<metric>.png     grouped bars (scenario x router), error bars = 95 percent confidence interval
  latency_box.png       box plot of per-ping latency (raw samples in results/raw/) per scenario and router;
                        falls back to the per-run mean latency when the raw files are not there
  reroute_series.png    time series of F1 throughput in one run: event, clear, 80 percent threshold,
                        recovery time (default: the first link_fail run of the adaptive router)
Router colours are fixed (colour-blind safe), so a router has the same colour in every figure.
"""
import argparse
import csv
import json
import os
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt                                           # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from experiments import metrics, stats                                    # noqa: E402

DPI = 200
COLOURS = {"hopcount": "#999999", "ospf_static": "#0072B2", "latency_only": "#E69F00", "adaptive": "#D55E00"}
LABELS = {"recovery_time_s": "Recovery time (s)", "packets_lost": "Pings lost in the fault window",
          "avg_latency_ms": "Mean ping latency (ms)", "p95_latency_ms": "p95 ping latency (ms)",
          "throughput_mbps": "Aggregate throughput (Mbit/s)", "fairness_jain": "Jain fairness (3 flows)",
          "route_changes": "Route changes per run"}


def _save(fig, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    fig.tight_layout()
    fig.savefig(path, dpi=DPI)
    plt.close(fig)
    return path


def grouped_bars(summary, metric, path):
    """Grouped bars of one metric with 95 percent CI error bars. Returns the path or None if no data."""
    data = {(s["scenario"], s["router"]): s for s in summary if s["metric"] == metric}
    if not data:
        return None
    scenarios = [s for s in stats.SCENARIO_ORDER if any(k[0] == s for k in data)] or sorted({k[0] for k in data})
    routers = [r for r in stats.ROUTER_ORDER if any(k[1] == r for k in data)]
    width = 0.8 / len(routers)
    fig, ax = plt.subplots(figsize=(8, 3.8))
    for j, r in enumerate(routers):
        xs, ys, err = [], [], [[], []]
        for i, s in enumerate(scenarios):
            d = data.get((s, r))
            if d is None:
                continue
            xs.append(i + (j - (len(routers) - 1) / 2) * width)
            ys.append(d["mean"])
            err[0].append(max(0.0, d["mean"] - d["ci_low"]))
            err[1].append(max(0.0, d["ci_high"] - d["mean"]))
        ax.bar(xs, ys, width * 0.92, yerr=err, capsize=2.5, color=COLOURS.get(r), label=r,
               error_kw={"elinewidth": 1, "ecolor": "#333333"})
    ax.set_xticks(range(len(scenarios)))
    ax.set_xticklabels(scenarios)
    ax.set_ylabel(LABELS.get(metric, metric))
    ax.set_title("%s (mean, 95%% CI)" % LABELS.get(metric, metric), fontsize=10)
    ax.grid(axis="y", alpha=0.3)
    ax.set_axisbelow(True)
    ax.legend(fontsize=8, ncol=len(routers), loc="upper center", bbox_to_anchor=(0.5, -0.12), frameon=False)
    return _save(fig, path)


def latency_samples(raw_dir, rows):
    """{(scenario, router): [rtt_ms ...]} from results/raw/run<id>_ping.csv (+ times.json) in the fault window.
    Empty if the raw files are missing."""
    out = {}
    if not raw_dir or not os.path.isdir(raw_dir):
        return out
    for r in rows:
        rid = int(r["run_id"])
        ping, times = os.path.join(raw_dir, "run%d_ping.csv" % rid), os.path.join(raw_dir, "run%d_times.json" % rid)
        if not (os.path.exists(ping) and os.path.exists(times)):
            continue
        with open(times) as fh:
            t = json.load(fh)
        with open(ping, newline="") as fh:
            for p in csv.DictReader(fh):
                if p["rtt_ms"] and t["event"] <= float(p["send_epoch"]) < t["clear"]:
                    out.setdefault((r["scenario"], r["router"]), []).append(float(p["rtt_ms"]))
    return out


def latency_box(rows, raw_dir, path):
    samples = latency_samples(raw_dir, rows)
    per_ping = bool(samples)
    if not per_ping:                                       # fall back: one value per run
        for r in rows:
            if r.get("avg_latency_ms") is not None:
                samples.setdefault((r["scenario"], r["router"]), []).append(r["avg_latency_ms"])
    if not samples:
        return None
    scenarios = [s for s in stats.SCENARIO_ORDER if any(k[0] == s for k in samples)]
    routers = [r for r in stats.ROUTER_ORDER if any(k[1] == r for k in samples)]
    width = 0.8 / len(routers)
    fig, ax = plt.subplots(figsize=(8.5, 4))
    for j, r in enumerate(routers):
        pos = [i + (j - (len(routers) - 1) / 2) * width for i, s in enumerate(scenarios) if (s, r) in samples]
        vals = [samples[(s, r)] for s in scenarios if (s, r) in samples]
        bp = ax.boxplot(vals, positions=pos, widths=width * 0.85, patch_artist=True, showfliers=False,
                        medianprops={"color": "black"})
        for box in bp["boxes"]:
            box.set(facecolor=COLOURS.get(r), alpha=0.85)
        ax.plot([], [], color=COLOURS.get(r), lw=6, label=r)
    ax.set_xticks(range(len(scenarios)))
    ax.set_xticklabels(scenarios)
    ax.set_ylabel("Ping latency (ms)")
    ax.set_title("Latency in the fault window (%s)" % ("all pings, outliers hidden" if per_ping else "per-run means"),
                 fontsize=10)
    ax.grid(axis="y", alpha=0.3)
    ax.legend(fontsize=8, ncol=len(routers), loc="upper center", bbox_to_anchor=(0.5, -0.12), frameon=False)
    return _save(fig, path)


def reroute_series(raw_dir, run_id, path, flows=("F1", "F2", "F3")):
    """Throughput of every flow in one run with the event, the clear time and the recovery of F1."""
    series_file, times_file = (os.path.join(raw_dir, "run%s_%s" % (run_id, n)) for n in ("series.csv", "times.json"))
    if not (os.path.exists(series_file) and os.path.exists(times_file)):
        return None
    with open(times_file) as fh:
        t = json.load(fh)
    series = {}
    with open(series_file, newline="") as fh:
        for r in csv.DictReader(fh):
            series.setdefault(r["flow"], []).append((float(r["epoch"]), float(r["mbps"])))
    fig, ax = plt.subplots(figsize=(8, 3.6))
    for f in flows:
        if f in series:
            ax.plot([x - t["t0"] for x, _ in series[f]], [y for _, y in series[f]], label=f, lw=1.6 if f == "F1" else 1.0)
    ev, cl = t["event"] - t["t0"], t["clear"] - t["t0"]
    ax.axvline(ev, color="#CC0000", ls="--", lw=1)
    ax.axvline(cl, color="#009E73", ls="--", lw=1)
    ymax = ax.get_ylim()[1]
    ax.text(ev, ymax, " fault", color="#CC0000", va="top", fontsize=8)
    ax.text(cl, ymax, " cleared", color="#009E73", va="top", fontsize=8)
    rec, ok = metrics.recovery_time(series.get("F1", []), t["t0"], t["event"], t["clear"])
    pre = metrics.in_window(series.get("F1", []), t["t0"] + metrics.BASELINE_FROM_S, t["event"])
    if pre:
        ax.axhline(metrics.THRESHOLD_FRACTION * metrics.mean(pre), color="#555555", ls=":", lw=1)
    if rec is not None:
        ax.axvline(ev + rec, color="#0072B2", lw=1)
        ax.text(ev + rec, ymax * 0.82, " F1 recovered +%.1f s" % rec if ok else " not recovered", color="#0072B2", fontsize=8)
    ax.set_xlabel("Time since traffic start (s)")
    ax.set_ylabel("Throughput (Mbit/s)")
    ax.set_title("%s / %s: per-second throughput (dotted: 80%% of F1 before the fault)" % (t.get("scenario"), t.get("router")), fontsize=9)
    ax.legend(fontsize=8, loc="lower left")
    ax.grid(alpha=0.3)
    return _save(fig, path)


def pick_series_run(rows, scenario="link_fail", router="adaptive"):
    ids = sorted(int(r["run_id"]) for r in rows if r["scenario"] == scenario and r["router"] == router)
    return ids[0] if ids else None


def make_all(csv_path, out_dir, series_run=None):
    rows = stats.read_results(csv_path)
    if not rows:
        raise SystemExit("%s has no rows" % csv_path)
    summary = stats.summarise(rows)
    raw_dir = os.path.join(os.path.dirname(os.path.abspath(csv_path)), "raw")
    made = []
    for m in metrics.METRIC_COLUMNS:
        made.append(grouped_bars(summary, m, os.path.join(out_dir, "bars_%s.png" % m)))
    made.append(latency_box(rows, raw_dir, os.path.join(out_dir, "latency_box.png")))
    rid = series_run or pick_series_run(rows)
    made.append(reroute_series(raw_dir, rid, os.path.join(out_dir, "reroute_series.png")) if rid else None)
    return [m for m in made if m]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=os.path.join(ROOT, "experiments", "results", "results.csv"))
    ap.add_argument("--out", default=os.path.join(ROOT, "experiments", "results", "figures"))
    ap.add_argument("--series-run", type=int, default=None)
    args = ap.parse_args(argv)
    for p in make_all(args.csv, args.out, args.series_run):
        print(p)


if __name__ == "__main__":
    main()
