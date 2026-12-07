"""Offline sensitivity sweep of the adaptive router.  OWNER: Zainab Fatima

Replays synthetic metric traces through the routing engine (no Mininet, no Ryu) and varies
the hysteresis margin, the number of confirmations and the cost weights, to show the trade
between STABILITY (few route changes) and RESPONSIVENESS (fast reroute).

    python -m routing.sweep                  # full sweep (about a minute)
    python -m routing.sweep --quick          # small grid (used by the tests)

GRIDS (all with the adaptive router, 10 seeds, the six scenarios below)
  hysteresis   margin 0..40 percent x confirmations 1..5, default weights
  weights      six (alpha, beta, gamma) sets at margin 20 percent, 3 confirmations
  constants    reference constants of the cost model, one at a time: P_ref, L_ref, util model
  cooldown     0, 3, 6, 10, 20 readings of cooldown after a switch

THE TRACE MODEL (synthetic - state this in the report)
  isp11 with three flows F1 h1->h11, F2 h3->h10, F3 h2->h8 offering FLOW_MBPS (3 Mbit/s) each. Every
  `interval_s` seconds a snapshot is produced from simple physics and fed to the router:
    load      sum of the offered rates of the flows currently routed over the link (closed
              loop: the router's last decision decides where the load is, so moving a flow
              raises the utilization of its new links; this is what makes flapping possible)
    util      load / capacity, clipped to 1 (capacity = the link's effective capacity)
    latency   2 x delay + fault delay + 30 * min(load/capacity, 1.2)^3   ms  (queueing)
    loss      fault loss + 10 % per unit of overload beyond 95 % of capacity
    noise     Gaussian measurement noise: latency 5 %, util 0.02, loss 0.15 points (x noise)
    status    down for a failed link, congested above util 0.8 or loss 2 %, else up
  A scenario (brief, section 4.4) hits s4-s5 at t = 15 s and clears it at t = 75 s of a 90 s
  run: delay (+100 ms), loss (5 %), bandwidth (capacity 2 Mbit/s), link_fail, multi_fail
  (s4-s5 and s5-s7 down). The control run "none" has no fault at all: any route change in it
  is a false alarm (flapping).
  Utilization is measured against the EFFECTIVE capacity here. If monitoring measures it against
  the nominal capacity, the bandwidth scenario is visible only through latency and loss.

METRICS per run
  route_changes        path switches of all three flows (first paths not counted)
  readings_to_reroute  readings between the fault becoming visible and the moment F1 (and F3)
                       are on a path that avoids the faulted link(s); 0 = same reading.
                       Seconds = readings x interval_s. Monitoring delay is NOT included.
                       Only flows that were ON the faulted link when it started are timed
                       (a flow that had already left it, e.g. through earlier flapping, is not
                       "rerouted by the fault").
  n_affected           how many of F1, F3 were on the faulted link at onset (0, 1 or 2)
  n_rerouted           how many of those rerouted before the fault cleared

Output (default docs/report/): data/sweep_runs.csv (one row per run), data/sweep_summary.csv
(means over seeds), data/sweep_tables.md (tables for the report), figures/sweep_margin_confirmations.png,
figures/sweep_weights.png, figures/sweep_constants_cooldown.png.
"""
import argparse
import csv
import math
import os
import random
import statistics
import sys
import time

if __package__ in (None, ""):
    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from routing.routers import make_router                                   # noqa: E402
from routing.topo import load_topology                                    # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_OUT = os.path.join(ROOT, "docs", "report")

FLOWS = {"F1": ("s1", "s11"), "F2": ("s3", "s10"), "F3": ("s2", "s8")}
AFFECTED = ("F1", "F3")                      # the flows that cross s4-s5 on their default path
FLOW_MBPS = {"F1": 3.0, "F2": 3.0, "F3": 3.0}     # offered load per flow (assumption; --flow-mbps)
SCENARIOS = {
    "none": {},
    "delay": {"s4-s5": {"add_latency_ms": 100.0}},
    "loss": {"s4-s5": {"add_loss_pct": 5.0}},
    "bandwidth": {"s4-s5": {"cap_mbps": 2.0}},
    "link_fail": {"s4-s5": {"down": True}},
    "multi_fail": {"s4-s5": {"down": True}, "s5-s7": {"down": True}},
}
SOFT_SCENARIOS = ("delay", "loss", "bandwidth")      # degradations (hysteresis matters), not failures

MARGINS = [0.0, 0.05, 0.10, 0.20, 0.30, 0.40]
CONFIRMATIONS = [1, 2, 3, 4, 5]
WEIGHT_SETS = {
    "default 0.4/0.4/0.2": {"alpha": 0.4, "beta": 0.4, "gamma": 0.2},
    "latency-heavy 0.7/0.2/0.1": {"alpha": 0.7, "beta": 0.2, "gamma": 0.1},
    "loss-heavy 0.2/0.7/0.1": {"alpha": 0.2, "beta": 0.7, "gamma": 0.1},
    "util-heavy 0.2/0.2/0.6": {"alpha": 0.2, "beta": 0.2, "gamma": 0.6},
    "equal 1/3 each": {"alpha": 1 / 3, "beta": 1 / 3, "gamma": 1 / 3},
    "latency only 1/0/0": {"alpha": 1.0, "beta": 0.0, "gamma": 0.0},
}
DEFAULT_WEIGHTS_NAME = "default 0.4/0.4/0.2"


# ------------------------------------------------------------- trace model
def link_metrics(link, load_mbps, fault, rnd, noise):
    """One noisy measurement of one link from the physics above."""
    if fault.get("down"):
        return {"link": link["id"], "latency_ms": None, "loss_pct": 100.0, "util": 0.0,
                "throughput_mbps": 0.0, "capacity_mbps": link["bw_mbps"], "status": "down"}
    cap = fault.get("cap_mbps", link["bw_mbps"])
    raw = load_mbps / cap
    latency = 2.0 * link["delay_ms"] + fault.get("add_latency_ms", 0.0) + 30.0 * min(raw, 1.2) ** 3
    loss = fault.get("add_loss_pct", 0.0) + 10.0 * max(0.0, raw - 0.95)
    util = min(raw, 1.0)
    latency *= 1.0 + rnd.gauss(0.0, 0.05 * noise)
    util = min(max(util + rnd.gauss(0.0, 0.02 * noise), 0.0), 1.0)
    loss = max(loss + rnd.gauss(0.0, 0.15 * noise), 0.0)
    status = "congested" if (util >= 0.8 or loss >= 2.0) else "up"
    return {"link": link["id"], "latency_ms": round(max(latency, 0.0), 3), "loss_pct": round(loss, 3),
            "util": round(util, 4), "throughput_mbps": round(min(load_mbps, cap), 3),
            "capacity_mbps": cap, "status": status}


def build_snapshot(topo, paths, fault, rnd, noise, stamp):
    load = {l["id"]: 0.0 for l in topo.links}
    for fid, path in paths.items():
        for a, b in zip(path, path[1:]):
            lid = "%s-%s" % tuple(sorted((a, b), key=lambda x: int(x[1:])))
            load[lid] += FLOW_MBPS[fid]
    return {"timestamp": stamp,
            "links": [link_metrics(l, load[l["id"]], fault.get(l["id"], {}), rnd, noise)
                      for l in topo.links]}


def _avoids(path, faulted):
    hops = {frozenset(p) for p in zip(path, path[1:])}
    return not any(frozenset(l.split("-")) in hops for l in faulted)


def simulate(topo, router, scenario, seed, interval_s=1.5, duration_s=90.0, t_on=15.0,
             t_off=75.0, noise=1.0):
    """Run one trace through `router` (reset first). Returns the metrics dict."""
    rnd = random.Random(seed)
    fault = SCENARIOS[scenario]
    router.reset()
    n = int(duration_s / interval_s)
    k_on = int(math.ceil(t_on / interval_s))
    k_off = int(math.ceil(t_off / interval_s))
    paths = {}
    reroute_at = {}
    affected = set()
    for k in range(n):
        if k == k_on and fault:
            affected = {f for f in AFFECTED if paths.get(f) and not _avoids(paths[f], fault)}
        active = fault if k_on <= k < k_off else {}
        snap = build_snapshot(topo, paths, active, rnd, noise, "t%04d" % k)
        decisions = router.decide_flows(FLOWS, snap)
        paths = {fid: d["path"] if d["path"] else paths.get(fid) for fid, d in decisions.items()}
        if fault and k_on <= k < k_off:
            for fid in affected:
                if fid not in reroute_at and paths[fid] and _avoids(paths[fid], fault):
                    reroute_at[fid] = k - k_on
    # a flow that never left the faulted link counts as the whole fault duration (censored)
    censored = k_off - k_on
    times = [reroute_at.get(f, censored) for f in affected]
    return {"route_changes": router.route_changes,
            "n_affected": len(affected),
            "n_rerouted": len(reroute_at),
            "readings_to_reroute": statistics.mean(times) if times else float("nan"),
            "interval_s": interval_s}


def build_configs(margins, confirmations, weight_sets, cooldowns, constants):
    """List of configuration dicts for the four grids."""
    base = dict(weights=DEFAULT_WEIGHTS_NAME, margin=0.20, confirmations=3, cooldown=0, params=None)
    cfgs = []
    for m in margins:
        for c in confirmations:
            cfgs.append(dict(base, grid="hysteresis", label="margin %d%% conf %d" % (round(100 * m), c),
                             margin=m, confirmations=c))
    for name in weight_sets:
        cfgs.append(dict(base, grid="weights", label=name, weights=name))
    for label, params in constants:
        cfgs.append(dict(base, grid="constants", label=label, params=params))
    for cd in cooldowns:
        cfgs.append(dict(base, grid="cooldown", label="cooldown %d" % cd, cooldown=cd))
    return cfgs


def default_constants():
    return ([("P_ref %g%%" % v, {"p_ref_pct": v}) for v in (2.5, 5.0, 10.0, 20.0)]
            + [("L_ref %g ms" % v, {"l_ref_ms": v}) for v in (50.0, 100.0, 200.0)]
            + [("util square", {"util_model": "square"}), ("util M/M/1", {"util_model": "mm1"})])


def sweep_rows(topo, configs, weight_sets, scenarios, seeds, interval_s=1.5, noise=1.0,
               progress=None):
    """Run every configuration on every scenario and seed. Returns one dict per run."""
    rows = []
    for ci, cfg in enumerate(configs):
        for scenario in scenarios:
            for seed in range(seeds):
                router = make_router("adaptive", topo, weights=weight_sets[cfg["weights"]],
                                     margin=cfg["margin"], confirmations=cfg["confirmations"],
                                     cooldown=cfg["cooldown"], params=cfg["params"])
                r = simulate(topo, router, scenario, seed, interval_s=interval_s, noise=noise)
                rows.append({"grid": cfg["grid"], "label": cfg["label"], "weights": cfg["weights"],
                             "margin": cfg["margin"], "confirmations": cfg["confirmations"],
                             "cooldown": cfg["cooldown"],
                             "params": ";".join("%s=%s" % kv for kv in sorted((cfg["params"] or {}).items())),
                             "scenario": scenario, "seed": seed,
                             "route_changes": r["route_changes"], "n_affected": r["n_affected"],
                             "n_rerouted": r["n_rerouted"],
                             "readings_to_reroute": r["readings_to_reroute"],
                             "seconds_to_reroute": r["readings_to_reroute"] * interval_s})
        if progress:
            progress(ci + 1, len(configs))
    return rows


def _mean(values):
    values = [v for v in values if v == v]
    return statistics.mean(values) if values else float("nan")


def summarise(rows):
    """Mean over seeds for every (grid, label, scenario)."""
    groups = {}
    for r in rows:
        groups.setdefault((r["grid"], r["label"], r["scenario"]), []).append(r)
    out = []
    for (g, label, s), rs in groups.items():
        first = rs[0]
        aff = sum(r["n_affected"] for r in rs)
        out.append({"grid": g, "label": label, "weights": first["weights"], "margin": first["margin"],
                    "confirmations": first["confirmations"], "cooldown": first["cooldown"],
                    "params": first["params"], "scenario": s, "runs": len(rs),
                    "route_changes_mean": _mean([r["route_changes"] for r in rs]),
                    "seconds_to_reroute_mean": _mean([r["seconds_to_reroute"] for r in rs]),
                    # of the flows that were on the faulted link, the share that left it
                    "rerouted_fraction": (sum(r["n_rerouted"] for r in rs) / aff) if aff else float("nan")})
    return out


# ------------------------------------------------------------------- output
def write_csv(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        for r in rows:
            w.writerow({k: ("%.4f" % v if isinstance(v, float) else v) for k, v in r.items()})


def pick(summary, grid, label, scenario=None):
    return [r for r in summary if r["grid"] == grid and r["label"] == label
            and (scenario is None or r["scenario"] == scenario)]


def soft_mean(summary, grid, label, field):
    """Mean of `field` over the three degradation scenarios (delay, loss, bandwidth)."""
    return _mean([r[field] for s in SOFT_SCENARIOS for r in pick(summary, grid, label, s)])


def grid_values(summary, margins, confirmations):
    """(false changes, seconds to reroute, changes during faults) matrices [margin][confirmation]."""
    flaps, secs, busy = [], [], []
    for m in margins:
        frow, srow, brow = [], [], []
        for c in confirmations:
            label = "margin %d%% conf %d" % (round(100 * m), c)
            ctrl = pick(summary, "hysteresis", label, "none")
            frow.append(ctrl[0]["route_changes_mean"] if ctrl else float("nan"))
            srow.append(soft_mean(summary, "hysteresis", label, "seconds_to_reroute_mean"))
            brow.append(soft_mean(summary, "hysteresis", label, "route_changes_mean"))
        flaps.append(frow)
        secs.append(srow)
        busy.append(brow)
    return flaps, secs, busy


def plot_grid(summary, margins, confirmations, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    flaps, secs, busy = grid_values(summary, margins, confirmations)
    fig, axes = plt.subplots(1, 3, figsize=(16, 4.6), dpi=140)
    panels = ((flaps, "False route changes, no fault\n(lower = more stable)", "Reds"),
              (busy, "Route changes during delay/loss/bandwidth\n(ideal: 4 = away and back, 2 flows)", "Oranges"),
              (secs, "Seconds to reroute (never = 60 s)\n(lower = more responsive)", "Blues"))
    for ax, (data, title, cmap) in zip(axes, panels):
        im = ax.imshow(data, cmap=cmap, aspect="auto", origin="lower")
        ax.set_xticks(range(len(confirmations)))
        ax.set_xticklabels(confirmations)
        ax.set_yticks(range(len(margins)))
        ax.set_yticklabels(["%d%%" % round(100 * m) for m in margins])
        ax.set_xlabel("confirmations")
        ax.set_ylabel("margin")
        ax.set_title(title, fontsize=10)
        for i, row in enumerate(data):
            for j, v in enumerate(row):
                if v == v:
                    ax.text(j, i, "%.1f" % v, ha="center", va="center", fontsize=8)
        fig.colorbar(im, ax=ax, fraction=0.046)
        if 0.20 in margins and 3 in confirmations:
            ax.add_patch(plt.Rectangle((confirmations.index(3) - 0.5, margins.index(0.20) - 0.5), 1, 1,
                                       fill=False, edgecolor="black", linewidth=2))
    fig.suptitle("Hysteresis sensitivity, default weights (black box = default: margin 20%, 3 confirmations)")
    fig.tight_layout()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fig.savefig(path)
    plt.close(fig)


def plot_weights(summary, weight_sets, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    names = list(weight_sets)
    scen = [s for s in SCENARIOS if s != "none"]
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.2), dpi=140)
    width = 0.8 / len(names)
    for i, name in enumerate(names):
        t = [(pick(summary, "weights", name, s) or [{"seconds_to_reroute_mean": float("nan")}])[0]["seconds_to_reroute_mean"] for s in scen]
        f = [(pick(summary, "weights", name, s) or [{"rerouted_fraction": float("nan")}])[0]["rerouted_fraction"] for s in scen]
        xs = [j + i * width for j in range(len(scen))]
        axes[0].bar(xs, [0 if v != v else v for v in t], width, label=name)
        axes[1].bar(xs, [0 if v != v else v for v in f], width, label=name)
    for ax, title, ylabel in ((axes[0], "Seconds to reroute (never = 60 s)", "seconds"),
                              (axes[1], "Share of affected flows that left the faulted link", "fraction")):
        ax.set_xticks([j + 0.4 - width / 2 for j in range(len(scen))])
        ax.set_xticklabels(scen)
        ax.set_title(title, fontsize=10)
        ax.set_ylabel(ylabel)
        ax.grid(axis="y", alpha=0.3)
    axes[1].set_ylim(0, 1.05)
    axes[0].legend(fontsize=7)
    fig.suptitle("Weight sensitivity (margin 20%, 3 confirmations)")
    fig.tight_layout()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fig.savefig(path)
    plt.close(fig)


def plot_constants_cooldown(summary, constants, cooldowns, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.2), dpi=140)
    panels = ((axes[0], "grid", "constants", [l for l, _ in constants], "Reference constants"),
              (axes[1], "grid", "cooldown", ["cooldown %d" % c for c in cooldowns],
               "Cooldown after a switch (readings of 1.5 s)"))
    for ax, _, grid, labels, title in panels:
        chg = [soft_mean(summary, grid, l, "route_changes_mean") for l in labels]
        sec = [soft_mean(summary, grid, l, "seconds_to_reroute_mean") for l in labels]
        ax.bar(range(len(labels)), chg, color="#e08a3c", label="route changes (bars)")
        ax.set_ylabel("route changes, delay/loss/bandwidth")
        ax.set_xticks(range(len(labels)))
        ax.set_xticklabels([l.replace("cooldown ", "") if grid == "cooldown" else l for l in labels],
                           rotation=30 if grid == "constants" else 0, ha="right" if grid == "constants" else "center")
        ax2 = ax.twinx()
        ax2.plot(range(len(labels)), sec, "o-", color="#1f5fa8", label="seconds to reroute (line)")
        ax2.set_ylabel("seconds to reroute")
        ax.set_title(title, fontsize=10)
        ax.grid(axis="y", alpha=0.3)
    fig.suptitle("Sensitivity of the cost constants and the cooldown (margin 20%, 3 confirmations)")
    fig.tight_layout()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fig.savefig(path)
    plt.close(fig)


def tables_markdown(summary, margins, confirmations, weight_sets, constants, cooldowns, seeds,
                    interval_s):
    """The tables of the report, as markdown."""
    flaps, secs, busy = grid_values(summary, margins, confirmations)
    out = ["Synthetic trace model, %d seeds per cell, %.1f s per reading, flow rate %g Mbit/s each."
           % (seeds, interval_s, FLOW_MBPS["F1"]), ""]

    def matrix(title, data):
        lines = ["**%s**" % title, "", "| margin \\ confirmations | " + " | ".join(str(c) for c in confirmations) + " |",
                 "|---|" + "---|" * len(confirmations)]
        for m, row in zip(margins, data):
            lines.append("| %d%% | %s |" % (round(100 * m), " | ".join("%.1f" % v for v in row)))
        return lines + [""]
    out += matrix("False route changes in a 90 s run with no fault (3 flows)", flaps)
    out += matrix("Route changes during the delay, loss and bandwidth scenarios (ideal 4)", busy)
    out += matrix("Seconds to reroute, mean of delay, loss, bandwidth (never = 60 s)", secs)

    def table(grid, labels, title):
        lines = ["**%s**" % title, "",
                 "| Setting | Route changes (none) | Changes (delay / loss / bandwidth) | Seconds to reroute (delay / loss / bandwidth) | Rerouted (delay / loss / bandwidth) |",
                 "|---|---|---|---|---|"]
        for l in labels:
            none = pick(summary, grid, l, "none")
            lines.append("| %s | %.1f | %s | %s | %s |" % (
                l, none[0]["route_changes_mean"] if none else float("nan"),
                " / ".join("%.1f" % pick(summary, grid, l, s)[0]["route_changes_mean"] for s in SOFT_SCENARIOS),
                " / ".join("%.1f" % pick(summary, grid, l, s)[0]["seconds_to_reroute_mean"] for s in SOFT_SCENARIOS),
                " / ".join("%.0f%%" % (100 * pick(summary, grid, l, s)[0]["rerouted_fraction"]) for s in SOFT_SCENARIOS)))
        return lines + [""]
    out += table("weights", list(weight_sets), "Weights (margin 20%, 3 confirmations)")
    out += table("constants", [l for l, _ in constants], "Cost-model reference constants (default weights)")
    out += table("cooldown", ["cooldown %d" % c for c in cooldowns], "Cooldown")
    fail = []
    for s in ("link_fail", "multi_fail"):
        r = pick(summary, "hysteresis", "margin 20% conf 3", s)
        if r:
            fail.append("%s: %.1f s to reroute, %.0f%% of affected flows rerouted" % (
                s, r[0]["seconds_to_reroute_mean"], 100 * r[0]["rerouted_fraction"]))
    out.append("Link failures at the default setting (independent of margin and confirmations): "
               + "; ".join(fail))
    return "\n".join(out) + "\n"


def run(out_dir=DEFAULT_OUT, quick=False, seeds=None, interval_s=1.5, plot=True, verbose=False):
    topo = load_topology("isp11")
    margins = [0.0, 0.20, 0.40] if quick else MARGINS
    confirmations = [1, 3, 5] if quick else CONFIRMATIONS
    seeds = seeds or (2 if quick else 10)
    weight_sets = {k: WEIGHT_SETS[k] for k in list(WEIGHT_SETS)[:3]} if quick else WEIGHT_SETS
    cooldowns = [0, 6] if quick else [0, 3, 6, 10, 20]
    constants = default_constants()[:3] if quick else default_constants()
    configs = build_configs(margins, confirmations, weight_sets, cooldowns, constants)
    t0 = time.time()

    def progress(i, n):
        if verbose and (i % 10 == 0 or i == n):
            print("  config %d/%d (%.0f s)" % (i, n, time.time() - t0), file=sys.stderr)
    rows = sweep_rows(topo, configs, weight_sets, list(SCENARIOS), seeds, interval_s, progress=progress)
    summary = summarise(rows)
    write_csv(os.path.join(out_dir, "data", "sweep_runs.csv"), rows)
    write_csv(os.path.join(out_dir, "data", "sweep_summary.csv"), summary)
    text = tables_markdown(summary, margins, confirmations, weight_sets, constants, cooldowns,
                           seeds, interval_s)
    with open(os.path.join(out_dir, "data", "sweep_tables.md"), "w", encoding="utf-8") as f:
        f.write(text)
    if plot:
        plot_grid(summary, margins, confirmations,
                  os.path.join(out_dir, "figures", "sweep_margin_confirmations.png"))
        plot_weights(summary, weight_sets, os.path.join(out_dir, "figures", "sweep_weights.png"))
        plot_constants_cooldown(summary, constants, cooldowns,
                                os.path.join(out_dir, "figures", "sweep_constants_cooldown.png"))
    return {"rows": rows, "summary": summary, "margins": margins, "confirmations": confirmations,
            "tables": text}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Offline sensitivity sweep of the adaptive router")
    ap.add_argument("--out-dir", default=DEFAULT_OUT, help="default: docs/report")
    ap.add_argument("--quick", action="store_true", help="small grids, 2 seeds")
    ap.add_argument("--seeds", type=int, help="seeds per configuration (default 10, quick 2)")
    ap.add_argument("--interval", type=float, default=1.5, help="seconds per reading (default 1.5)")
    ap.add_argument("--flow-mbps", type=float, help="offered load per flow (default 3)")
    ap.add_argument("--no-plot", action="store_true")
    args = ap.parse_args(argv)
    if args.flow_mbps:
        FLOW_MBPS.update(dict.fromkeys(FLOW_MBPS, args.flow_mbps))
    result = run(args.out_dir, args.quick, args.seeds, args.interval, plot=not args.no_plot, verbose=True)
    print(result["tables"])
    print("wrote CSV, tables and figures under %s" % args.out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
