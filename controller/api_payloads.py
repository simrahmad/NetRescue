"""Pure response builders for the REST API (contract v2).  OWNER: Simrah

No Ryu or web imports, so everything here can be tested anywhere. The formats follow
docs/api_contract.md. Input is the dict returned by ControllerCore.get_state().
"""
import json
import math

from controller.core import mode_names


def clean(value):
    """Make a value safe for JSON: infinity and NaN become None (null)."""
    if isinstance(value, float) and (math.isinf(value) or math.isnan(value)):
        return None
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    return value


def to_json(payload):
    """Serialize to strict JSON text (never 'Infinity' or 'NaN')."""
    return json.dumps(clean(payload), allow_nan=False)


def topology_payload(topo):
    """Nodes and links of ANY topology.

    nodes  switches ({"id","type":"switch","name","pos"}) and hosts ({"id","type":"host",
           "switch","ip"}); name and pos appear when the topology file has them
    links  core links ({"id","a","b","bw_mbps","delay_ms","capacity_mbps","routed":true}) and
           host links ({"id":"h1-s1","a","b","routed":false}). Only routed links appear in
           metrics snapshots.
    """
    nodes = []
    for s in topo.switches:
        node = {"id": s.id, "type": "switch"}
        for key in ("name", "pos"):
            if key in s:
                node[key] = s[key]
        nodes.append(node)
    for h in topo.hosts:
        nodes.append({"id": h.id, "type": "host", "switch": h.switch, "ip": h.ip})
    links = []
    for l in topo.links:
        links.append({"id": l.id, "a": l.a, "b": l.b, "bw_mbps": l.bw_mbps,
                      "delay_ms": l.delay_ms, "capacity_mbps": l.bw_mbps, "routed": True})
    for h in topo.hosts:
        links.append({"id": "%s-%s" % (h.id, h.switch), "a": h.id, "b": h.switch,
                      "routed": False})
    return {"name": topo.name, "nodes": nodes, "links": links}


def metrics_payload(state):
    """Latest metrics snapshot, or an empty one before any data arrived."""
    return state["metrics"] or {"timestamp": None, "links": []}


def route_payload(state, flow=None):
    """List of routes, one per flow, in flow order (state["routes"]).

    With flow="F1" only that flow's route is returned, as a single object (the format of
    week 1, so a client written for one route needs one small change). Raises KeyError for
    an unknown flow."""
    routes = state["routes"]
    if flow is None:
        return routes
    for route in routes:
        if route["flow"] == flow:
            return route
    raise KeyError(flow)


def events_payload(state, since=None, flow=None):
    """List of events, newest last. since=N keeps only events with id > N; flow="F1" keeps
    the events of that flow."""
    events = state["events"]
    if since is not None:
        events = [e for e in events if e["id"] > since]
    if flow is not None:
        events = [e for e in events if e.get("flow") == flow]
    return events


def mode_payload(state):
    return {"mode": state["mode"], "modes": state["modes"], "params": state["params"],
            "route_changes": state["route_changes"]}


def parse_mode_body(raw):
    """Read a POST /mode body like {"mode": "ospf_static"} or
    {"mode": "adaptive", "params": {"margin": 0.1}}. Returns (mode, params).

    Raises ValueError with a readable message for anything invalid."""
    try:
        body = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
    except (ValueError, UnicodeDecodeError):
        raise ValueError('body must be JSON like {"mode": "ospf_static"}') from None
    if not isinstance(body, dict) or body.get("mode") not in mode_names():
        raise ValueError("mode must be one of: %s" % ", ".join(mode_names()))
    params = body.get("params", {})
    if not isinstance(params, dict):
        raise ValueError('"params" must be an object')
    return body["mode"], params


def parse_int(text, name):
    """Query-string integer, or ValueError with a readable message."""
    try:
        return int(text)
    except (TypeError, ValueError):
        raise ValueError("%s must be an integer" % name) from None
