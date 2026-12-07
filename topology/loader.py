"""Topology loader: JSON file -> switches, hosts, links, ports.  OWNER: Simrah

The single place that turns data/topologies/*.json into the numbers the other parts need:
the Mininet builder (topology/isp_topo.py), the controller, monitoring and the routing
code all ask this module for port numbers and interface names, so they cannot disagree.

    topo = load_topology("data/topologies/isp11.json")     # or "isp11", or None (see below)
    topo.switches, topo.hosts, topo.links      # lists; items work as d["id"] and as d.id
    topo.port("s4", "s5")                      # port number on s4 facing s5
    topo.host_port("s4")                       # always 1
    topo.iface("s4", "s5")                     # "s4-eth4"  (Mininet naming)

PORT NUMBERING RULE (team decision, brief section 4.1)
  * port 1 of every switch is its host port. It is reserved even if the switch has no host.
  * core ports are 2, 3, 4... in the order the switch's links appear in the JSON file.
  * link ids are written lower-numbered switch first (s2-s4, never s4-s2).
  So the ORDER OF THE LINKS IN THE FILE IS PART OF THE FORMAT. Do not re-sort it.

load_topology(None) reads the environment variable NETRESCUE_TOPO (default "isp11").
A bare name such as "diamond" means data/topologies/<name>.json.

Pure Python (standard library only): usable without Mininet, Ryu or the routing package.
"""
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOPOLOGY_DIR = os.path.join(ROOT, "data", "topologies")
DEFAULT_TOPOLOGY = "isp11"
HOST_PORT = 1
FIRST_CORE_PORT = 2

_NUMBER = re.compile(r"^[a-z]+(\d+)$")


class Item(dict):
    """A dict whose keys can also be read as attributes: link["bw_mbps"] == link.bw_mbps."""

    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError:
            raise AttributeError(key) from None


def node_number(name):
    """4 for "s4" or "h4". Raises ValueError for names that are not letters + digits."""
    match = _NUMBER.match(str(name))
    if not match:
        raise ValueError("bad node name %r (expected letters followed by a number)" % (name,))
    return int(match.group(1))


def link_id(a, b):
    """Canonical link id: lower-numbered switch first ("s2-s4")."""
    a, b = (a, b) if node_number(a) <= node_number(b) else (b, a)
    return "%s-%s" % (a, b)


def resolve_path(name_or_path=None):
    """File path for None (NETRESCUE_TOPO or isp11), a bare name, or a path."""
    if name_or_path is None:
        name_or_path = os.environ.get("NETRESCUE_TOPO") or DEFAULT_TOPOLOGY
    name_or_path = str(name_or_path)
    if os.path.sep in name_or_path or name_or_path.endswith(".json"):
        if os.path.isabs(name_or_path) or os.path.exists(name_or_path):
            return name_or_path
        return os.path.join(ROOT, name_or_path)         # relative to the repository root
    return os.path.join(TOPOLOGY_DIR, name_or_path + ".json")


class Topology:
    """A validated topology. Build it with load_topology() (or Topology(dict) in tests)."""

    def __init__(self, data):
        if not isinstance(data, dict):
            raise ValueError("topology must be a JSON object")
        for key in ("switches", "hosts", "links"):
            if not isinstance(data.get(key), list):
                raise ValueError("topology needs a list '%s'" % key)
        self.name = data.get("name", "unnamed")
        self.switches = [Item(s) for s in data["switches"]]
        self.hosts = [Item(h) for h in data["hosts"]]
        self.links = [Item(l) for l in data["links"]]
        self._validate()

        self._ports = {}                    # (switch, neighbour switch) -> port
        self._link_by_id = {}
        self._link_by_pair = {}
        next_port = {s.id: FIRST_CORE_PORT for s in self.switches}
        for link in self.links:
            self._link_by_id[link.id] = link
            self._link_by_pair[frozenset((link.a, link.b))] = link
            for here, there in ((link.a, link.b), (link.b, link.a)):
                self._ports[(here, there)] = next_port[here]
                next_port[here] += 1
        self._host = {h.id: h for h in self.hosts}
        self._host_by_ip = {h.ip: h for h in self.hosts}
        self._neighbours = {s.id: [] for s in self.switches}
        for link in self.links:
            self._neighbours[link.a].append(link.b)
            self._neighbours[link.b].append(link.a)

    # ------------------------------------------------------------ validation
    def _validate(self):
        switch_ids = []
        for s in self.switches:
            if "id" not in s:
                raise ValueError("switch without an id: %r" % (dict(s),))
            node_number(s["id"])
            switch_ids.append(s["id"])
        if len(set(switch_ids)) != len(switch_ids):
            raise ValueError("duplicate switch id")
        known = set(switch_ids)

        host_ids, ips = [], []
        for h in self.hosts:
            for key in ("id", "switch", "ip"):
                if key not in h:
                    raise ValueError("host %r is missing '%s'" % (dict(h), key))
            if h["switch"] not in known:
                raise ValueError("host %s is attached to unknown switch %s" % (h["id"], h["switch"]))
            host_ids.append(h["id"])
            ips.append(h["ip"])
        if len(set(host_ids)) != len(host_ids):
            raise ValueError("duplicate host id")
        if len(set(ips)) != len(ips):
            raise ValueError("duplicate host ip")
        per_switch = {}
        for h in self.hosts:
            per_switch[h["switch"]] = per_switch.get(h["switch"], 0) + 1
        if any(n > 1 for n in per_switch.values()):
            raise ValueError("at most one host per switch (port 1 is the host port)")

        seen = set()
        for l in self.links:
            for key in ("id", "a", "b", "bw_mbps", "delay_ms"):
                if key not in l:
                    raise ValueError("link %r is missing '%s'" % (dict(l), key))
            if l["a"] not in known or l["b"] not in known or l["a"] == l["b"]:
                raise ValueError("link %s has bad endpoints" % l["id"])
            if l["id"] != link_id(l["a"], l["b"]) or l["a"] != l["id"].split("-")[0]:
                raise ValueError("link id %s must list the lower-numbered switch first and "
                                 "match a-b" % l["id"])
            if l["id"] in seen:
                raise ValueError("duplicate link %s" % l["id"])
            seen.add(l["id"])
            if not (isinstance(l["bw_mbps"], (int, float)) and l["bw_mbps"] > 0):
                raise ValueError("link %s needs bw_mbps > 0" % l["id"])
            if not (isinstance(l["delay_ms"], (int, float)) and l["delay_ms"] >= 0):
                raise ValueError("link %s needs delay_ms >= 0" % l["id"])

    # --------------------------------------------------- interface (brief 4.2)
    def port(self, a, b):
        """Port number on switch a facing switch b."""
        try:
            return self._ports[(a, b)]
        except KeyError:
            raise ValueError("%s and %s are not directly connected" % (a, b)) from None

    def host_port(self, sw):
        """Port of the switch's host: always 1."""
        if sw not in self._neighbours:
            raise ValueError("unknown switch %r" % (sw,))
        return HOST_PORT

    def iface(self, a, b):
        """Interface name on switch a facing switch b, Mininet style: "s4-eth4"."""
        return "%s-eth%d" % (a, self.port(a, b))

    # ---------------------------------------------------------------- extras
    @property
    def switch_ids(self):
        return [s.id for s in self.switches]

    @property
    def host_ids(self):
        return [h.id for h in self.hosts]

    @property
    def link_ids(self):
        return [l.id for l in self.links]

    def link(self, link_id_or_pair, other=None):
        """Link by id ("s4-s5"), or by its two switches: link("s5", "s4")."""
        if other is not None:
            found = self._link_by_pair.get(frozenset((link_id_or_pair, other)))
            if found is None:
                raise ValueError("no link between %s and %s" % (link_id_or_pair, other))
            return found
        try:
            return self._link_by_id[link_id_or_pair]
        except KeyError:
            raise ValueError("unknown link %r (known: %s)"
                             % (link_id_or_pair, ", ".join(self.link_ids))) from None

    def neighbours(self, sw):
        """Neighbouring switches, in link-file order."""
        try:
            return list(self._neighbours[sw])
        except KeyError:
            raise ValueError("unknown switch %r" % (sw,)) from None

    def host(self, host_id):
        try:
            return self._host[host_id]
        except KeyError:
            raise ValueError("unknown host %r" % (host_id,)) from None

    def host_switch(self, host_id):
        return self.host(host_id).switch

    def host_ip(self, host_id):
        return self.host(host_id).ip

    def host_at(self, switch):
        """The host attached to a switch, or None."""
        for h in self.hosts:
            if h.switch == switch:
                return h
        return None

    def host_by_ip(self, ip):
        try:
            return self._host_by_ip[ip]
        except KeyError:
            raise ValueError("no host has ip %r" % (ip,)) from None

    @staticmethod
    def dpid(sw):
        """OpenFlow datapath id Mininet gives switch "s4": the number 4."""
        return node_number(sw)

    def switch_for_dpid(self, dpid):
        """Switch name for a datapath id, or None if the topology has no such switch."""
        name = None
        for s in self.switches:
            if node_number(s.id) == dpid:
                name = s.id
        return name


def load_topology(name_or_path=None):
    """Load and validate a topology file. See the module docstring for the accepted forms."""
    path = resolve_path(name_or_path)
    with open(path, encoding="utf-8") as f:
        return Topology(json.load(f))
