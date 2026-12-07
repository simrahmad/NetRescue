"""Tests for topology/scenarios/*.sh using a fake `tc` and `ip` (no root, no Mininet).

The fake tc keeps the state of a Mininet-TCLink-like interface:
    qdisc htb 5: root ... / qdisc netem 10: parent 5:1 limit 1000 delay 5ms
    class htb 5:1 root ... rate 20Mbit ceil 20Mbit
Every interface starts with the delay and rate of its link in the topology JSON
(defaults.json is written by the fixture), so "clear" must restore the JSON values.
The scripts work on isp11 by default (link s4-s5); the diamond is tested too.
OWNER: Zainab
"""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import textwrap

import pytest

from routing.topo import load_topology

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCEN = os.path.join(ROOT, "topology", "scenarios")

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")

FAKE_TC = textwrap.dedent('''\
    #!/usr/bin/env python3
    import json, os, sys
    state_file = os.path.join(os.environ["FAKE_DIR"], "tc_state.json")
    log = open(os.path.join(os.environ["FAKE_DIR"], "calls.log"), "a")
    log.write("tc " + " ".join(sys.argv[1:]) + "\\n"); log.close()
    st = json.load(open(state_file))
    defaults = json.load(open(os.path.join(os.environ["FAKE_DIR"], "defaults.json")))
    a = sys.argv[1:]
    dev = a[a.index("dev") + 1] if "dev" in a else None
    dflt = defaults.get(dev, {"delay": 5, "rate": 10})
    d = st.setdefault(dev, {"netem": "qdisc netem 10: parent 5:1 limit 1000 delay %sms" % dflt["delay"],
                            "htb": True, "rate": "%sMbit" % dflt["rate"]})
    def save(): json.dump(st, open(state_file, "w"))
    if a[:2] == ["qdisc", "show"]:
        if d["htb"]: print("qdisc htb 5: root refcnt 2 r2q 10 default 0x1")
        if d["netem"]: print(d["netem"])
        else: print("qdisc noqueue 0: root refcnt 2")
    elif a[:2] == ["class", "show"]:
        if d["htb"]: print("class htb 5:1 root prio 0 rate %s ceil %s burst 15Kb" % (d["rate"], d["rate"]))
    elif a[:2] == ["qdisc", "change"] or a[:2] == ["qdisc", "replace"]:
        i = a.index("netem")
        parent = "root" if "root" in a[:i] else a[a.index("parent") + 1]
        handle = a[a.index("handle") + 1] if "handle" in a else "8001:"
        if a[1] == "change" and not d["netem"]:
            sys.exit("RTNETLINK answers: Invalid argument")
        d["netem"] = "qdisc netem %s %s %s" % (handle, "root" if parent == "root" else "parent " + parent, " ".join(a[i + 1:]))
        save()
    elif a[:2] == ["qdisc", "del"]:
        d["netem"] = ""; save()
    elif a[:2] == ["class", "change"]:
        assert a[a.index("classid") + 1] == "5:1" and a[a.index("parent") + 1] == "5:"
        d["rate"] = a[a.index("rate") + 1]; save()
    else:
        sys.exit("unsupported fake tc call: %r" % a)
''')

FAKE_IP = textwrap.dedent('''\\
    #!/usr/bin/env bash
    echo "ip $*" >> "$FAKE_DIR/calls.log"
    for missing in $FAKE_MISSING; do
      [[ " $* " == *" $missing "* ]] && exit 1
    done
    exit 0
''').replace("\\\\", "\\")


def _defaults(topology):
    """{interface: {"delay": ms, "rate": mbit}} for both ends of every link."""
    topo = load_topology(topology)
    out = {}
    for l in topo.links:
        for a, b in ((l["a"], l["b"]), (l["b"], l["a"])):
            out[topo.iface(a, b)] = {"delay": l["delay_ms"], "rate": l["bw_mbps"]}
    return out


@pytest.fixture()
def env(tmp_path):
    fake = tmp_path / "fake"
    fake.mkdir()
    for name, body in (("tc", FAKE_TC), ("ip", FAKE_IP)):
        p = fake / name
        p.write_text(body)
        p.chmod(p.stat().st_mode | stat.S_IEXEC)
    (fake / "tc_state.json").write_text("{}")
    (fake / "defaults.json").write_text(json.dumps(_defaults("isp11")))
    e = dict(os.environ, FAKE_DIR=str(fake), TC=str(fake / "tc"), IP=str(fake / "ip"),
             NR_SKIP_ROOT_CHECK="1", NR_STATE_DIR=str(tmp_path / "state"), FAKE_MISSING="",
             NR_PYTHON=sys.executable)
    e.pop("NETRESCUE_LINK", None)
    e.pop("NETRESCUE_LINKS", None)
    e.pop("NR_TOPOLOGY", None)
    e["_fake"] = str(fake)
    return e


@pytest.fixture()
def diamond(env):
    """The same fake network, scripts pointed at the old 4-switch topology and link s1-s2."""
    env["NR_TOPOLOGY"] = "diamond"
    env["NETRESCUE_LINK"] = "s1-s2"
    with open(os.path.join(env["_fake"], "defaults.json"), "w") as f:
        json.dump(_defaults("diamond"), f)          # same interface names, different values
    return env


def sh(env, script, *args, **extra):
    e = dict(env, **extra)
    return subprocess.run(["bash", os.path.join(SCEN, script), *args], env=e,
                          capture_output=True, text=True)


DATA, PEER = "s4-eth4", "s5-eth2"       # link s4-s5 of isp11 (the default link)


def netem(env, dev=DATA):
    out = subprocess.run([env["TC"], "qdisc", "show", "dev", dev], env=env,
                         capture_output=True, text=True).stdout
    return [l for l in out.splitlines() if l.startswith("qdisc netem")][0]


def rate(env, dev=DATA):
    out = subprocess.run([env["TC"], "class", "show", "dev", dev], env=env,
                         capture_output=True, text=True).stdout
    return re.search(r"rate (\S+)", out).group(1)


def calls(env):
    return open(os.path.join(env["_fake"], "calls.log")).read()


# ------------------------------------------------------------------ delay
def test_delay_add_and_clear_restore_original(env):
    r = sh(env, "delay.sh", "add", "100ms")
    assert r.returncode == 0, r.stderr
    assert "delay 105ms" in netem(env)                      # s4-s5 has 5 ms in the JSON
    assert "parent 5:1 handle 10: netem" in calls(env)      # changed in place, not added
    assert "dev %s " % DATA in calls(env)                   # interface comes from the topology
    assert re.match(r"EVENT \d+\.\d+ delay_add s4-s5 ", r.stdout)
    assert sh(env, "delay.sh", "clear").returncode == 0
    assert "delay 5ms" in netem(env) and "loss" not in netem(env)


def test_delay_units_and_repeat_do_not_accumulate(env):
    sh(env, "delay.sh", "add", "0.1s")
    sh(env, "delay.sh", "add", "50ms")           # replaces, not 5+100+50
    assert "delay 55ms" in netem(env)


# ------------------------------------------------------------------- loss
def test_loss_keeps_delay_and_delay_keeps_loss(env):
    assert sh(env, "loss.sh", "add", "5%").returncode == 0
    n = netem(env)
    assert "loss 5%" in n and "delay 5ms" in n and "limit 1000" in n
    sh(env, "delay.sh", "add", "40ms")
    n = netem(env)
    assert "delay 45ms" in n and "loss 5%" in n
    sh(env, "loss.sh", "clear")
    n = netem(env)
    assert "loss" not in n and "delay 45ms" in n   # delay scenario untouched
    sh(env, "delay.sh", "clear")
    assert "delay 5ms" in netem(env)


def test_loss_without_percent_sign_and_validation(env):
    assert sh(env, "loss.sh", "add", "2.5").returncode == 0
    assert "loss 2.5%" in netem(env)
    for bad in ("abc", "150%", "-3"):
        r = sh(env, "loss.sh", "add", bad)
        assert r.returncode != 0 and "ERROR" in r.stderr or r.returncode == 2


# -------------------------------------------------------------- bandwidth
def test_bandwidth_changes_htb_class_and_restores(env):
    assert sh(env, "bandwidth.sh", "add", "2mbit").returncode == 0
    assert rate(env) == "2mbit"
    assert "tbf" not in calls(env)
    sh(env, "bandwidth.sh", "clear")
    assert rate(env) == "20mbit"                   # bw_mbps of s4-s5 in the JSON


def test_bandwidth_validation(env):
    for bad in ("2", "fast", "2mbps"):
        assert sh(env, "bandwidth.sh", "add", bad).returncode != 0
    assert rate(env) == "20Mbit"


# ---------------------------------------------------------------- link_fail
def test_link_fail_brings_both_ends_down_and_up(env):
    r = sh(env, "link_fail.sh", "down")
    assert r.returncode == 0, r.stderr
    log = calls(env)
    assert "link set dev %s down" % DATA in log and "link set dev %s down" % PEER in log
    assert re.match(r"EVENT \d+\.\d+ link_down s4-s5 ", r.stdout)
    r = sh(env, "link_fail.sh", "up")
    assert "link set dev %s up" % DATA in calls(env) and "link_up" in r.stdout


# ---------------------------------------------------------------- multi_fail
def test_multi_fail_takes_s4_s5_and_s5_s7_down_and_up(env):
    r = sh(env, "multi_fail.sh", "down")
    assert r.returncode == 0, r.stderr
    log = calls(env)
    for dev in ("s4-eth4", "s5-eth2", "s5-eth4", "s7-eth2"):      # both ends of both links
        assert "link set dev %s down" % dev in log, dev
    events = [l for l in r.stdout.splitlines() if l.startswith("EVENT")]
    assert [e.split()[2:4] for e in events] == [["link_down", "s4-s5"], ["link_down", "s5-s7"]]
    assert all(re.match(r"EVENT \d+\.\d+ link_down ", e) for e in events)
    r = sh(env, "multi_fail.sh", "up")
    assert [l.split()[2] for l in r.stdout.splitlines()] == ["link_up", "link_up"]
    assert "link set dev s7-eth2 up" in calls(env)


def test_multi_fail_links_from_env_and_validated_before_anything_changes(env):
    r = sh(env, "multi_fail.sh", "down", NETRESCUE_LINKS="s1-s2 s2-s3 s3-s6")
    assert r.returncode == 0 and r.stdout.count("link_down") == 3
    open(os.path.join(env["_fake"], "calls.log"), "w").close()
    r = sh(env, "multi_fail.sh", "down", NETRESCUE_LINKS="s4-s5 s5-s99")
    assert r.returncode != 0 and "unknown link 's5-s99'" in r.stderr
    assert "link set" not in calls(env)                     # nothing was touched
    assert sh(env, "multi_fail.sh", "down", NETRESCUE_LINKS="  ").returncode != 0


def test_multi_fail_status_and_usage(env):
    assert sh(env, "multi_fail.sh", "status").returncode == 0
    assert "link set" not in calls(env)
    assert sh(env, "multi_fail.sh").returncode == 2
    assert sh(env, "multi_fail.sh", "bogus").returncode == 2


# ------------------------------------------------ other links, other topology
def test_values_come_from_the_json_for_every_link(env):
    """Link s3-s6 (12 ms, 10 Mbit) and s9-s10 (5 ms, 10 Mbit): different from s4-s5."""
    topo = load_topology("isp11")
    for link, delay, mbit in (("s3-s6", 12, 10), ("s9-s10", 5, 10), ("s1-s2", 11, 20)):
        a, b = link.split("-")
        dev = topo.iface(a, b)
        sh(env, "delay.sh", "add", "100ms", NETRESCUE_LINK=link)
        assert "delay %dms" % (delay + 100) in netem(env, dev), link
        sh(env, "delay.sh", "clear", NETRESCUE_LINK=link)
        assert "delay %dms" % delay in netem(env, dev), link
        sh(env, "bandwidth.sh", "add", "1mbit", NETRESCUE_LINK=link)
        sh(env, "bandwidth.sh", "clear", NETRESCUE_LINK=link)
        assert rate(env, dev) == "%dmbit" % mbit, link
        r = sh(env, "link_fail.sh", "down", NETRESCUE_LINK=link)
        assert "link set dev %s down" % dev in calls(env) and "link set dev %s down" % topo.iface(b, a) in calls(env)
        assert " link_down %s " % link in r.stdout


def test_unknown_link_is_rejected_with_the_list_of_known_links(env):
    for script, arg in (("delay.sh", "add"), ("link_fail.sh", "down"), ("bandwidth.sh", "clear")):
        r = sh(env, script, arg, "10ms" if script == "delay.sh" else "", NETRESCUE_LINK="s9-s9") \
            if script == "delay.sh" else sh(env, script, arg, NETRESCUE_LINK="s9-s9")
        assert r.returncode != 0 and "unknown link 's9-s9'" in r.stderr and "s4-s5" in r.stderr
    assert sh(env, "link_fail.sh", "down", NETRESCUE_LINK="s5-s4").returncode != 0   # not canonical


def test_diamond_topology_still_works(diamond):
    sh(diamond, "delay.sh", "add", "100ms")
    assert "delay 105ms" in netem(diamond, "s1-eth2")
    sh(diamond, "delay.sh", "clear")
    sh(diamond, "bandwidth.sh", "add", "2mbit")
    assert rate(diamond, "s1-eth2") == "2mbit"
    sh(diamond, "bandwidth.sh", "clear")
    assert rate(diamond, "s1-eth2") == "10mbit"
    sh(diamond, "link_fail.sh", "down")
    assert "link set dev s1-eth2 down" in calls(diamond) and "link set dev s2-eth2 down" in calls(diamond)
    sh(diamond, "delay.sh", "add", "10ms", NETRESCUE_LINK="s1-s3")          # the slow branch
    assert "delay 22ms" in netem(diamond, "s1-eth3")
    sh(diamond, "bandwidth.sh", "add", "1mbit", NETRESCUE_LINK="s3-s4")
    sh(diamond, "bandwidth.sh", "clear", NETRESCUE_LINK="s3-s4")
    assert rate(diamond, "s3-eth3") == "5mbit"          # s3: port 2 = s1, port 3 = s4
    assert sh(diamond, "delay.sh", "add", "1ms", NETRESCUE_LINK="s4-s5").returncode != 0   # not in diamond


# ------------------------------------------------------------ general behaviour
def test_missing_interface_gives_helpful_error(env):
    r = sh(env, "delay.sh", "add", "10ms", FAKE_MISSING=DATA)
    assert r.returncode != 0 and "Is Mininet running" in r.stderr


def test_usage_errors(env):
    for script in ("delay.sh", "loss.sh", "bandwidth.sh", "link_fail.sh"):
        assert sh(env, script).returncode == 2
        assert sh(env, script, "bogus").returncode == 2


def test_requires_root_when_check_enabled(env):
    if os.geteuid() == 0:
        pytest.skip("running as root")
    r = sh(env, "delay.sh", "add", "10ms", NR_SKIP_ROOT_CHECK="0")
    assert r.returncode != 0 and "must run as root" in r.stderr


def test_clear_all_restores_every_link_to_the_json_values(env):
    topo = load_topology("isp11")
    for link in ("s4-s5", "s5-s7", "s3-s6"):
        sh(env, "delay.sh", "add", "100ms", NETRESCUE_LINK=link)
        sh(env, "loss.sh", "add", "5%", NETRESCUE_LINK=link)
        sh(env, "bandwidth.sh", "add", "2mbit", NETRESCUE_LINK=link)
    sh(env, "multi_fail.sh", "down")
    r = sh(env, "clear_all.sh")
    assert r.returncode == 0, r.stderr
    log = calls(env)
    for l in topo.links:
        dev_a, dev_b = topo.iface(l["a"], l["b"]), topo.iface(l["b"], l["a"])
        n = netem(env, dev_a)
        assert "delay %gms" % l["delay_ms"] in n and "loss" not in n, l["id"]
        assert rate(env, dev_a) == "%gmbit" % l["bw_mbps"] or rate(env, dev_a) == "%gMbit" % l["bw_mbps"], l["id"]
        assert "link set dev %s up" % dev_a in log and "link set dev %s up" % dev_b in log, l["id"]
    assert r.stdout.count(" link_up ") == 14


def test_netem_created_when_link_has_none(env):
    p = os.path.join(env["_fake"], "tc_state.json")
    json.dump({DATA: {"netem": "", "htb": False, "rate": ""}}, open(p, "w"))
    assert sh(env, "loss.sh", "add", "3%").returncode == 0
    assert "loss 3%" in netem(env) and "delay 5ms" in netem(env)


# ---------------------------------------------- consistency with the topology
def test_topo_info_agrees_with_the_topology_loader_for_every_link():
    """The scripts get interface names from topo_info.py; it must match routing.topo."""
    helper = os.path.join(SCEN, "topo_info.py")
    for name in ("isp11", "diamond"):
        topo = load_topology(name)
        listed = subprocess.run([sys.executable, helper, "--topology", name, "links"],
                                capture_output=True, text=True, check=True).stdout.split()
        assert listed == topo.link_ids
        for l in topo.links:
            out = subprocess.run([sys.executable, helper, "--topology", name, "link", l["id"]],
                                 capture_output=True, text=True, check=True).stdout
            got = dict(line.split("=", 1) for line in out.splitlines())
            assert got == {"NR_IF_DATA": topo.iface(l["a"], l["b"]),
                           "NR_IF_PEER": topo.iface(l["b"], l["a"]),
                           "NR_BASE_DELAY_MS": "%g" % l["delay_ms"],
                           "NR_BASE_RATE_MBIT": "%g" % l["bw_mbps"]}


def test_topo_info_errors_and_custom_topology_path(tmp_path):
    helper = os.path.join(SCEN, "topo_info.py")
    bad = subprocess.run([sys.executable, helper, "link", "s1-s99"], capture_output=True, text=True)
    assert bad.returncode == 1 and "ERROR: unknown link" in bad.stderr
    missing = subprocess.run([sys.executable, helper, "--topology", "nope", "links"],
                             capture_output=True, text=True)
    assert missing.returncode == 1 and "ERROR" in missing.stderr
    custom = {"name": "t", "switches": [{"id": "s1"}, {"id": "s2"}], "hosts": [],
              "links": [{"id": "s1-s2", "a": "s1", "b": "s2", "bw_mbps": 2.5, "delay_ms": 0.5}]}
    path = tmp_path / "t.json"
    path.write_text(json.dumps(custom))
    out = subprocess.run([sys.executable, helper, "--topology", str(path), "link", "s1-s2"],
                         capture_output=True, text=True, check=True).stdout
    assert "NR_BASE_RATE_MBIT=2.5" in out and "NR_BASE_DELAY_MS=0.5" in out
