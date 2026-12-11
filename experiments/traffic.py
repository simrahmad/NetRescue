"""Traffic generators of one experiment run: iperf3 TCP per flow, a continuous ping per flow,
optional UDP background load.  OWNER: M5

The commands run inside the Mininet hosts through monitoring.publisher.NamespaceHost (mnexec),
so this process is separate from the one that runs the network. Every host object only needs
.cmd(command, timeout=None) -> stdout text, which the tests replace with a fake.

Per run, in a work directory shared with the hosts (they share the file system):
    <dir>/<flow>_iperf.json     iperf3 -J client output (per-second intervals)
    <dir>/<flow>_ping.txt       ping -D output (one timestamped line per reply)
    <dir>/<flow>_server.log     iperf3 server output
Servers use one-off mode (-1) and the client stops by itself after `duration_s`, so a clean run
leaves nothing behind; stop() kills whatever is left (a crashed run).
"""
import json
import os
import time

PORT_BASE = 5201
PING_INTERVAL_S = 0.2           # 5 pings per second per flow
UDP_PORT = 5301


class TrafficRun:
    def __init__(self, topo, flows, hosts, workdir, duration_s=90, ping_interval_s=PING_INTERVAL_S,
                 background=None, stagger_s=None, clock=time.time, sleep=time.sleep):
        """hosts: {host id: object with .cmd()}; flows: controller.flow_install.Flow list;
        background: None or (src host, dst host, Mbit/s) of a UDP load; stagger_s: {flow: delay}
        for the start of each flow (default none)."""
        self.topo, self.flows, self.hosts = topo, list(flows), hosts
        self.dir, self.duration_s, self.ping_interval_s = workdir, duration_s, ping_interval_s
        self.background, self.stagger_s = background, stagger_s or {}
        self.clock, self.sleep = clock, sleep
        self.t0 = None
        self.starts = {}                 # flow -> epoch the client was launched
        self.pids = []                   # (host id, pid) of everything started

    # -------------------------------------------------------------- start / stop
    def _path(self, flow, kind):
        return os.path.join(self.dir, "%s_%s" % (flow.id, kind))

    def _background_cmd(self, host_id, command):
        """Start a command in the background inside a host; returns its pid (or None)."""
        out = self.hosts[host_id].cmd("nohup %s </dev/null >/dev/null 2>&1 & echo $!" % command, timeout=10)
        pid = out.strip().split()[-1] if out and out.strip() else None
        if pid and pid.isdigit():
            self.pids.append((host_id, pid))
            return pid
        return None

    def start(self):
        """Start servers, then the three clients and pings. Returns t0 (epoch)."""
        os.makedirs(self.dir, exist_ok=True)
        for f in self.flows:                       # logs append, so clear leftovers of earlier attempts
            for kind in ("iperf.json", "ping.txt", "server.log"):
                try:
                    os.remove(self._path(f, kind))
                except OSError:
                    pass
        for i, f in enumerate(self.flows):
            self._background_cmd(f.dst, "iperf3 -s -p %d -1 --logfile %s" % (PORT_BASE + i, self._path(f, "server.log")))
        if self.background:
            src, dst, mbps = self.background
            self._background_cmd(dst, "iperf3 -s -p %d -1" % UDP_PORT)
        self.sleep(0.5)                                              # servers listening
        self.t0 = self.clock()
        pings = max(1, int(self.duration_s / self.ping_interval_s))
        self.sent = pings
        for i, f in enumerate(self.flows):
            delay = self.stagger_s.get(f.id, 0.0)
            ip = self.topo.host_ip(f.dst)
            iperf = "iperf3 -c %s -p %d -t %d -i 1 -J --logfile %s" % (
                ip, PORT_BASE + i, self.duration_s, self._path(f, "iperf.json"))
            ping = "ping -n -D -O -i %s -c %d -W 1 %s > %s 2>&1" % (
                self.ping_interval_s, pings, ip, self._path(f, "ping.txt"))
            self.starts[f.id] = self.t0 + delay
            pre = "sleep %s; " % delay if delay else ""
            self._background_cmd(f.src, "sh -c '%s%s'" % (pre, iperf))
            self._background_cmd(f.src, "sh -c '%s%s'" % (pre, ping))
        if self.background:
            src, dst, mbps = self.background
            self._background_cmd(src, "iperf3 -c %s -p %d -u -b %sM -t %d" % (
                self.topo.host_ip(dst), UDP_PORT, mbps, self.duration_s))
        return self.t0

    def stop(self):
        """Kill every process this run started (safe to call twice)."""
        for host_id, pid in self.pids:
            try:
                self.hosts[host_id].cmd("kill %s 2>/dev/null; true" % pid, timeout=5)
            except Exception:
                pass
        self.pids = []

    # ------------------------------------------------------------------ results
    def wait_finished(self, extra_s=8.0):
        """Sleep until the clients are due to finish (duration plus a little)."""
        remaining = self.t0 + self.duration_s + extra_s - self.clock()
        if remaining > 0:
            self.sleep(remaining)

    def collect(self):
        """Read the logs: ({flow: [(epoch, mbps)]}, {flow: [(send_epoch, rtt or None)]}, problems).

        A flow with no usable iperf output gets an empty series and an entry in problems."""
        from experiments import metrics
        series, pings, problems = {}, {}, []
        for f in self.flows:
            start, intervals = None, []
            try:
                with open(self._path(f, "iperf.json")) as fh:
                    start, intervals = metrics.parse_iperf_intervals(fh.read())
            except OSError:
                pass
            if not intervals:
                problems.append("%s: no iperf3 intervals" % f.id)
                series[f.id] = []
            else:
                series[f.id] = metrics.per_second_series(start if start else self.starts[f.id], intervals)
            try:
                with open(self._path(f, "ping.txt")) as fh:
                    replies = metrics.parse_ping_log(fh.read())
            except OSError:
                replies = {}
            if not replies:
                problems.append("%s: no ping replies" % f.id)
            pings[f.id] = metrics.ping_samples(replies, self.sent, self.starts[f.id], self.ping_interval_s)
        return series, pings, problems

    def save_raw(self, series, pings, out_prefix):
        """Keep the raw per-second series and per-ping samples of a run (for the plots)."""
        with open(out_prefix + "_series.csv", "w") as fh:
            fh.write("flow,epoch,mbps\n")
            for f, rows in series.items():
                for t, v in rows:
                    fh.write("%s,%.3f,%.4f\n" % (f, t, v))
        with open(out_prefix + "_ping.csv", "w") as fh:
            fh.write("flow,send_epoch,rtt_ms\n")
            for f, rows in pings.items():
                for t, rtt in rows:
                    fh.write("%s,%.3f,%s\n" % (f, t, "" if rtt is None else rtt))
