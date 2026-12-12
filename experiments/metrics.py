"""Pure metric code of the experiments: parsing logs and computing one result row.  OWNER: M5

No Mininet, no network: everything here takes text or numbers and returns numbers, so it is
tested on the laptop. The definitions are the ones in experiments/PROTOCOL.md.

Time. Every sample has an absolute epoch time. A run has t0 (traffic start), the event time
(epoch printed by the scenario script, about t0 + 15 s), the clear time (about t0 + 75 s) and the
end (t0 + 90 s). The "impairment window" is [event, clear).
"""
import math
import re

THRESHOLD_FRACTION = 0.8        # recovered when F1 is back above 80 percent of its pre-event rate
HOLD_S = 3                      # ... for this many consecutive seconds
BASELINE_FROM_S = 5.0           # pre-event rate: mean of F1 from t0+5 s (TCP slow start excluded)

_PING_REPLY = re.compile(r"^\[(?P<ts>[0-9.]+)\].*?icmp_seq=(?P<seq>\d+).*?time=(?P<rtt>[0-9.]+)\s*ms")


# ------------------------------------------------------------------ parsing
def parse_ping_log(text):
    """`ping -D` output -> {icmp_seq: rtt_ms}. Lines that are not replies are ignored.
    A duplicate reply for a sequence number keeps the first one."""
    out = {}
    for line in text.splitlines():
        m = _PING_REPLY.match(line.strip())
        if m:
            out.setdefault(int(m.group("seq")), float(m.group("rtt")))
    return out


def ping_samples(replies, sent, t_start, interval_s):
    """Per-packet samples of one ping run.

    replies   {seq: rtt_ms} from parse_ping_log
    sent      number of packets that were sent (the -c value)
    Returns a list of (send_epoch, rtt_ms or None) for seq 1..sent; None = lost. The send time is
    t_start + (seq - 1) x interval: ping sends on a fixed schedule."""
    return [(t_start + (seq - 1) * interval_s, replies.get(seq)) for seq in range(1, sent + 1)]


def parse_iperf_intervals(data):
    """iperf3 -J output (dict, or a JSON string) -> (start_epoch, [(offset_s, mbps), ...]).

    Offsets are seconds since the test started; start_epoch comes from start.timestamp.timesecs
    (None if missing). An error report ({"error": ...}) or no intervals gives (None, [])."""
    import json
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return None, []
    if not isinstance(data, dict) or "intervals" not in data:
        return None, []
    start = (data.get("start") or {}).get("timestamp", {}).get("timesecs")
    rows = []
    for iv in data["intervals"]:
        s = iv.get("sum") or {}
        if "bits_per_second" in s and "start" in s:
            rows.append((float(s["start"]), float(s["bits_per_second"]) / 1e6))
    return start, rows


def per_second_series(start_epoch, intervals):
    """[(epoch_of_interval_midpoint, mbps)] from parse_iperf_intervals output."""
    return [(start_epoch + off + 0.5, mbps) for off, mbps in intervals]


# ------------------------------------------------------------------ statistics
def mean(values):
    values = list(values)
    return sum(values) / len(values) if values else None


def percentile(values, q):
    """Linear-interpolation percentile (q in 0..100), same as numpy's default."""
    v = sorted(values)
    if not v:
        return None
    if len(v) == 1:
        return v[0]
    pos = (len(v) - 1) * q / 100.0
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def jain_index(values):
    """Jain's fairness index (sum x)^2 / (n sum x^2): 1 = equal shares, 1/n = one flow takes all.
    No flows or all zero gives 0.0."""
    values = [max(0.0, v) for v in values]
    n, s2 = len(values), sum(v * v for v in values)
    if n == 0 or s2 == 0:
        return 0.0
    return sum(values) ** 2 / (n * s2)


def in_window(series, t_from, t_to):
    return [v for t, v in series if t_from <= t < t_to]


# ------------------------------------------------------------------ recovery time
def recovery_time(series, t0, event_t, clear_t, fraction=THRESHOLD_FRACTION, hold_s=HOLD_S):
    """Recovery time of one flow, in seconds, and whether it recovered.

    series   [(epoch, mbps)] one sample per second
    The pre-event rate is the mean of the samples in [t0 + 5 s, event). The threshold is
    fraction x that rate. The time is measured from the event to the START of the first run of
    hold_s consecutive samples above the threshold that comes AFTER the first sample below it:

      * the flow never drops below the threshold after the event: 0.0 (nothing to recover from)
      * it drops and returns for hold_s seconds before clear_t: that time, recovered = True
      * it does not: the time up to clear_t, recovered = False (censored: the router did not
        fix it; the value is a lower bound)
    Returns (seconds or None, recovered). None only if there is no pre-event rate (no data)."""
    pre = in_window(series, t0 + BASELINE_FROM_S, event_t)
    if not pre:
        return None, False
    threshold = fraction * mean(pre)
    after = [(t, v) for t, v in series if event_t <= t < clear_t]
    dip = next((i for i, (_, v) in enumerate(after) if v < threshold), None)
    if dip is None:
        return 0.0, True
    run = 0
    for i in range(dip, len(after)):
        run = run + 1 if after[i][1] >= threshold else 0
        if run >= hold_s:
            first = after[i - hold_s + 1][0]
            return max(0.0, first - event_t), True
    return clear_t - event_t, False


# ------------------------------------------------------------------ one result row
RESULT_COLUMNS = ["run_id", "scenario", "router", "repeat", "recovery_time_s", "packets_lost",
                  "avg_latency_ms", "p95_latency_ms", "throughput_mbps", "fairness_jain",
                  "route_changes", "recovered", "ping_recovery_s", "seed"]
METRIC_COLUMNS = ["recovery_time_s", "packets_lost", "avg_latency_ms", "p95_latency_ms",
                  "throughput_mbps", "fairness_jain", "route_changes", "ping_recovery_s"]


def ping_recovery_time(samples, event_t, clear_t, hold=10):
    """Seconds from the event until the first run of `hold` consecutive answered pings that
    comes after the first lost ping. 0.0 if no ping is lost; clear_t - event_t if the flow
    never recovers; None if there are no pings in the window."""
    s = sorted(((t, r) for t, r in samples if event_t <= t < clear_t), key=lambda x: x[0])
    if not s:
        return None
    first_loss = next((i for i, (_, r) in enumerate(s) if r is None), None)
    if first_loss is None:
        return 0.0
    run = 0
    for i in range(first_loss, len(s)):
        run = run + 1 if s[i][1] is not None else 0
        if run >= hold:
            return max(0.0, s[i - hold + 1][0] - event_t)
    return clear_t - event_t


def compute_row(meta, series_by_flow, pings_by_flow, event_t, clear_t, t0, route_changes,
                primary_flow="F1"):
    """One CSV row (dict with RESULT_COLUMNS) from the raw measurements of a run.

    meta             dict with run_id, scenario, router, repeat, seed
    series_by_flow   {flow: [(epoch, mbps)]}
    pings_by_flow    {flow: [(send_epoch, rtt_ms or None)]}
    All measures except recovery time use the impairment window [event_t, clear_t):
      packets_lost     pings sent in the window with no reply, summed over the three flows
      avg/p95_latency  of the answered pings of all flows in the window (ms)
      throughput_mbps  mean aggregate rate of all flows: the sum over flows of each flow's mean
      fairness_jain    Jain's index of the per-flow mean rates
    Empty data gives None for that column (never a fake zero)."""
    flows = sorted(series_by_flow)
    means = []
    for f in flows:
        m = mean(in_window(series_by_flow[f], event_t, clear_t))
        means.append(m if m is not None else 0.0)
    rtts, lost = [], 0
    for samples in pings_by_flow.values():
        for t, rtt in samples:
            if event_t <= t < clear_t:
                if rtt is None:
                    lost += 1
                else:
                    rtts.append(rtt)
    have_pings = any(event_t <= t < clear_t for s in pings_by_flow.values() for t, _ in s)
    rec, ok = recovery_time(series_by_flow.get(primary_flow, []), t0, event_t, clear_t)
    prec = ping_recovery_time(pings_by_flow.get(primary_flow, []), event_t, clear_t)
    row = dict(meta)
    row.update({
        "recovery_time_s": None if rec is None else round(rec, 2),
        "packets_lost": lost if have_pings else None,
        "avg_latency_ms": round(mean(rtts), 2) if rtts else None,
        "p95_latency_ms": round(percentile(rtts, 95), 2) if rtts else None,
        "throughput_mbps": round(sum(means), 3) if flows else None,
        "fairness_jain": round(jain_index(means), 4) if flows else None,
        "route_changes": route_changes,
        "recovered": int(ok),
        "ping_recovery_s": None if prec is None else round(prec, 2),
    })
    return {c: row.get(c) for c in RESULT_COLUMNS}
