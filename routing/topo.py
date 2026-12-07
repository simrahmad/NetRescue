"""Minimal topology reader for the routing code.  OWNER: Zainab Fatima

Reads data/topologies/*.json (schema: data/topologies/README.md) and offers the
same interface as the shared loader described in the Week 2 brief, section 4.2:

    topo = load_topology("data/topologies/isp11.json")
    topo.switches, topo.hosts, topo.links     # links: id, a, b, bw_mbps, delay_ms
    topo.port(a, b)                           # port number on switch a facing switch b
    topo.host_port(sw)                        # always 1
    topo.iface(a, b)                          # e.g. "s4-eth4"

WHY THIS FILE EXISTS: the routing engine, the benchmark and the scenario scripts
must run without Mininet and without waiting for topology/loader.py (Simrah).
Both readers follow the same port rule, and tests/test_routing_topology.py checks
that they agree as soon as topology/loader.py exists. The routing engine only
needs the attributes above, so it accepts either object.

Port rule (brief, section 4.1): on every switch port 1 is its host port (reserved
even when the switch has no host, which keeps the rule uniform); core ports are
2, 3, 4... in the order the switch's links appear in the JSON file.
"""
import json
import os
import re

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TOPOLOGY_DIR = os.path.join(_ROOT, "data", "topologies")
HOST_PORT = 1


def _number(name):
    match = re.search(r"(\d+)$", name)
    return int(match.group(1)) if match else None


def canonical_link_id(a, b):
    """Lower-numbered switch first: ("s4", "s2") -> "s2-s4"."""
    na, nb = _number(a), _number(b)
    if na is not None and nb is not None:
        a, b = (a, b) if na <= nb else (b, a)
    else:
        a, b = sorted((a, b))
    return "%s-%s" % (a, b)


def topology_path(name_or_path):
    """'isp11' -> <repo>/data/topologies/isp11.json; an existing path is returned as is."""
    if os.path.exists(name_or_path):
        return name_or_path
    candidate = os.path.join(TOPOLOGY_DIR, name_or_path)
    if not candidate.endswith(".json"):
        candidate += ".json"
    return candidate


class Topology:
    """A validated topology. Build it with load_topology() or Topology(dict)."""

    def __init__(self, data):
        self.name = data.get("name", "unnamed")
        self.switches = [dict(s) for s in data["switches"]]
        self.hosts = [dict(h) for h in data["hosts"]]
        self.links = [dict(l) for l in data["links"]]
        self._validate()
        self._ports = {}       # (switch, neighbour) -> port number
        self._link_by_id = {}
        next_port = {s["id"]: HOST_PORT + 1 for s in self.switches}
        for link in self.links:
            self._link_by_id[link["id"]] = link
            for here, there in ((link["a"], link["b"]), (link["b"], link["a"])):
                self._ports[(here, there)] = next_port[here]
                next_port[here] += 1

    # -- validation ---------------------------------------------------------
    def _validate(self):
        ids = [s["id"] for s in self.switches]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate switch id")
        switch_ids = set(ids)
        host_ids = [h["id"] for h in self.hosts]
        if len(set(host_ids)) != len(host_ids):
            raise ValueError("duplicate host id")
        for h in self.hosts:
            if h["switch"] not in switch_ids:
                raise ValueError("host %s is attached to unknown switch %s" % (h["id"], h["switch"]))
        seen = set()
        for l in self.links:
            for key in ("id", "a", "b", "bw_mbps", "delay_ms"):
                if key not in l:
                    raise ValueError("link %r is missing '%s'" % (l, key))
            if l["a"] not in switch_ids or l["b"] not in switch_ids or l["a"] == l["b"]:
                raise ValueError("link %s has bad endpoints" % l["id"])
            if l["id"] != canonical_link_id(l["a"], l["b"]) or l["a"] != l["id"].split("-")[0]:
                raise ValueError("link id %s must be lower-numbered switch first and match a-b" % l["id"])
            if l["id"] in seen:
                raise ValueError("duplicate link %s" % l["id"])
            seen.add(l["id"])
            if not l["bw_mbps"] > 0 or l["delay_ms"] < 0:
                raise ValueError("link %s needs bw_mbps > 0 and delay_ms >= 0" % l["id"])

    # -- interface of the brief (section 4.2) -------------------------------
    def port(self, a, b):
        """Port number on switch a facing switch b."""
        try:
            return self._ports[(a, b)]
        except KeyError:
            raise ValueError("%s and %s are not connected" % (a, b)) from None

    def host_port(self, sw):
        if sw not in {s["id"] for s in self.switches}:
            raise ValueError("unknown switch %r" % (sw,))
        return HOST_PORT

    def iface(self, a, b):
        """Interface name on switch a facing switch b, Mininet style: s4-eth4."""
        return "%s-eth%d" % (a, self.port(a, b))

    # -- extras used by routing and the scenario scripts ---------------------
    @property
    def switch_ids(self):
        return [s["id"] for s in self.switches]

    @property
    def link_ids(self):
        return [l["id"] for l in self.links]

    def link(self, link_id):
        try:
            return self._link_by_id[link_id]
        except KeyError:
            raise ValueError("unknown link %r (known: %s)" % (link_id, ", ".join(self.link_ids))) from None

    def host_switch(self, host_id):
        for h in self.hosts:
            if h["id"] == host_id:
                return h["switch"]
        raise ValueError("unknown host %r" % (host_id,))

    def neighbours(self, sw):
        return [l["b"] if l["a"] == sw else l["a"]
                for l in self.links if sw in (l["a"], l["b"])]


def load_topology(name_or_path="isp11"):
    """Load and validate a topology JSON file ('isp11', 'diamond' or a path)."""
    with open(topology_path(name_or_path), encoding="utf-8") as f:
        return Topology(json.load(f))
