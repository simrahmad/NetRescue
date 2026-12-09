#!/usr/bin/env python3
"""Automated experiment runner.  OWNER: M5

On the VM, with the network (make topo), the controller (make adaptive) and the monitor
(make monitor) already running:

    sudo -E venv/bin/python experiments/run_experiment.py --preset dry     # 1 repeat x 4 routers x 1 scenario
    sudo -E venv/bin/python experiments/run_experiment.py                  # 4 routers x 5 scenarios x 5 repeats
    sudo -E venv/bin/python experiments/run_experiment.py --repeats 10     # extend: only the missing runs run

Re-running the same command continues where it stopped: rows already in the CSV are skipped. The
order of the runs is a seeded shuffle of ALL (scenario, router, repeat) combinations, so the order
is random (no time-of-day bias, no router always first) but identical on every invocation.
One CSV row is written (and flushed to disk) as soon as a run ends, so a crash loses one run.
The protocol (timeline, metrics, recovery time) is in experiments/PROTOCOL.md.
"""
import argparse
import csv
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from controller.flow_install import ISP11_FLOWS, parse_flows              # noqa: E402
from experiments import metrics                                           # noqa: E402
from experiments.metrics import RESULT_COLUMNS                            # noqa: E402
from experiments.traffic import TrafficRun                                # noqa: E402
from topology.loader import load_topology                                 # noqa: E402

SCRIPTS = os.path.join(ROOT, "topology", "scenarios")
# scenario -> (script, arguments that apply it, arguments that clear it)
SCENARIOS = {
    "delay":      ("delay.sh", ["add", "100ms"], ["clear"]),
    "loss":       ("loss.sh", ["add", "5%"], ["clear"]),
    "bandwidth":  ("bandwidth.sh", ["add", "2mbit"], ["clear"]),
    "link_fail":  ("link_fail.sh", ["down"], ["up"]),
    "multi_fail": ("multi_fail.sh", ["down"], ["up"]),
}
ROUTERS = ["hopcount", "ospf_static", "latency_only", "adaptive"]
REPEATS = 5
DRY_SCENARIO = "link_fail"
SEED = 2026

DEFAULTS = dict(duration_s=90, event_s=15, clear_s=75, settle_s=10, api="http://127.0.0.1:8080",
                background=None, retries=1)
_EVENT = re.compile(r"^EVENT\s+([0-9]+(?:\.[0-9]+)?)\s+(\S+)", re.M)


class RunFailed(Exception):
    """A run produced no valid row (broken network, missing logs...). It is retried, then logged."""


# ------------------------------------------------------------------ plan and CSV
def run_plan(scenarios, routers, repeats):
    """All runs in canonical order: [(run_id, scenario, router, repeat)]."""
    return [(canonical_id(scenarios, routers, s, r, k), s, r, k)
            for s in scenarios for r in routers for k in range(1, repeats + 1)]


def canonical_id(scenarios, routers, scenario, router, repeat):
    """Stable id: scenario number x 100000 + router number x 1000 + repeat (loss/adaptive/repeat 3
    is 204003). Independent of the number of repeats, so extending 5 -> 10 repeats never renumbers old rows."""
    return (list(SCENARIOS).index(scenario) + 1) * 100000 + (ROUTERS.index(router) + 1) * 1000 + repeat


def shuffled(plan, seed=SEED):
    plan = list(plan)
    random.Random(seed).shuffle(plan)
    return plan


def read_done(path):
    """{(scenario, router, repeat)} of the rows already in the CSV. Raises ValueError on a header that is not ours."""
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return set()
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames != RESULT_COLUMNS:
            raise ValueError("%s has columns %s, expected %s (move the old file away)" % (path, reader.fieldnames, RESULT_COLUMNS))
        return {(r["scenario"], r["router"], int(r["repeat"])) for r in reader}


def append_row(path, row):
    new = not os.path.exists(path) or os.path.getsize(path) == 0
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=RESULT_COLUMNS)
        if new:
            w.writeheader()
        w.writerow({k: ("" if v is None else v) for k, v in row.items()})
        fh.flush()
        os.fsync(fh.fileno())


# ------------------------------------------------------------------ the environment (real)
class Env:
    """Everything a run touches outside this process. The tests replace it with a fake."""

    def __init__(self, topo, flows, api, workdir, host_factory=None):
        self.topo, self.flows, self.api, self.workdir = topo, flows, api.rstrip("/"), workdir
        self.clock, self.sleep = time.time, time.sleep
        self._factory, self._hosts = host_factory, {}

    def hosts(self):
        if self._factory is None:
            from monitoring.publisher import NamespaceHost
            self._factory = NamespaceHost
        for f in self.flows:
            for h in (f.src, f.dst):
                if h not in self._hosts:
                    self._hosts[h] = self._factory(h)
        return self._hosts

    def _http(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.api + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode())

    def post_mode(self, router):
        return self._http("POST", "/mode", {"mode": router})

    def get_routes(self):
        return self._http("GET", "/current_route")

    def run_script(self, name, args):
        cmd = ["bash", os.path.join(SCRIPTS, name)] + list(args)
        if hasattr(os, "geteuid") and os.geteuid() != 0:
            cmd.insert(0, "sudo")
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if done.returncode != 0:
            raise RunFailed("%s %s failed: %s" % (name, " ".join(args), done.stderr.strip()[:200]))
        return done.stdout

    def traffic(self, cfg, stagger):
        return TrafficRun(self.topo, self.flows, self.hosts(), self.workdir, cfg["duration_s"],
                          background=cfg.get("background"), stagger_s=stagger,
                          clock=self.clock, sleep=self.sleep)


def parse_event_epoch(output):
    """First EVENT line of a scenario script's output -> epoch seconds, or None."""
    epochs = [float(m.group(1)) for m in _EVENT.finditer(output or "")]
    return min(epochs) if epochs else None


def _sleep_until(env, t):
    delay = t - env.clock()
    if delay > 0:
        env.sleep(delay)


# ------------------------------------------------------------------ one run
def run_once(scenario, router, repeat, env=None, cfg=None, run_id=None, seed=SEED, raw_dir=None):
    """One run of about 90 s. Returns a dict with RESULT_COLUMNS keys; raises RunFailed.

    1 POST /mode (resets the controller: routes, hysteresis, counters)   2 clear_all.sh
    3 start traffic (t0)   4 at t0+15 s apply the scenario, record its EVENT epoch
    5 at t0+75 s clear it   6 at t0+90 s read the logs, compute the row, count route changes
    7 clear_all.sh and wait for the network to settle"""
    if scenario not in SCENARIOS:
        raise ValueError("unknown scenario %r" % scenario)
    if router not in ROUTERS:
        raise ValueError("unknown router %r" % router)
    cfg = {**DEFAULTS, **(cfg or {})}
    script, apply_args, clear_args = SCENARIOS[scenario]
    run_seed = seed + repeat
    rng = random.Random(run_seed)
    stagger = {f.id: round(rng.uniform(0, 0.5), 2) for f in env.flows}     # seeded start offsets

    env.run_script("clear_all.sh", [])
    answer = env.post_mode(router)
    if isinstance(answer, dict) and answer.get("mode") != router:
        raise RunFailed("controller is in mode %r, wanted %r" % (answer.get("mode"), router))
    env.sleep(2)                                              # rules reach the switches

    traffic = env.traffic(cfg, stagger)
    t0 = None
    try:
        t0 = traffic.start()
        _sleep_until(env, t0 + cfg["event_s"])
        before = env.clock()
        event_t = parse_event_epoch(env.run_script(script, apply_args)) or before
        _sleep_until(env, t0 + cfg["clear_s"])
        clear_t = env.clock()
        env.run_script(script, clear_args)
        _sleep_until(env, t0 + cfg["duration_s"])
        traffic.wait_finished()
        series, pings, problems = traffic.collect()
        route_changes = sum(int(r.get("route_changes") or 0) for r in _as_list(env.get_routes()))
    except RunFailed:
        raise
    except Exception as exc:
        raise RunFailed("%s: %s" % (type(exc).__name__, exc)) from exc
    finally:
        traffic.stop()
        try:
            env.run_script("clear_all.sh", [])
        except Exception:
            pass
        env.sleep(cfg["settle_s"])

    if problems:
        raise RunFailed("; ".join(problems))
    meta = dict(run_id=run_id, scenario=scenario, router=router, repeat=repeat, seed=run_seed)
    row = metrics.compute_row(meta, series, pings, event_t, clear_t, t0, route_changes)
    if row["recovery_time_s"] is None or not row["throughput_mbps"]:
        raise RunFailed("no usable pre-event throughput for F1 (is the network up?)")
    if raw_dir:
        os.makedirs(raw_dir, exist_ok=True)
        traffic.save_raw(series, pings, os.path.join(raw_dir, "run%s" % run_id))
        with open(os.path.join(raw_dir, "run%s_times.json" % run_id), "w") as fh:
            json.dump({"t0": t0, "event": event_t, "clear": clear_t, "scenario": scenario, "router": router}, fh)
    return row


def _as_list(routes):
    return routes if isinstance(routes, list) else [routes]


# ------------------------------------------------------------------ the whole study
def main(argv=None, env=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--topo", default=None)
    ap.add_argument("--out", default=os.path.join(ROOT, "experiments", "results", "results.csv"))
    ap.add_argument("--preset", choices=["dry", "full"], default="full",
                    help="dry = 1 repeat x all routers x %s (the H6 dry run)" % DRY_SCENARIO)
    ap.add_argument("--scenarios", nargs="+", choices=list(SCENARIOS))
    ap.add_argument("--routers", nargs="+", choices=ROUTERS)
    ap.add_argument("--repeats", type=int)
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--api", default=os.environ.get("NETRESCUE_API", DEFAULTS["api"]))
    ap.add_argument("--flows", default=None, help="F1:h1:h11,F2:h3:h10,... (default: the isp11 flows)")
    ap.add_argument("--background-mbps", type=float, default=None,
                    help="UDP background load between --background-hosts (bandwidth case)")
    ap.add_argument("--background-hosts", nargs=2, default=["h4", "h5"])
    ap.add_argument("--duration", type=int, default=DEFAULTS["duration_s"])
    ap.add_argument("--settle", type=float, default=DEFAULTS["settle_s"])
    ap.add_argument("--list", action="store_true", help="print the runs that would be done and exit")
    args = ap.parse_args(argv)

    dry = args.preset == "dry"
    scenarios = args.scenarios or ([DRY_SCENARIO] if dry else list(SCENARIOS))
    routers = args.routers or ROUTERS
    repeats = args.repeats or (1 if dry else REPEATS)
    out = args.out if not dry or args.out != ap.get_default("out") else args.out.replace("results.csv", "dry_run.csv")

    topo = load_topology(args.topo)
    flows = parse_flows(args.flows, topo) if args.flows else list(ISP11_FLOWS)
    cfg = dict(DEFAULTS, duration_s=args.duration, settle_s=args.settle, api=args.api)
    if args.background_mbps:
        cfg["background"] = (args.background_hosts[0], args.background_hosts[1], args.background_mbps)
    cfg["event_s"] = round(DEFAULTS["event_s"] * args.duration / DEFAULTS["duration_s"], 3)
    cfg["clear_s"] = round(DEFAULTS["clear_s"] * args.duration / DEFAULTS["duration_s"], 3)

    done = read_done(out)
    todo = [r for r in shuffled(run_plan(scenarios, routers, repeats), args.seed) if r[1:] not in done]
    print("%d runs planned, %d already done, %d to do -> %s" % (
        len(run_plan(scenarios, routers, repeats)), len(done & {r[1:] for r in run_plan(scenarios, routers, repeats)}),
        len(todo), out), flush=True)
    if args.list:
        for r in todo:
            print("  run %d: %s %s repeat %d" % r)
        return 0
    if not todo:
        return 0

    workdir = tempfile.mkdtemp(prefix="netrescue_run_")
    env = env or Env(topo, flows, args.api, workdir)
    raw_dir = os.path.join(os.path.dirname(os.path.abspath(out)), "raw")
    failures = os.path.join(os.path.dirname(os.path.abspath(out)), "failures.log")
    failed = 0
    for n, (run_id, scenario, router, repeat) in enumerate(todo, 1):
        started = time.time()
        print("[%d/%d] run %d  %s / %s / repeat %d" % (n, len(todo), run_id, scenario, router, repeat), flush=True)
        for attempt in range(1 + cfg["retries"]):
            try:
                row = run_once(scenario, router, repeat, env, cfg, run_id, args.seed, raw_dir)
                append_row(out, row)
                print("      ok in %.0f s: recovery %s s, lost %s, avg %s ms, %s Mbit/s, %s reroutes" % (
                    time.time() - started, row["recovery_time_s"], row["packets_lost"], row["avg_latency_ms"],
                    row["throughput_mbps"], row["route_changes"]), flush=True)
                break
            except RunFailed as exc:
                print("      FAILED (attempt %d): %s" % (attempt + 1, exc), flush=True)
                with open(failures, "a") as fh:
                    fh.write("%s run %d %s %s %d attempt %d: %s\n" % (time.strftime("%F %T"), run_id, scenario, router, repeat, attempt + 1, exc))
        else:
            failed += 1
    print("finished: %d run(s) without a valid row (see failures.log); re-run to retry them" % failed)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
