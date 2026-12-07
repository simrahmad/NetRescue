"""Tests for controller/dev_feed.py: the fake metrics source used before live monitoring."""
import json

import pytest

from controller import dev_feed
from controller.core import validate_snapshot
from topology.loader import load_topology


@pytest.fixture(scope="module")
def isp():
    return load_topology("isp11")


def by_link(snap):
    return {l["link"]: l for l in snap["links"]}


def test_normal_snapshot_has_one_healthy_entry_per_link(isp):
    snap = dev_feed.snapshot("normal", isp, now="2026-12-07T10:00:00Z")
    assert snap["timestamp"] == "2026-12-07T10:00:00Z" and len(snap["links"]) == 14
    validate_snapshot(isp, snap)
    for l in snap["links"]:
        link = isp.link(l["link"])
        assert l["status"] == "up" and l["loss_pct"] == 0 and l["capacity_mbps"] == link.bw_mbps
        assert l["latency_ms"] == 2 * link.delay_ms and 0 <= l["util"] <= 1
    assert dev_feed.snapshot("recover", isp)["links"] == dev_feed.snapshot("normal", isp)["links"]


def test_congest_and_fail_hit_s4_s5_only(isp):
    hit = by_link(dev_feed.snapshot("congest", isp))["s4-s5"]
    assert hit["status"] == "congested" and hit["loss_pct"] > 4 and hit["util"] > 0.9
    assert hit["latency_ms"] > 100
    down = by_link(dev_feed.snapshot("fail", isp))
    assert down["s4-s5"]["status"] == "down" and down["s4-s5"]["latency_ms"] is None
    assert sum(l["status"] == "down" for l in down.values()) == 1
    multi = by_link(dev_feed.snapshot("multi_fail", isp))
    assert {k for k, v in multi.items() if v["status"] == "down"} == {"s4-s5", "s5-s7"}


def test_fault_link_defaults_per_topology_and_can_be_chosen(isp):
    d = load_topology("diamond")
    assert dev_feed.fault_link(isp) == "s4-s5" and dev_feed.fault_link(d) == "s1-s2"
    assert by_link(dev_feed.snapshot("fail", isp, "s2-s4"))["s2-s4"]["status"] == "down"
    with pytest.raises(ValueError):
        dev_feed.fault_link(isp, "s1-s9")
    with pytest.raises(ValueError, match="multi_fail needs"):
        dev_feed.snapshot("multi_fail", d)
    with pytest.raises(ValueError, match="unknown scenario"):
        dev_feed.snapshot("flood", isp)


def test_command_line_writes_the_file_atomically(tmp_path, capsys):
    out = tmp_path / "feed.json"
    dev_feed.main(["congest", "--file", str(out), "--topo", "isp11"])
    snap = json.loads(out.read_text())
    assert by_link(snap)["s4-s5"]["status"] == "congested"
    assert not (tmp_path / "feed.json.tmp").exists()
    assert "congest" in capsys.readouterr().out
