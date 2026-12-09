# results/

Written by the tools, not by hand:

* `dry_run.csv`: H6 dry run (`--preset dry`).
* `results.csv`: the full study (schema in `../PROTOCOL.md`).
* `raw/`: per-run `run<id>_series.csv` (per-second throughput), `_ping.csv` (every ping), `_times.json` (t0, event, clear).
* `failures.log`: runs that failed and were retried.
* `summary.csv`, `tests.csv`, `summary.md`, `summary.tex`: `python3 experiments/stats.py`.
* `figures/*.png`: `python3 experiments/plots.py` (200 dpi).

This folder contains **no results yet**: they come from the VM. `dashboard/sample_results.csv` is made-up demo data and must not be used in the report.
