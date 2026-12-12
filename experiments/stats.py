#!/usr/bin/env python3
"""Statistics of the experiment results.  OWNER: M5

    python3 experiments/stats.py                       # results.csv -> summary.csv, tests.csv, summary.md, summary.tex
    python3 experiments/stats.py --csv other.csv --out some/dir

Per scenario, router and metric: n, mean, standard deviation (sample, n-1), 95 percent confidence
interval of the mean (t distribution). For every router against each baseline (ospf_static and
hopcount): Welch's t-test, the Mann-Whitney U test, Cohen's d (pooled standard deviation) and
the difference of the means. Holm's correction is applied to the Welch p-values within each metric
and baseline over all scenario x router comparisons (the study makes many comparisons; with 5 repeats
a raw p below 0.05 alone is weak evidence). Jain's fairness index of the three flows is already a column
of each run (computed in experiments/metrics.py).

t_critical() and the confidence interval need no scipy (the dashboard imports them); the tests need scipy.
"""
import argparse
import csv
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from experiments.metrics import METRIC_COLUMNS                            # noqa: E402

BASELINES = ["ospf_static", "hopcount"]
ROUTER_ORDER = ["hopcount", "ospf_static", "latency_only", "adaptive"]
SCENARIO_ORDER = ["delay", "loss", "bandwidth", "link_fail", "multi_fail"]
LOWER_IS_BETTER = {"recovery_time_s": True, "packets_lost": True, "avg_latency_ms": True,
                   "p95_latency_ms": True, "throughput_mbps": False, "fairness_jain": False,
                   "route_changes": True}

# two-sided 95 percent critical values of Student's t (df 1..30, then 40, 60, 120)
_T95 = [12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160,
        2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086, 2.080, 2.074, 2.069, 2.064, 2.060, 2.056,
        2.052, 2.048, 2.045, 2.042]
_T95_TAIL = [(40, 2.021), (60, 2.000), (120, 1.980)]


def t_critical(df):
    """Two-sided 95 percent critical value of t with df degrees of freedom (df >= 1)."""
    if df < 1:
        raise ValueError("df must be at least 1")
    if df <= 30:
        return _T95[int(df) - 1]
    prev_df, prev = 30, _T95[-1]
    for d, v in _T95_TAIL:
        if df <= d:                                         # linear in 1/df between table points
            w = (1 / prev_df - 1 / df) / (1 / prev_df - 1 / d)
            return prev + (v - prev) * w
        prev_df, prev = d, v
    return 1.960 + (1.980 - 1.960) * (120 / df)


def mean_sd(values):
    n = len(values)
    m = sum(values) / n
    sd = math.sqrt(sum((v - m) ** 2 for v in values) / (n - 1)) if n > 1 else 0.0
    return m, sd


def ci95(values):
    """(mean, sd, low, high) of a sample; n = 1 gives an interval of zero width (and a warning in the report)."""
    n = len(values)
    m, sd = mean_sd(values)
    if n < 2:
        return m, sd, m, m
    h = t_critical(n - 1) * sd / math.sqrt(n)
    return m, sd, m - h, m + h


def cohens_d(a, b):
    """(mean(a) - mean(b)) / pooled sd; None if both samples have no spread or are too small."""
    if len(a) < 2 or len(b) < 2:
        return None
    ma, sa = mean_sd(a)
    mb, sb = mean_sd(b)
    pooled = math.sqrt(((len(a) - 1) * sa ** 2 + (len(b) - 1) * sb ** 2) / (len(a) + len(b) - 2))
    return None if pooled == 0 else (ma - mb) / pooled


def welch_p(a, b):
    """Two-sided Welch t-test p-value, or None if undefined (n < 2 or no variance in both)."""
    from scipy import stats
    if len(a) < 2 or len(b) < 2:
        return None
    if mean_sd(a)[1] == 0 and mean_sd(b)[1] == 0:
        return None
    return float(stats.ttest_ind(a, b, equal_var=False).pvalue)


def mannwhitney_p(a, b):
    from scipy import stats
    if len(a) < 2 or len(b) < 2 or len(set(a) | set(b)) < 2:
        return None
    return float(stats.mannwhitneyu(a, b, alternative="two-sided").pvalue)


def holm(pvalues):
    """Holm-Bonferroni adjusted p-values; None entries stay None and do not count."""
    idx = sorted((p, i) for i, p in enumerate(pvalues) if p is not None)
    m = len(idx)
    out, running = list(pvalues), 0.0
    for rank, (p, i) in enumerate(idx):
        running = max(running, min(1.0, (m - rank) * p))
        out[i] = running
    return out


# ------------------------------------------------------------------ data
def read_results(path):
    """CSV -> list of dict rows with numeric metrics (empty cell -> None)."""
    rows = []
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            for c in METRIC_COLUMNS + ["repeat", "recovered", "run_id"]:
                v = r.get(c)
                r[c] = None if v in (None, "") else float(v)
            rows.append(r)
    return rows


def group(rows):
    """{(scenario, router): {metric: [values]}} (missing values are left out)."""
    g = {}
    for r in rows:
        d = g.setdefault((r["scenario"], r["router"]), {m: [] for m in METRIC_COLUMNS + ["recovered"]})
        for m in METRIC_COLUMNS + ["recovered"]:
            if r.get(m) is not None:
                d[m].append(r[m])
    return g


def summarise(rows):
    """List of summary rows: scenario, router, metric, n, mean, sd, ci_low, ci_high, censored."""
    g, out = group(rows), []
    for scenario in _ordered({k[0] for k in g}, SCENARIO_ORDER):
        for router in _ordered({k[1] for k in g if k[0] == scenario}, ROUTER_ORDER):
            d = g[(scenario, router)]
            for m in METRIC_COLUMNS:
                vals = d[m]
                if not vals:
                    continue
                mean, sd, lo, hi = ci95(vals)
                cens = (len(d["recovered"]) - int(sum(d["recovered"]))) if m == "recovery_time_s" else ""
                out.append(dict(scenario=scenario, router=router, metric=m, n=len(vals), mean=mean, sd=sd,
                                ci_low=lo, ci_high=hi, censored=cens))
    return out


def tests(rows):
    """Comparison rows of every router against each baseline (the router itself is skipped)."""
    g, out = group(rows), []
    for scenario in _ordered({k[0] for k in g}, SCENARIO_ORDER):
        for router in _ordered({k[1] for k in g if k[0] == scenario}, ROUTER_ORDER):
            for base in BASELINES:
                if router == base or (scenario, base) not in g:
                    continue
                for m in METRIC_COLUMNS:
                    a, b = g[(scenario, router)][m], g[(scenario, base)][m]
                    if not a or not b:
                        continue
                    diff = sum(a) / len(a) - sum(b) / len(b)
                    out.append(dict(scenario=scenario, router=router, baseline=base, metric=m, n=len(a), n_base=len(b),
                                    mean=sum(a) / len(a), mean_base=sum(b) / len(b), diff=diff,
                                    cohens_d=cohens_d(a, b), p_welch=welch_p(a, b), p_mannwhitney=mannwhitney_p(a, b),
                                    better=_better(m, diff)))
    for base in BASELINES:                                   # Holm within (metric, baseline)
        for m in METRIC_COLUMNS:
            idx = [i for i, t in enumerate(out) if t["baseline"] == base and t["metric"] == m]
            adj = holm([out[i]["p_welch"] for i in idx])
            for i, p in zip(idx, adj):
                out[i]["p_welch_holm"] = p
    return out


LOWER_IS_BETTER["ping_recovery_s"] = True


def _better(metric, diff):
    if diff == 0:
        return "same"
    return "router" if (diff < 0) == LOWER_IS_BETTER[metric] else "baseline"


def _ordered(items, order):
    return [x for x in order if x in items] + sorted(i for i in items if i not in order)


# ------------------------------------------------------------------ output
def _num(v, digits=2):
    if v is None or v == "":
        return "-"
    return ("%." + str(digits) + "f") % v if isinstance(v, float) else str(v)


def write_csv(path, rows, columns):
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({c: ("" if r.get(c) is None else r.get(c)) for c in columns})


SUMMARY_COLUMNS = ["scenario", "router", "metric", "n", "mean", "sd", "ci_low", "ci_high", "censored"]
TEST_COLUMNS = ["scenario", "router", "baseline", "metric", "n", "n_base", "mean", "mean_base", "diff",
                "cohens_d", "p_welch", "p_welch_holm", "p_mannwhitney", "better"]


def markdown(summary, test_rows, metrics=("recovery_time_s", "avg_latency_ms", "throughput_mbps")):
    """One table per metric: mean +- sd [95% CI] for each router and scenario; p-values vs the baselines."""
    lines = []
    for m in metrics:
        lines += ["### %s" % m, "", "| scenario | router | n | mean | sd | 95%% CI | p vs ospf_static (Holm) | p vs hopcount (Holm) |",
                  "|---|---|---|---|---|---|---|---|"]
        for s in summary:
            if s["metric"] != m:
                continue
            ps = []
            for base in BASELINES:
                t = next((t for t in test_rows if t["scenario"] == s["scenario"] and t["router"] == s["router"]
                          and t["baseline"] == base and t["metric"] == m), None)
                ps.append("-" if t is None or t.get("p_welch_holm") is None else
                          ("%.3f" % t["p_welch_holm"] if t["p_welch_holm"] >= 0.001 else "<0.001"))
            cens = " (%d censored)" % s["censored"] if s["censored"] not in ("", 0) else ""
            lines.append("| %s | %s | %d | %s | %s | [%s, %s]%s | %s | %s |" % (
                s["scenario"], s["router"], s["n"], _num(s["mean"]), _num(s["sd"]), _num(s["ci_low"]),
                _num(s["ci_high"]), cens, ps[0], ps[1]))
        lines.append("")
    return "\n".join(lines)


def latex(summary, metric="recovery_time_s"):
    rows = [s for s in summary if s["metric"] == metric]
    out = ["\\begin{tabular}{llrrrr}", "\\hline", "scenario & router & n & mean & sd & 95\\% CI \\\\", "\\hline"]
    for s in rows:
        out.append("%s & %s & %d & %s & %s & [%s, %s] \\\\" % (
            s["scenario"].replace("_", "\\_"), s["router"].replace("_", "\\_"), s["n"], _num(s["mean"]),
            _num(s["sd"]), _num(s["ci_low"]), _num(s["ci_high"])))
    out += ["\\hline", "\\end{tabular}"]
    return "\n".join(out) + "\n"


def run(csv_path, out_dir):
    rows = read_results(csv_path)
    if not rows:
        raise SystemExit("%s has no rows" % csv_path)
    summary, test_rows = summarise(rows), tests(rows)
    os.makedirs(out_dir, exist_ok=True)
    write_csv(os.path.join(out_dir, "summary.csv"), summary, SUMMARY_COLUMNS)
    write_csv(os.path.join(out_dir, "tests.csv"), test_rows, TEST_COLUMNS)
    with open(os.path.join(out_dir, "summary.md"), "w") as fh:
        fh.write(markdown(summary, test_rows, METRIC_COLUMNS))
    with open(os.path.join(out_dir, "summary.tex"), "w") as fh:
        fh.write(latex(summary))
    return summary, test_rows


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=os.path.join(ROOT, "experiments", "results", "results.csv"))
    ap.add_argument("--out", default=None, help="output folder (default: next to the CSV)")
    args = ap.parse_args(argv)
    summary, test_rows = run(args.csv, args.out or os.path.dirname(os.path.abspath(args.csv)))
    print("%d summary rows, %d comparisons written" % (len(summary), len(test_rows)))


if __name__ == "__main__":
    main()
