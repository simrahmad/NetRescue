"""Unit tests for monitoring/ v2 with fake data (no Mininet, no Ryu).  OWNER: M3"""
import json
import subprocess
from types import SimpleNamespace

import pytest

from controller.core import validate_snapshot
from controller.probes import load_probe_rules
from monitoring import overhead, port_stats, publisher
from monitoring.probe import parse_iperf, parse_ping
from monitoring.probe_plan import make_plan, probe_rules, tos_of
from topology.loader import load_topology

PING_OK = """--- 10.0.0.2 ping statistics ---
10 packets transmitted, 9 received, 10% packet loss, time 912ms
rtt min/avg/max/mdev = 20.112/20.874/22.301/0.611 ms
"""
PING_DEAD = "10 packets transmitted, 0 received, 100% packet loss, time 921ms\n"


@pytest.fixture(scope="module")
def isp11():
    return load_topology("isp11")


@pytest.fixture
def line3(tmp_path):
    """s1 - s2 - s3, hosts on s1 and s3 only: s1-s2 and s2-s3 cannot be probed; s1-s3 can."""
    data = {"name": "line3",
            "switches": [{"id": "s%d" % i, "name": "s%d" % i, "pos": [i, 0]} for i in (1, 2, 3)],
            "hosts": [{"id": "h1", "switch": "s1", "ip": "10.0.0.1"},
                      {"id": "h3", "switch": "s3", "ip": "10.0.0.3"}],
            "links": [{"id": "s1-s2", "a": "s1", "b": "s2", "bw_mbps": 10, "delay_ms": 1},
                      {"id": "s2-s3", "a": "s2", "b": "s3", "bw_mbps": 10, "delay_ms": 1},
                      {"id": "s1-s3", "a": "s1", "b": "s3", "bw_mbps": 5, "delay_ms": 2}]}
    path = tmp_path / "line3.json"
    path.write_text(json.dumps(data))
    return load_topology(str(path))


# ---------------------------------------------------------------- probe plan (task 1)
def test_plan_isp11_every_link_probed_with_unique_dscp(isp11):
    plan = make_plan(isp11)
    assert [p.link for p in plan.probes] == isp11.link_ids and plan.unmeasurable == []
    assert len({p.dscp for p in plan.probes}) == 14 and all(1 <= p.dscp <= 63 for p in plan.probes)
    assert len(plan.rules) == 28


def test_plan_rules_pin_probe_and_reply_to_the_link(isp11):
    p = next(p for p in make_plan(isp11).probes if p.link == "s4-s5")
    assert (p.src_host, p.dst_host, p.src_ip, p.dst_ip) == ("h4", "h5", "10.0.0.4", "10.0.0.5")
    rules = probe_rules(isp11)
    assert ("s4", "10.0.0.5", p.dscp, isp11.port("s4", "s5")) in rules        # probe a -> b
    assert ("s5", "10.0.0.4", p.dscp, isp11.port("s5", "s4")) in rules        # reply b -> a


def test_controller_accepts_the_rules(isp11):
    assert len(load_probe_rules(isp11)) == 28


def test_plan_lists_links_without_hosts_as_unmeasurable(line3):
    plan = make_plan(line3)
    assert [p.link for p in plan.probes] == ["s1-s3"]
    assert plan.unmeasurable == ["s1-s2", "s2-s3"]


def test_plan_rejects_more_links_than_dscp_values():
    fake = SimpleNamespace(links=[None] * 64)
    with pytest.raises(ValueError):
        make_plan(fake)


def test_tos_of():
    assert tos_of(8) == 0x20 and tos_of(16) == 0x40


# ------------------------------------------------------------------- probe parsing
def test_parse_ping():
    assert parse_ping(PING_OK) == {"latency_ms": 20.874, "loss_pct": 10.0}
    assert parse_ping(PING_DEAD) == {"latency_ms": None, "loss_pct": 100.0}
    assert parse_ping("connect: Network is unreachable") == {"latency_ms": None, "loss_pct": 100.0}


def test_parse_iperf():
    assert parse_iperf(json.dumps({"end": {"sum_received": {"bits_per_second": 9.4e6}}})) == pytest.approx(9.4)
    assert parse_iperf(json.dumps({"error": "x"})) is None and parse_iperf("junk") is None


# ----------------------------------------------------------------- port stats (task 2)
def test_utilization_basics():
    assert port_stats.throughput_mbps(0, 1_250_000, 1.0) == pytest.approx(10.0)
    assert port_stats.compute_utilization(0, 625_000, 1.0, 10) == pytest.approx(0.5)
    assert port_stats.compute_utilization(0, 10**8, 1.0, 10) == 1.0          # clipped
    assert port_stats.compute_utilization(500, 100, 1.0, 10) == 0.0          # counter reset
    assert port_stats.compute_utilization(0, 100, 1.0, None) == 0.0


def test_link_load_reports_the_busier_direction():
    rate, util = port_stats.link_load((0, 0), (250_000, 1_250_000), 1.0, (20, 20))
    assert rate == pytest.approx(10.0) and util == pytest.approx(0.5)
    assert port_stats.link_load((0, None), (250_000, None), 1.0, (20, 20))[0] == pytest.approx(2.0)
    assert port_stats.link_load((None, None), (None, None), 1.0, (20, 20)) == (None, None)


def test_interfaces_come_from_the_topology(isp11):
    ifaces = port_stats.all_ifaces(isp11)
    assert len(ifaces) == 14 and ifaces["s4-s5"] == (isp11.iface("s4", "s5"), isp11.iface("s5", "s4"))


def test_htb_rate_parsing_and_effective_capacity():
    line = "class htb 5:1 root leaf 10: prio 0 rate 2Mbit ceil 2Mbit burst 1600b cburst 1600b"
    assert port_stats.parse_htb_rate(line) == pytest.approx(2.0)
    assert port_stats.parse_htb_rate("class htb 5:1 root rate 500Kbit ceil 500Kbit") == pytest.approx(0.5)
    assert port_stats.parse_htb_rate("qdisc netem 10: delay 5ms") is None
    assert port_stats.read_effective_rate_mbps("x", run=lambda args: line) == pytest.approx(2.0)

    def broken(args):
        raise OSError("no tc")
    assert port_stats.read_effective_rate_mbps("x", run=broken) is None
    assert port_stats.effective_capacity(20, 2.0) == 2.0 and port_stats.effective_capacity(20, None) == 20


def test_tx_bytes_from_reply(isp11):
    port = isp11.port("s4", "s5")
    body = [SimpleNamespace(port_no=1, tx_bytes=5), SimpleNamespace(port_no=port, tx_bytes=7)]
    assert port_stats.tx_bytes_from_reply(isp11, 4, body) == {isp11.iface("s4", "s5"): 7}
    assert port_stats.tx_bytes_from_reply(isp11, 99, body) == {}


# ---------------------------------------------------------- status rules (task 4)
def test_classify_status_keeps_congested_and_down_separate():
    t = publisher.THRESHOLDS
    assert publisher.classify_status(10, 0, 0.1, 0) == "up"
    assert publisher.classify_status(10, 0, t["congested_util"], 0) == "congested"
    assert publisher.classify_status(10, t["congested_loss_pct"], 0.1, 0) == "congested"
    assert publisher.classify_status(None, 100, 0, t["down_after_missed"]) == "down"
    assert publisher.classify_status(10, 0, 0.1, 0, iface_down=True) == "down"
    assert publisher.classify_status(None, 100, 0, t["down_after_missed"] - 1) == "congested"
    assert publisher.classify_status(10, 0, 0.5, 0, thresholds=dict(t, congested_util=0.4)) == "congested"


def test_moving_average():
    assert publisher.moving_average([1, 2, 3, 4], window=3) == 3
    assert publisher.moving_average([10, None, 20]) == 15
    assert publisher.moving_average([None]) is None


# -------------------------------------------------------- snapshot (tasks 3 and 5)
def healthy(topo, lat=20.0):
    return {l.id: {"latency_ms": lat, "loss_pct": 0.0} for l in topo.links}


def counters(topo, busy=None, n=0):
    """tx counters after n rounds of 1 s; `busy` link sends 18 Mbit/s a->b."""
    tx = {i: 0 for pair in port_stats.all_ifaces(topo).values() for i in pair}
    if busy:
        l = topo.link(busy)
        tx[topo.iface(l.a, l.b)] = n * 18e6 / 8
    return tx


def rounds(topo, k, results=None, busy=None, down=(), caps=None):
    state, snap = publisher.MonitorState(), None
    for n in range(k):
        snap = publisher.build_snapshot(topo, state, results or healthy(topo), counters(topo, busy, n),
                                        set(down), caps or {}, 1.0, now="2026-12-08T10:00:00Z")
    return snap, {l["link"]: l for l in snap["links"]}


def test_snapshot_has_14_links_and_is_accepted_by_the_controller(isp11):
    snap, links = rounds(isp11, 1)
    assert len(snap["links"]) == 14 and snap["unmeasured"] == []
    assert set(links["s4-s5"]) >= {"link", "latency_ms", "loss_pct", "throughput_mbps", "util",
                                   "capacity_mbps", "status"}
    assert all(l["status"] == "up" for l in snap["links"])
    validate_snapshot(isp11, snap)                     # raises if the controller would reject it


def test_snapshot_reports_round_trip_latency_per_link_unchanged(isp11):
    results = healthy(isp11)
    results["s4-s5"] = {"latency_ms": 10.5, "loss_pct": 0.0}
    _, links = rounds(isp11, 1, results)
    assert links["s4-s5"]["latency_ms"] == 10.5 and links["s1-s2"]["latency_ms"] == 20.0


def test_busy_link_is_congested_and_throttled_link_is_saturated(isp11):
    _, links = rounds(isp11, 4, busy="s4-s5")                         # 18 of 20 Mbit/s
    assert links["s4-s5"]["util"] == pytest.approx(0.9) and links["s4-s5"]["status"] == "congested"
    assert links["s1-s2"]["status"] == "up"
    l = isp11.link("s4-s5")
    caps = {isp11.iface(l.a, l.b): 2.0, isp11.iface(l.b, l.a): 2.0}
    _, links = rounds(isp11, 4, busy="s4-s5", caps=caps)              # throttled to 2 Mbit/s
    assert links["s4-s5"]["util"] == 1.0 and links["s4-s5"]["effective_capacity_mbps"] == 2.0


def test_lost_probes_mean_down_after_three_readings(isp11):
    results = healthy(isp11)
    results["s4-s5"] = {"latency_ms": None, "loss_pct": 100.0}
    _, links = rounds(isp11, 2, results)
    assert links["s4-s5"]["status"] != "down"
    _, links = rounds(isp11, 3, results)
    assert links["s4-s5"] == dict(links["s4-s5"], status="down", latency_ms=None, loss_pct=100.0)


def test_interface_down_is_down_at_once(isp11):
    _, links = rounds(isp11, 1, down={isp11.iface("s5", "s4")})
    assert links["s4-s5"]["status"] == "down" and links["s1-s2"]["status"] == "up"


def test_probe_that_could_not_run_is_unmeasured_not_lost(isp11):
    results = healthy(isp11)
    results["s4-s5"] = None
    snap, links = rounds(isp11, 1, results)
    assert "s4-s5" not in links and snap["unmeasured"] == ["s4-s5"] and len(links) == 13
    validate_snapshot(isp11, snap)


def test_unreadable_counter_is_skipped(isp11):
    state = publisher.MonitorState()
    tx = counters(isp11)
    for i in port_stats.all_ifaces(isp11)["s4-s5"]:
        tx[i] = None
    snap = publisher.build_snapshot(isp11, state, healthy(isp11), tx, set(), {}, 1.0)
    s45 = next(l for l in snap["links"] if l["link"] == "s4-s5")
    assert s45["util"] is None and s45["status"] == "up"


# ------------------------------------------------------- failure handling (task 5)
class FakeHost:
    def __init__(self, out=PING_OK, exc=None):
        self.out, self.exc, self.commands = out, exc, []

    def cmd(self, command, timeout=None):
        self.commands.append(command)
        if self.exc:
            raise self.exc
        return self.out


def test_probe_link_builds_the_pinned_ping(isp11):
    host = FakeHost()
    pool = publisher.HostPool(factory=lambda name: host)
    p = next(p for p in make_plan(isp11).probes if p.link == "s4-s5")
    assert publisher.probe_link(pool, p, count=10, interval_s=0.1)["loss_pct"] == 10.0
    assert host.commands == ["ping -q -n -c 10 -i 0.1 -W 1 -Q %d 10.0.0.5" % tos_of(p.dscp)]


@pytest.mark.parametrize("host", [FakeHost(exc=subprocess.TimeoutExpired("ping", 5)),
                                  FakeHost(exc=OSError("gone")), FakeHost(out="")])
def test_probe_that_fails_returns_none_and_forgets_the_host(isp11, host):
    pool = publisher.HostPool(factory=lambda name: host)
    p = make_plan(isp11).probes[0]
    assert publisher.probe_link(pool, p) is None and pool.hosts == {}


def test_missing_mininet_host_does_not_crash(isp11):
    def no_host(name):
        raise RuntimeError("Mininet host %s not found" % name)
    pool = publisher.HostPool(factory=no_host)
    assert publisher.probe_link(pool, make_plan(isp11).probes[0]) is None


def test_collect_survives_a_crashing_worker_and_bad_counters(isp11):
    class Executor:
        def submit(self, fn, *args):
            return SimpleNamespace(result=lambda: (_ for _ in ()).throw(ValueError("boom")))

    def read_bytes(iface):
        raise OSError("gone")
    plan = make_plan(isp11)
    results, tx, down = publisher.collect(isp11, plan, None, Executor(), port_stats.all_ifaces(isp11),
                                          read_bytes=read_bytes, is_down=lambda i: False)
    assert set(results) == set(isp11.link_ids) and all(v is None for v in results.values())
    assert all(v is None for v in tx.values()) and down == set()


def test_capacity_cache_rereads_only_after_the_refresh_time(isp11):
    calls, clock = [], [0.0]
    cache = publisher.CapacityCache(isp11, refresh_s=5, reader=lambda i: calls.append(i) or 2.0,
                                    clock=lambda: clock[0])
    assert set(cache.get().values()) == {2.0} and len(calls) == 28
    clock[0] = 4.0
    cache.get()
    assert len(calls) == 28
    clock[0] = 5.0
    cache.get()
    assert len(calls) == 56


# --------------------------------------------------------------- overhead (task 6)
def test_overhead_numbers(isp11):
    a = overhead.analytic(isp11, count=10, interval_s=1.5)
    assert a["links_probed"] == 14 and a["probe_packets_per_s"] == pytest.approx(14 * 10 / 1.5)
    assert a["share_of_slowest_link_pct"] < 1


def test_more_probes_give_a_smaller_loss_error():
    rows = overhead.loss_accuracy(counts=(5, 50), losses=(5.0,), trials=300)
    assert rows[1]["mae_avg"] < rows[0]["mae_avg"]
