"""Complexity benchmark of shortest_path and decide().  OWNER: Zainab Fatima

    python -m routing.bench                 # full run: 10..1000 nodes, writes CSV, table, figure
    python -m routing.bench --quick         # small and fast (used by the tests)

Measures
  1. shortest_path on random connected sparse graphs (average degree 6) of 10 to 1,000
     nodes, from node 0 to the node farthest from it (the worst case for the early exit).
     The log-log slope is fitted with least squares; for O(E log V) with E proportional to V
     the expected slope is a little above 1. A second fit of time against E*log2(V) is reported.
  2. The time of one decide() round for the three test flows on isp11, for each router.

Output (default docs/report/): data/bench_shortest_path.csv, data/bench_decide.csv,
data/bench_summary.md (tables for the report), figures/bench_shortest_path.png.
Timings depend on the machine: RUN IT ON THE VM / the machine whose numbers you quote,
and state the CPU and Python version (the summary file records them).
"""
import argparse
import csv
import math
import os
import platform
import random
import statistics
import sys
import time

if __package__ in (None, ""):                       # allow: python routing/bench.py
    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from routing.dijkstra import INF, shortest_path, single_source          # noqa: E402
from routing.routers import ROUTER_NAMES, make_router                   # noqa: E402
from routing.topo import load_topology                                  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_OUT = os.path.join(ROOT, "docs", "report")


# ------------------------------------------------------------------ graphs
def random_graph(n, avg_degree=6, seed=0):
    """Connected random graph on s0..s(n-1): a random spanning tree plus random extra edges.

    Returns ({node: {neighbor: cost}}, edge_count). Costs are uniform in (0.01, 1).
    """
    rnd = random.Random(seed)
    nodes = ["s%d" % i for i in range(n)]
    g = {v: {} for v in nodes}
    edges = 0

    def add(a, b):
        nonlocal edges
        if a != b and b not in g[a]:
            w = rnd.uniform(0.01, 1.0)
            g[a][b] = g[b][a] = w
            edges += 1
    for i in range(1, n):
        add(nodes[i], nodes[rnd.randrange(i)])                      # spanning tree: connected
    target = min(n * avg_degree // 2, n * (n - 1) // 2)
    while edges < target:
        add(nodes[rnd.randrange(n)], nodes[rnd.randrange(n)])
    return g, edges


def farthest_node(g, src="s0"):
    dist, _ = single_source(g, src)
    return max(dist, key=lambda v: (dist[v], v))


# ------------------------------------------------------------------ timing
def time_call(fn, min_total_s=0.05, repeats=5):
    """Median and minimum seconds per call: `repeats` batches, each batch long enough to time."""
    number = 1
    while True:
        t0 = time.perf_counter()
        for _ in range(number):
            fn()
        if time.perf_counter() - t0 >= min_total_s / 5 or number >= 1 << 20:
            break
        number *= 2
    samples = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        for _ in range(number):
            fn()
        samples.append((time.perf_counter() - t0) / number)
    return statistics.median(samples), min(samples)


def fit_loglog(xs, ys):
    """Least-squares line through (log x, log y). Returns (slope, intercept, r_squared)."""
    lx, ly = [math.log(x) for x in xs], [math.log(y) for y in ys]
    n = len(lx)
    mx, my = sum(lx) / n, sum(ly) / n
    sxx = sum((a - mx) ** 2 for a in lx)
    sxy = sum((a - mx) * (b - my) for a, b in zip(lx, ly))
    slope = sxy / sxx
    intercept = my - slope * mx
    ss_res = sum((b - (intercept + slope * a)) ** 2 for a, b in zip(lx, ly))
    ss_tot = sum((b - my) ** 2 for b in ly)
    return slope, intercept, 1.0 - ss_res / ss_tot if ss_tot else 1.0


def fit_through_origin(xs, ys):
    """Least-squares y = c * x. Returns (c, r_squared)."""
    c = sum(x * y for x, y in zip(xs, ys)) / sum(x * x for x in xs)
    my = sum(ys) / len(ys)
    ss_res = sum((y - c * x) ** 2 for x, y in zip(xs, ys))
    ss_tot = sum((y - my) ** 2 for y in ys)
    return c, 1.0 - ss_res / ss_tot if ss_tot else 1.0


def default_sizes(quick=False):
    if quick:
        return [10, 30, 100, 300]
    return sorted({int(round(10 ** (1 + 2 * i / 12))) for i in range(13)})     # 10 .. 1000


def bench_shortest_path(sizes, avg_degree=6, graphs_per_size=3, min_total_s=0.05, repeats=5):
    rows = []
    for n in sizes:
        meds, mins, edges = [], [], []
        for k in range(graphs_per_size):
            g, e = random_graph(n, avg_degree, seed=1000 * n + k)
            dst = farthest_node(g)
            med, best = time_call(lambda: shortest_path(g, "s0", dst), min_total_s, repeats)
            meds.append(med)
            mins.append(best)
            edges.append(e)
        rows.append({"nodes": n, "edges": int(statistics.mean(edges)),
                     "median_us": 1e6 * statistics.median(meds),
                     "min_us": 1e6 * min(mins)})
    return rows


# ------------------------------------------------------------ decide() timing
FLOWS = {"F1": ("s1", "s11"), "F2": ("s3", "s10"), "F3": ("s2", "s8")}


def healthy_snapshot(topo):
    return {"timestamp": "2026-12-09T10:00:00Z", "links": [
        {"link": l["id"], "latency_ms": 2.0 * l["delay_ms"], "loss_pct": 0.0, "util": 0.2,
         "throughput_mbps": 0.2 * l["bw_mbps"], "capacity_mbps": l["bw_mbps"], "status": "up"}
        for l in topo.links]}


def bench_decide(min_total_s=0.05, repeats=5):
    """Time of one round (3 flows) per router on isp11. Returns rows."""
    topo = load_topology("isp11")
    snap = healthy_snapshot(topo)
    rows = []
    for name in ROUTER_NAMES:
        router = make_router(name, topo)
        router.decide_flows(FLOWS, snap)                       # warm-up / first path
        med, best = time_call(lambda: router.decide_flows(FLOWS, snap), min_total_s, repeats)
        rows.append({"router": name, "flows": len(FLOWS),
                     "round_median_ms": 1e3 * med, "round_min_ms": 1e3 * best,
                     "per_flow_median_ms": 1e3 * med / len(FLOWS)})
    return rows


# -------------------------------------------------------------------- output
def write_csv(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        for r in rows:
            w.writerow({k: ("%.4f" % v if isinstance(v, float) else v) for k, v in r.items()})


def cpu_name():
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def summary_markdown(sp_rows, decide_rows, slope, r2_slope, c_elogv, r2_elogv):
    lines = ["Benchmark machine: %s, Python %s, %s" % (cpu_name(), platform.python_version(),
                                                      platform.system()), "",
             "### shortest_path runtime (random connected graphs, average degree 6)", "",
             "| Nodes V | Edges E | Median time (us) | Min time (us) |", "|---|---|---|---|"]
    for r in sp_rows:
        lines.append("| %d | %d | %.1f | %.1f |" % (r["nodes"], r["edges"], r["median_us"], r["min_us"]))
    lines += ["", "Log-log fit over V = %d..%d: **slope %.2f** (R^2 = %.4f). "
              "Fit of time = c * E * log2(V): c = %.3f us (R^2 = %.4f)." % (
                  sp_rows[0]["nodes"], sp_rows[-1]["nodes"], slope, r2_slope, c_elogv, r2_elogv),
              "", "### decide() on isp11, three flows per round", "",
              "| Router | One round, 3 flows (ms, median) | Per flow (ms) |", "|---|---|---|"]
    for r in decide_rows:
        lines.append("| %s | %.3f | %.3f |" % (r["router"], r["round_median_ms"], r["per_flow_median_ms"]))
    return "\n".join(lines) + "\n"


def plot_shortest_path(sp_rows, slope, intercept, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    xs = [r["nodes"] for r in sp_rows]
    ys = [r["median_us"] for r in sp_rows]
    fig, ax = plt.subplots(figsize=(6, 4), dpi=150)
    ax.loglog(xs, ys, "o", color="#1f5fa8", label="measured (median)")
    fit = [math.exp(intercept) * x ** slope for x in xs]
    ax.loglog(xs, fit, "-", color="#c0392b", label="fit: slope %.2f" % slope)
    ref = [ys[0] * (x / xs[0]) for x in xs]
    ax.loglog(xs, ref, "--", color="gray", linewidth=1, label="slope 1 (linear)")
    ax.set_xlabel("nodes V (average degree 6, so E = 3V)")
    ax.set_ylabel("time per shortest_path call (microseconds)")
    ax.set_title("Dijkstra runtime, 10 to 1,000 nodes")
    ax.grid(True, which="both", alpha=0.3)
    ax.legend()
    fig.tight_layout()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fig.savefig(path)
    plt.close(fig)


def run(out_dir=DEFAULT_OUT, quick=False, plot=True):
    sizes = default_sizes(quick)
    kw = dict(min_total_s=0.01, repeats=3) if quick else {}
    sp_rows = bench_shortest_path(sizes, graphs_per_size=2 if quick else 3, **kw)
    decide_rows = bench_decide(**kw)
    slope, intercept, r2 = fit_loglog([r["nodes"] for r in sp_rows], [r["median_us"] for r in sp_rows])
    c, r2c = fit_through_origin([r["edges"] * math.log2(r["nodes"]) for r in sp_rows],
                                [r["median_us"] for r in sp_rows])
    write_csv(os.path.join(out_dir, "data", "bench_shortest_path.csv"), sp_rows)
    write_csv(os.path.join(out_dir, "data", "bench_decide.csv"), decide_rows)
    text = summary_markdown(sp_rows, decide_rows, slope, r2, c, r2c)
    os.makedirs(os.path.join(out_dir, "data"), exist_ok=True)
    with open(os.path.join(out_dir, "data", "bench_summary.md"), "w", encoding="utf-8") as f:
        f.write(text)
    if plot:
        plot_shortest_path(sp_rows, slope, intercept,
                           os.path.join(out_dir, "figures", "bench_shortest_path.png"))
    return {"slope": slope, "r2": r2, "c_elogv": c, "r2_elogv": r2c, "summary": text,
            "shortest_path": sp_rows, "decide": decide_rows}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Dijkstra complexity benchmark")
    ap.add_argument("--out-dir", default=DEFAULT_OUT, help="default: docs/report")
    ap.add_argument("--quick", action="store_true", help="small and fast")
    ap.add_argument("--no-plot", action="store_true")
    args = ap.parse_args(argv)
    result = run(args.out_dir, args.quick, plot=not args.no_plot)
    print(result["summary"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
