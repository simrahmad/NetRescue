"""Where the dashboard gets its data: mock, replay of a recorded run, or the live controller.  OWNER: M4

All three offer the same methods, so the Flask routes do not care which one is active:

    source.kind            "mock" | "replay" | "live"
    source.label           short text for the page ("MOCK DATA", "REPLAY (simulated recording)", "LIVE")
    source.simulated       True when nothing here is measured (mock, replay): the page shows it in the header
    source.topology()  source.metrics()  source.current_route()  source.events()
    source.get_mode()  source.set_mode(name, params=None)

Methods raise SourceError (message = text to show) when data cannot be provided, never anything else.
Time comes from an injectable clock, so the tests do not sleep.
"""
import copy
import json
import random
import time

MODES = ("hopcount", "ospf_static", "latency_only", "adaptive")
ALIASES = {"baseline": "hopcount"}


class SourceError(Exception):
    pass


def canonical_mode(name):
    name = ALIASES.get(name, name)
    if name not in MODES:
        raise SourceError("unknown router %r (choose from %s)" % (name, ", ".join(MODES)))
    return name


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as exc:
        raise SourceError("cannot read %s: %s" % (path, exc)) from exc


def _as_list(route):
    return route if isinstance(route, list) else [route]


def normalise_route(route):
    """Accept the v2 list or a week-1 single object; always return a list of route objects with `links`."""
    out = []
    for r in _as_list(route):
        r = dict(r)
        r.setdefault("flow", "F1")
        r.setdefault("links", [])
        r.setdefault("path", r.get("path") or [])
        out.append(r)
    return out


def jitter_metrics(metrics, rng):
    """Small random changes so the live charts move in mock mode."""
    m = copy.deepcopy(metrics)
    for l in m["links"]:
        if l.get("status") == "down":
            continue
        if isinstance(l.get("latency_ms"), (int, float)):
            l["latency_ms"] = round(max(0.1, l["latency_ms"] * rng.uniform(0.95, 1.05)), 1)
        l["util"] = round(min(1.0, max(0.0, (l.get("util") or 0) + rng.uniform(-0.02, 0.02))), 3)
        l["throughput_mbps"] = round(l["util"] * l.get("capacity_mbps", 0), 2)
    return m


def link_ids_of(switches):
    return ["-".join(sorted((a, b), key=lambda x: int(x[1:]))) for a, b in zip(switches, switches[1:])]


def explain_links(switches, metrics):
    """`links` entries (cost terms of a path) from a metrics snapshot, for sources that have no controller.
    Uses the project's own cost model (routing/cost.py) so the mock shows the real formula."""
    from routing.cost import cost_breakdown
    by_link = {l["link"]: l for l in metrics["links"]}
    out = []
    for link in link_ids_of(switches):
        if link not in by_link:
            out.append({"link": link, "router_cost": None, "status": "unmeasured", "latency_term": None,
                        "loss_term": None, "util_term": None, "cost": None})
            continue
        t = cost_breakdown(by_link[link])
        down = t["status"] == "down"
        out.append({"link": link, "router_cost": None if down else round(t["cost"], 4), "status": t["status"],
                    "latency_term": round(t["latency_term"], 4), "loss_term": round(t["loss_term"], 4),
                    "util_term": round(t["util_term"], 4), "cost": None if down else round(t["cost"], 4)})
    return out


class MockSource:
    kind, simulated = "mock", True
    label = "MOCK DATA (simulated)"

    def __init__(self, mock_file, clock=time.time, jitter=True, seed=None):
        self.data, self.clock, self.jitter = _read_json(mock_file), clock, jitter
        self.rng = random.Random(seed)
        self.start = clock()
        self.mode = (normalise_route(self.data["current_route"])[0].get("mode")) or "adaptive"
        self.switch_every = 12.0                       # seconds between the simulated reroutes of F1
        self._base = normalise_route(self.data["current_route"])
        self._alt = self._alternative(self._base[0])

    # -- a second path for F1 so a route change is visible in mock mode -------------------------
    def _alternative(self, route):
        """Shortest switch path of the flow that avoids the second link of its current path (BFS)."""
        topo = self.data["topology"]
        sw = route.get("switches") or [n for n in route["path"] if n.startswith("s")]
        if len(sw) < 3:
            return None
        banned = {frozenset(sw[1:3])}
        adj = {}
        for l in topo["links"]:
            if l.get("routed", True) and l["a"].startswith("s") and l["b"].startswith("s"):
                if frozenset((l["a"], l["b"])) not in banned:
                    adj.setdefault(l["a"], []).append(l["b"])
                    adj.setdefault(l["b"], []).append(l["a"])
        prev, queue = {sw[0]: None}, [sw[0]]
        for node in queue:
            for nxt in sorted(adj.get(node, [])):
                if nxt not in prev:
                    prev[nxt] = node
                    queue.append(nxt)
        if sw[-1] not in prev:
            return None
        path, node = [], sw[-1]
        while node:
            path.append(node)
            node = prev[node]
        return path[::-1]

    def _phase(self):
        """(rerouted, number of reroutes so far): F1 is on its alternative every second 12 s period."""
        n = int((self.clock() - self.start) // self.switch_every)
        return (n % 2 == 1) and self._alt is not None, n

    def topology(self):
        return copy.deepcopy(self.data["topology"])

    def metrics(self):
        m = copy.deepcopy(self.data["metrics"])
        m["timestamp"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock()))
        if self.jitter:
            m = jitter_metrics(m, self.rng)
        rerouted, _ = self._phase()
        banned = "-".join(sorted(self._base[0]["switches"][1:3], key=lambda s: int(s[1:]))) if self._base[0].get("switches") else None
        for l in m["links"]:
            if rerouted and l["link"] == banned:                 # the abandoned link looks congested
                l.update(status="congested", util=0.93, loss_pct=4.2, latency_ms=(l.get("latency_ms") or 10) * 4)
        return m

    def current_route(self):
        routes = copy.deepcopy(self._base)
        rerouted, n = self._phase()
        routes[0]["route_changes"] = n
        routes[0]["mode"] = self.mode
        for r in routes:
            r["mode"] = self.mode
        if rerouted:
            sw = self._alt
            routes[0].update(switches=sw, path=[routes[0]["src"]] + sw + [routes[0]["dst"]], path_name="-".join(sw))
        metrics = self.metrics()
        for r in routes:
            r["links"] = explain_links(r.get("switches") or [x for x in r["path"] if x.startswith("s")], metrics)
            r["cost"] = round(sum(l["cost"] or 0 for l in r["links"]), 4)
        return routes

    def events(self):
        events = copy.deepcopy(self.data["events"])
        rerouted, n = self._phase()
        last = max((e["id"] for e in events), default=0)
        for k in range(1, n + 1):
            to_alt = k % 2 == 1
            when = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.start + k * self.switch_every))
            events.append({"id": last + k, "timestamp": when, "type": "route_change", "flow": "F1",
                           "from_path": "primary" if to_alt else "alternative", "to_path": "alternative" if to_alt else "primary",
                           "reason": "simulated reroute (mock data)"})
        return events

    def get_mode(self):
        return {"mode": self.mode, "modes": list(MODES), "params": {}, "route_changes": self._phase()[1]}

    def set_mode(self, name, params=None):
        self.mode = canonical_mode(name)
        self.start = self.clock()                                 # like the controller: a mode set starts a fresh run
        return self.get_mode()


class ReplaySource:
    """Plays data/demo_run.json (a SIMULATED recording) in a loop. Selecting a router only changes the label:
    the recording is one run of one router and is not re-simulated."""
    kind, simulated = "replay", True
    label = "REPLAY (simulated recording)"

    def __init__(self, replay_file, clock=time.time, speed=1.0):
        self.data = _read_json(replay_file)
        if not self.data.get("frames"):
            raise SourceError("%s has no frames" % replay_file)
        self.clock, self.speed, self.start = clock, speed, clock()
        self.mode = self.data.get("router", "adaptive")

    @property
    def note(self):
        return self.data.get("note", "")

    def frame(self):
        frames, step = self.data["frames"], self.data.get("interval_s", 1.5)
        elapsed = max(0.0, (self.clock() - self.start) * self.speed)
        index = int(elapsed // step) % len(frames)
        return frames[index], elapsed % (frames[-1]["t"] + step)

    def position(self):
        f, _ = self.frame()
        return {"t": f["t"], "duration": self.data["frames"][-1]["t"]}

    def topology(self):
        return copy.deepcopy(self.data["topology"])

    def metrics(self):
        return copy.deepcopy(self.frame()[0]["metrics"])

    def current_route(self):
        routes = normalise_route(copy.deepcopy(self.frame()[0]["current_route"]))
        for r in routes:
            r["mode"] = self.mode
        return routes

    def events(self):
        return copy.deepcopy(self.frame()[0]["events"])

    def get_mode(self):
        return {"mode": self.mode, "modes": list(MODES), "params": {}, "route_changes":
                sum(r.get("route_changes", 0) for r in self.frame()[0]["current_route"])}

    def set_mode(self, name, params=None):
        self.mode = canonical_mode(name)
        return self.get_mode()


class LiveSource:
    kind, simulated = "live", False
    label = "LIVE"

    def __init__(self, base_url, http=None, timeout=2.0):
        self.base, self.timeout, self._http = base_url.rstrip("/"), timeout, http

    def _request(self, method, path, body=None):
        http = self._http
        if http is None:
            import requests as http                              # only needed in live mode
        try:
            resp = http.request(method, self.base + path, json=body, timeout=self.timeout)
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            cause = type(exc).__name__ if "Max retries" in str(exc) or "Connection" in str(exc) else str(exc)[:100]
            raise SourceError("controller at %s is not reachable (%s)" % (self.base, cause)) from exc

    def topology(self):
        return self._request("GET", "/topology")

    def metrics(self):
        return self._request("GET", "/metrics")

    def current_route(self):
        return normalise_route(self._request("GET", "/current_route"))

    def events(self):
        return self._request("GET", "/events")

    def get_mode(self):
        return self._request("GET", "/mode")

    def set_mode(self, name, params=None):
        body = {"mode": canonical_mode(name)}
        if params:
            body["params"] = params
        return self._request("POST", "/mode", body)


def make_source(kind, root, controller_url, clock=time.time, jitter=True):
    """kind: "1"/"mock", "replay", "0"/"live"."""
    kind = {"1": "mock", "0": "live"}.get(str(kind), str(kind))
    if kind == "mock":
        return MockSource(root / "data" / "mock_metrics.json", clock, jitter)
    if kind == "replay":
        return ReplaySource(root / "data" / "demo_run.json", clock)
    if kind == "live":
        return LiveSource(controller_url)
    raise ValueError("USE_MOCK must be 1, 0 or replay (got %r)" % kind)
