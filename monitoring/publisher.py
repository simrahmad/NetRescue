"""Builds and publishes metrics snapshots for any topology.  OWNER: M3

Run on the VM while the network is up (make topo in another terminal), from the repo root:
    make monitor            (= sudo -E venv/bin/python -m monitoring.publisher)
    sudo venv/bin/python -m monitoring.publisher --once       # one snapshot, printed
Every PUBLISH_INTERVAL_S seconds the latest snapshot (docs/api_contract.md, "Metrics snapshot")
is written to METRICS_FILE; the controller reads it.

HOW EACH VALUE IS MEASURED (per link, true per-link measurement)
  latency, loss   ping between the hosts of the link's two end switches, marked with a DSCP value
                  that is unique to the link and pinned to exactly that link by static rules
                  (monitoring/probe_plan.py, installed by the controller). All links are probed in
                  parallel, PROBE_COUNT packets each, PROBE_INTERVAL_S apart.
                  latency_ms is the ROUND-TRIP time (we do not halve it: ping cannot tell the two
                  directions apart, and the routing cost model and the nominal delay of a link
                  both use the round trip, 2 x delay_ms). loss_pct is the loss of the round trip;
                  the scenario scripts impair the a -> b direction, which the probe crosses once.
  throughput,     tx byte counters of the interface in each direction (monitoring/port_stats.py);
  util            the busier direction is reported; util is measured against min(nominal, effective
                  htb rate) so a throttled link shows as saturated.
  down            the interface of either end is down, or DOWN_AFTER_MISSED_PROBES consecutive
                  readings lost every probe.
  congested       still usable: util or loss at or above the thresholds in THRESHOLDS.
  smoothing       moving average of the last SMOOTHING_WINDOW readings of latency, loss, throughput
                  and util. "down" uses the raw count of missed readings; "congested" uses the
                  smoothed values.

FAILURE HANDLING
  * a link that loses every probe reports latency None and loss 100 (and is "down" after 3 readings)
  * a probe that cannot run at all (the Mininet host is gone, ping hangs) is NOT counted as loss:
    the link is left out of "links" and listed in "unmeasured" for this snapshot (the controller treats
    a missing link as healthy with its nominal delay), the rest still publishes
  * an unreadable counter is skipped for that reading; an unreadable interface counts as down
  * one failing worker never stops the publisher
"""
import argparse
import json
import os
import subprocess
import sys
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monitoring import port_stats                                     # noqa: E402
from monitoring.probe import parse_ping                               # noqa: E402
from monitoring.probe_plan import make_plan, tos_of                   # noqa: E402
from topology.loader import load_topology                             # noqa: E402

# ---------------------------------------------------------------- configuration
PUBLISH_INTERVAL_S = 1.5
PROBE_COUNT = 10              # packets per link per reading: loss resolution 10 percent per reading
PROBE_INTERVAL_S = 0.1        # 10 packets take about 1 s, inside the 1.5 s interval
SMOOTHING_WINDOW = 3          # readings averaged: loss resolution 3.3 percent, reaction ~4.5 s
CAPACITY_REFRESH_S = 5.0      # how often the effective (htb) rate of each interface is re-read
METRICS_FILE = "/tmp/netrescue/metrics.json"

# THE STATUS THRESHOLDS, in one place. Agreed with Zainab (routing): the same numbers are used
# by the controller's events and the dashboard colours; the routing cost uses the raw values.
THRESHOLDS = {
    # congested when utilization >= 0.8: queueing delay on a link grows steeply above ~80 percent
    # load (M/M/1 mean queue = u/(1-u): 4 packets at 0.8, 9 at 0.9), so such a link is a bad
    # place for a new flow even though it still works.
    "congested_util": 0.8,
    # congested when loss >= 2 percent: TCP throughput collapses at a few percent loss (it falls
    # roughly with 1/sqrt(loss)), and 2 percent is above what a healthy emulated link shows
    # (0 percent) while below the 5 percent used in the loss scenario.
    "congested_loss_pct": 2.0,
    # down after 3 consecutive readings with every probe lost (4.5 s): one lost batch can be a
    # scheduling hiccup, three cannot. An interface that is administratively down (link_fail.sh)
    # is "down" at once.
    "down_after_missed": 3,
}
DOWN_AFTER_MISSED_PROBES = THRESHOLDS["down_after_missed"]            # kept for older callers
CONGESTED_UTIL = THRESHOLDS["congested_util"]
CONGESTED_LOSS_PCT = THRESHOLDS["congested_loss_pct"]


# ------------------------------------------------------------------ pure logic
def moving_average(values, window=SMOOTHING_WINDOW):
    """Average of the last `window` values, ignoring None. None if nothing is left."""
    recent = [v for v in list(values)[-window:] if v is not None]
    return sum(recent) / len(recent) if recent else None


def classify_status(latency_ms, loss_pct, util, missed_probes, iface_down=False, thresholds=None):
    """Return "up", "congested", or "down". Down is checked first and only from missing
    replies or a dead interface, never from high load."""
    t = thresholds or THRESHOLDS
    if iface_down or missed_probes >= t["down_after_missed"]:
        return "down"
    if (util or 0.0) >= t["congested_util"] or (loss_pct or 0.0) >= t["congested_loss_pct"]:
        return "congested"
    return "up"


class MonitorState:
    """What the publisher remembers between readings."""

    def __init__(self):
        self.history = defaultdict(lambda: deque(maxlen=SMOOTHING_WINDOW))   # (link, field)
        self.missed = defaultdict(int)             # link -> consecutive readings with every probe lost
        self.prev_bytes = {}                       # iface -> last tx byte counter


def _round(value, digits):
    return None if value is None else round(value, digits)


def build_snapshot(topo, state, probe_results, tx_bytes, down_ifaces, capacities, interval_s,
                   now=None, thresholds=None):
    """Turn one round of raw readings into the contract snapshot (pure, no Mininet).

    probe_results  {link: {"latency_ms", "loss_pct"}}; None for a link whose probe could not run
                   (it goes to "unmeasured"); a link absent from the dict is not probeable
    tx_bytes       {iface: tx byte counter or None}
    down_ifaces    set of interfaces that are down
    capacities     {iface: effective capacity in Mbit/s used for utilization}
    interval_s     seconds since the previous tx_bytes reading
    """
    links, unmeasured = [], []
    h = state.history
    for link in topo.links:
        result = probe_results.get(link.id)
        if result is None:                                    # cannot be measured this round
            unmeasured.append(link.id)
            continue
        ifaces = (topo.iface(link.a, link.b), topo.iface(link.b, link.a))

        lat, loss = result["latency_ms"], result["loss_pct"]
        state.missed[link.id] = state.missed[link.id] + 1 if loss >= 100 else 0
        h[link.id, "latency_ms"].append(lat)
        h[link.id, "loss_pct"].append(loss)

        prev = tuple(state.prev_bytes.get(i) if state.prev_bytes.get(i) is not None else tx_bytes.get(i)
                     for i in ifaces)
        curr = tuple(tx_bytes.get(i) for i in ifaces)
        caps = tuple(capacities.get(i, link.bw_mbps) for i in ifaces)
        rate, util = port_stats.link_load(prev, curr, interval_s, caps)
        for i in ifaces:
            if tx_bytes.get(i) is not None:
                state.prev_bytes[i] = tx_bytes[i]
        h[link.id, "throughput_mbps"].append(rate)
        h[link.id, "util"].append(util)

        m = {f: moving_average(h[link.id, f]) for f in ("latency_ms", "loss_pct", "throughput_mbps", "util")}
        status = classify_status(m["latency_ms"], m["loss_pct"], m["util"], state.missed[link.id],
                                 any(i in down_ifaces for i in ifaces), thresholds)
        if status == "down":                                  # do not average a dead link's past
            m["latency_ms"], m["loss_pct"] = None, 100.0
        links.append({
            "link": link.id,
            "latency_ms": _round(m["latency_ms"], 2),
            "loss_pct": _round(m["loss_pct"], 2),
            "throughput_mbps": _round(m["throughput_mbps"], 2),
            "util": _round(m["util"], 3),
            "capacity_mbps": link.bw_mbps,
            "effective_capacity_mbps": _round(min(caps), 3),
            "status": status,
        })
    now = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"timestamp": now, "links": links, "unmeasured": unmeasured}


# ------------------------------------------------------------------------- I/O
class NamespaceHost:
    """Runs commands inside a running Mininet host from this separate process."""

    def __init__(self, name):
        pids = subprocess.run(["pgrep", "-f", "mininet:%s$" % name],
                              capture_output=True, text=True).stdout.split()
        if not pids:
            raise RuntimeError("Mininet host %s not found. Is `make topo` running?" % name)
        self.name, self.pid = name, pids[0]

    def cmd(self, command, timeout=None):
        return subprocess.run(["mnexec", "-a", self.pid, "sh", "-c", command],
                              capture_output=True, text=True, timeout=timeout).stdout


class HostPool:
    """NamespaceHost objects by name, created on demand and forgotten after a failure, so a
    restarted network is found again and a dead host never blocks the others."""

    def __init__(self, factory=NamespaceHost):
        self.factory, self.hosts = factory, {}

    def get(self, name):
        if name not in self.hosts:
            self.hosts[name] = self.factory(name)
        return self.hosts[name]

    def forget(self, name):
        self.hosts.pop(name, None)


def probe_link(pool, probe, count=PROBE_COUNT, interval_s=PROBE_INTERVAL_S):
    """Ping one link. Returns {"latency_ms", "loss_pct"}, or None if the probe could not run
    (host gone, command failed or hung, no output): that is "not measured", not "100 percent loss"."""
    command = "ping -q -n -c %d -i %s -W 1 -Q %d %s" % (count, interval_s, tos_of(probe.dscp), probe.dst_ip)
    try:
        out = pool.get(probe.src_host).cmd(command, timeout=count * interval_s + 5)
    except (OSError, RuntimeError, subprocess.SubprocessError):
        pool.forget(probe.src_host)
        return None
    if not out or not out.strip():
        pool.forget(probe.src_host)
        return None
    return parse_ping(out)


def collect(topo, plan, pool, pool_executor, ifaces, count=PROBE_COUNT, interval_s=PROBE_INTERVAL_S,
            read_bytes=None, is_down=None):
    """One round of raw readings: probes in parallel, then counters and interface states."""
    read_bytes = read_bytes or port_stats.read_tx_bytes
    is_down = is_down or port_stats.iface_is_down
    futures = {p.link: pool_executor.submit(probe_link, pool, p, count, interval_s) for p in plan.probes}
    results = {}
    for link, future in futures.items():
        try:
            results[link] = future.result()
        except Exception:                                      # a worker must never stop the loop
            results[link] = None
    tx, down = {}, set()
    for pair in ifaces.values():
        for iface in pair:
            try:
                tx[iface] = read_bytes(iface)
            except (OSError, ValueError):
                tx[iface] = None
            if is_down(iface):
                down.add(iface)
    return results, tx, down


class CapacityCache:
    """Effective htb rate of every interface, re-read every CAPACITY_REFRESH_S (it only changes
    when bandwidth.sh runs), so the publisher does not start a `tc` process per interface per reading."""

    def __init__(self, topo, refresh_s=CAPACITY_REFRESH_S, reader=None, clock=time.monotonic):
        self.topo, self.refresh_s, self.clock = topo, refresh_s, clock
        self.reader = reader or port_stats.read_effective_rate_mbps
        self.values, self.read_at = {}, None
        self.nominal = {}
        for l in topo.links:
            self.nominal[topo.iface(l.a, l.b)] = l.bw_mbps
            self.nominal[topo.iface(l.b, l.a)] = l.bw_mbps

    def get(self):
        now = self.clock()
        if self.read_at is None or now - self.read_at >= self.refresh_s:
            self.values = {i: port_stats.effective_capacity(nom, self.reader(i))
                           for i, nom in self.nominal.items()}
            self.read_at = now
        return dict(self.values)


def write_snapshot(snapshot, path=METRICS_FILE):
    """Write atomically, so a reader never sees a half-written file."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w") as f:
        json.dump(snapshot, f)
    os.replace(path + ".tmp", path)


def read_latest(path=METRICS_FILE):
    """Latest snapshot for the controller / API, or None if nothing is published yet."""
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def describe(snapshot):
    """One log line per snapshot."""
    parts = ["%s %s %s %s%% u=%s" % (
        l["link"], l["status"], "-" if l["latency_ms"] is None else "%sms" % l["latency_ms"],
        l["loss_pct"], l["util"]) for l in snapshot["links"]]
    if snapshot.get("unmeasured"):
        parts.append("NOT MEASURED: " + ",".join(snapshot["unmeasured"]))
    return snapshot["timestamp"] + "  " + "  ".join(parts)


def run_forever(topo, interval_s=PUBLISH_INTERVAL_S, count=PROBE_COUNT, probe_interval_s=PROBE_INTERVAL_S,
                out=METRICS_FILE, once=False, pool=None, quiet=False):
    plan = make_plan(topo)
    if plan.unmeasurable:
        print("WARNING: %d link(s) have no host at an end and cannot be probed: %s"
              % (len(plan.unmeasurable), ", ".join(plan.unmeasurable)), file=sys.stderr)
    if not plan.probes:
        raise SystemExit("no link of topology %s can be probed" % topo.name)
    pool = pool or HostPool()
    ifaces = port_stats.all_ifaces(topo)
    capacities = CapacityCache(topo)
    state = MonitorState()
    last = time.monotonic()
    with ThreadPoolExecutor(len(plan.probes)) as executor:
        while True:
            started = time.monotonic()
            try:
                results, tx, down = collect(topo, plan, pool, executor, ifaces, count, probe_interval_s)
                now = time.monotonic()
                snapshot = build_snapshot(topo, state, results, tx, down, capacities.get(), now - last)
                last = now
                write_snapshot(snapshot, out)
                if not quiet:
                    print(describe(snapshot), flush=True)
            except Exception as exc:                           # keep publishing whatever happens
                print("publisher error: %s" % exc, file=sys.stderr, flush=True)
                if once:
                    raise
            if once:
                return
            time.sleep(max(0.0, interval_s - (time.monotonic() - started)))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Publish per-link metrics snapshots")
    ap.add_argument("--topo", default=None, help="topology name or file (default NETRESCUE_TOPO or isp11)")
    ap.add_argument("--interval", type=float, default=PUBLISH_INTERVAL_S)
    ap.add_argument("--probes", type=int, default=PROBE_COUNT, help="packets per link per reading")
    ap.add_argument("--probe-interval", type=float, default=PROBE_INTERVAL_S)
    ap.add_argument("--out", default=os.environ.get("NETRESCUE_METRICS_FILE", METRICS_FILE))
    ap.add_argument("--once", action="store_true", help="publish one snapshot and exit")
    args = ap.parse_args(argv)
    run_forever(load_topology(args.topo), args.interval, args.probes, args.probe_interval,
                args.out, args.once)


if __name__ == "__main__":
    main()
