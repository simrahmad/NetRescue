"""NetRescue dashboard backend (Flask, port 5000).  OWNER: M4

The browser asks THIS server; this server gets data from one source (dashboard/sources.py):

    python dashboard/app.py                      # mock data (default): needs nothing else
    USE_MOCK=replay python dashboard/app.py      # replay of a recorded, SIMULATED run: demo without Mininet
    USE_MOCK=0 python dashboard/app.py           # live controller (CONTROLLER_URL, default http://localhost:8080)

Routes:  /  /comparison  /api/topology /api/metrics /api/current_route /api/events
         GET|POST /api/mode  /api/source  /api/results
Every data route answers 502 {"error": ...} when the source cannot deliver; the page shows it.
"""
import csv
import os
import sys
from pathlib import Path

from flask import Flask, jsonify, render_template, request

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dashboard import sources                                      # noqa: E402
from experiments import stats                                      # noqa: E402  (pure functions, no scipy needed)

RESULTS_DIR = ROOT / "experiments" / "results"
SAMPLE_RESULTS = Path(__file__).resolve().parent / "sample_results.csv"
DATA_ENDPOINTS = ("topology", "metrics", "current_route", "events")
METRIC_FIELDS = ("recovery_time_s", "packets_lost", "p95_latency_ms", "avg_latency_ms", "throughput_mbps",
                 "fairness_jain", "route_changes")
ROUTER_ORDER = ("hopcount", "ospf_static", "latency_only", "adaptive")
SCENARIO_ORDER = ("delay", "loss", "bandwidth", "link_fail", "multi_fail")
# real results, in the order the dashboard prefers them. summary.csv, tests.csv and the like are never read.
RESULT_FILES = (("results.csv", "full"), ("dry_run.csv", "dry"))


def read_results(results_dir=RESULTS_DIR, sample_file=SAMPLE_RESULTS):
    """Return (rows, kind) with kind "full", "dry" or "sample". The two real files are never mixed."""
    for name, kind in RESULT_FILES:
        path = Path(results_dir) / name
        if path.is_file() and path.stat().st_size > 0:
            return _read_csv(path), kind
    return _read_csv(sample_file), "sample"


def _read_csv(path):
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:                                           # week-1 files used `mode` and the name "baseline"
        if "router" not in r and "mode" in r:
            r["router"] = sources.ALIASES.get(r["mode"], r["mode"])
    return rows


def summarize(rows):
    """[{scenario, router, n, censored, <metric>: {mean, sd, ci_low, ci_high, n}}] for every group present."""
    groups = {}
    for r in rows:
        if r.get("scenario") and r.get("router"):
            groups.setdefault((r["scenario"], r["router"]), []).append(r)
    out = []
    for scenario, router in sorted(groups, key=lambda k: (_rank(k[0], SCENARIO_ORDER), _rank(k[1], ROUTER_ORDER))):
        items = groups[(scenario, router)]
        entry = {"scenario": scenario, "router": router, "n": len(items), "censored": None}
        for field in METRIC_FIELDS:
            values = []
            for item in items:
                try:
                    v = item[field]
                    values.append(float(v)) if v not in (None, "") else None
                except (KeyError, TypeError, ValueError):
                    pass                                      # empty or broken cell
            if values:
                mean, sd, lo, hi = stats.ci95(values)
                entry[field] = {"mean": round(mean, 3), "sd": round(sd, 3), "ci_low": round(lo, 3),
                                "ci_high": round(hi, 3), "n": len(values)}
            else:
                entry[field] = {"mean": None, "sd": None, "ci_low": None, "ci_high": None, "n": 0}
        if any("recovered" in i for i in items):
            entry["censored"] = sum(1 for i in items if i.get("recovered") in ("0", 0, "0.0"))
        out.append(entry)
    return out


def _rank(value, order):
    return order.index(value) if value in order else len(order)


def create_app(source=None, results_dir=RESULTS_DIR, sample_file=SAMPLE_RESULTS):
    app = Flask(__name__)
    if source is None:
        source = sources.make_source(os.environ.get("USE_MOCK", "1"), ROOT,
                                     os.environ.get("CONTROLLER_URL", "http://localhost:8080"),
                                     jitter=os.environ.get("MOCK_JITTER", "1") == "1")
    app.config["SOURCE"] = source

    def err(message, code=502):
        return jsonify({"error": str(message)}), code

    @app.route("/")
    def index():
        return render_template("index.html", source=source)

    @app.route("/comparison")
    def comparison():
        return render_template("comparison.html")

    @app.route("/api/source")
    def api_source():
        info = {"kind": source.kind, "label": source.label, "simulated": source.simulated,
                "modes": list(sources.MODES)}
        if source.kind == "replay":
            info.update(source.position(), note=source.note)
        return jsonify(info)

    @app.route("/api/mode", methods=["GET", "POST"])
    def api_mode():
        try:
            if request.method == "GET":
                return jsonify(source.get_mode())
            body = request.get_json(silent=True)
            if not isinstance(body, dict) or not isinstance(body.get("mode"), str):
                return err('body must be {"mode": "<router>"}', 400)
            return jsonify(source.set_mode(body["mode"], body.get("params")))
        except sources.SourceError as exc:
            text = str(exc)
            return err(text, 400 if text.startswith("unknown router") else 502)

    @app.route("/api/results")
    def api_results():
        try:
            rows, kind = read_results(results_dir, sample_file)
        except (OSError, csv.Error, UnicodeDecodeError) as exc:
            return err("cannot read results: %s" % exc, 500)
        return jsonify({"kind": kind, "sample": kind == "sample", "runs": len(rows), "summary": summarize(rows)})

    @app.route("/api/<name>")
    def api(name):
        if name not in DATA_ENDPOINTS:
            return err("unknown endpoint", 404)
        try:
            return jsonify(getattr(source, name)())
        except sources.SourceError as exc:
            return err(exc)

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000, debug=False)
