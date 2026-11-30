"""Fake controller API for testing the dashboard on Windows.  OWNER: M4

NOT the real controller. The real one (controller/api.py) runs inside Ryu on the
Ubuntu VM. This stand-in serves the same endpoints and JSON shapes from
docs/api_contract.md, so you can test the dashboard's live mode without a VM.

  python dashboard/dev_api.py        serves on http://127.0.0.1:8080

Change the situation by opening one of these in a browser:
  /dev/scenario/normal    both paths healthy
  /dev/scenario/congest   link s1-s2 congested
  /dev/scenario/fail      link s1-s2 down (latency is null, like controller/dev_feed.py)
  /dev/scenario/recover   same as normal

Switch mode like the real API does (PowerShell):
  Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8080/mode `
      -ContentType "application/json" -Body '{"mode":"baseline"}'
"""
from datetime import datetime, timezone

from flask import Flask, jsonify, request

app = Flask(__name__)

PATH_NODES = {
    "A": ["h1", "s1", "s2", "s4", "h2"],
    "B": ["h1", "s1", "s3", "s4", "h2"],
}
SCENARIOS = ("normal", "congest", "fail", "recover")
MODES = ("adaptive", "baseline")
PATH_B_COST = 0.41

state = {"scenario": "normal", "mode": "adaptive", "path": "A", "events": []}


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def condition():
    """'recover' behaves exactly like 'normal'."""
    return "normal" if state["scenario"] in ("normal", "recover") else state["scenario"]


def path_a_cost():
    return {"congest": 0.88, "fail": 1.0}.get(condition(), 0.22)


def path_cost(path):
    return PATH_B_COST if path == "B" else path_a_cost()


def add_event(kind, from_path, to_path, reason):
    state["events"].append({
        "id": len(state["events"]) + 1,
        "timestamp": now(),
        "type": kind,
        "from_path": from_path,
        "to_path": to_path,
        "reason": reason,
    })


def wanted_path():
    if state["mode"] == "baseline":
        return "A"                       # baseline never reroutes
    return "B" if condition() in ("congest", "fail") else "A"


def reroute(reason):
    new = wanted_path()
    if new != state["path"]:
        add_event("route_change", state["path"], new, reason)
        state["path"] = new


def link(name, latency, loss, util, status="up", capacity=10):
    return {"link": name, "latency_ms": latency, "loss_pct": loss,
            "throughput_mbps": round(util * capacity, 2), "util": util,
            "capacity_mbps": capacity, "status": status}


add_event("route_change", None, "A", "initial route, lowest cost")


@app.route("/topology")
def topology():
    return jsonify({
        "nodes": [
            {"id": "h1", "type": "host"}, {"id": "h2", "type": "host"},
            {"id": "s1", "type": "switch"}, {"id": "s2", "type": "switch"},
            {"id": "s3", "type": "switch"}, {"id": "s4", "type": "switch"},
        ],
        "links": [
            {"id": "h1-s1", "routed": False}, {"id": "s1-s2", "routed": True},
            {"id": "s1-s3", "routed": True}, {"id": "s2-s4", "routed": True},
            {"id": "s3-s4", "routed": True}, {"id": "s4-h2", "routed": False},
        ],
    })


@app.route("/metrics")
def metrics():
    s12 = link("s1-s2", 10.0, 0.0, 0.10)
    if condition() == "congest":
        s12 = link("s1-s2", 145.0, 4.2, 0.92, "congested")
    elif condition() == "fail":
        s12 = link("s1-s2", None, 100.0, 0.0, "down")
    return jsonify({"timestamp": now(), "links": [
        s12,
        link("s2-s4", 10.0, 0.0, 0.10),
        link("s1-s3", 24.0, 0.0, 0.05, capacity=5),
        link("s3-s4", 24.0, 0.0, 0.05, capacity=5),
    ]})


@app.route("/current_route")
def current_route():
    return jsonify({"timestamp": now(), "mode": state["mode"],
                    "path": PATH_NODES[state["path"]], "path_name": state["path"],
                    "cost": path_cost(state["path"])})


@app.route("/events")
def events():
    return jsonify(state["events"])


@app.route("/mode", methods=["GET", "POST"])
def mode():
    if request.method == "POST":
        body = request.get_json(silent=True) or {}
        if body.get("mode") not in MODES:
            return jsonify({"error": 'mode must be "adaptive" or "baseline"'}), 400
        state["mode"] = body["mode"]
        reroute(f"mode switched to {state['mode']}")
    return jsonify({"mode": state["mode"]})


@app.route("/dev/scenario/<name>")
def set_scenario(name):
    if name not in SCENARIOS:
        return jsonify({"error": f"scenario must be one of {', '.join(SCENARIOS)}"}), 400
    before = condition()
    state["scenario"] = name
    after = condition()
    if after != before:
        path = state["path"]
        if after == "congest":
            add_event("congestion", path, path, "utilization 0.92 and loss 4.2 percent on s1-s2")
        elif after == "fail":
            add_event("link_down", path, path, "no probe replies on s1-s2")
        elif before == "fail":
            add_event("link_up", path, path, "probes recovered on s1-s2")
        if after == "normal":
            reroute(f"path A recovered, cost {path_a_cost()} is below path B cost {PATH_B_COST}")
        else:
            reroute(f"path A cost {path_a_cost()} is above path B cost {PATH_B_COST}")
    return jsonify({"scenario": name, "mode": state["mode"], "path": state["path"]})


if __name__ == "__main__":
    print("FAKE controller API (not the real one) on http://127.0.0.1:8080")
    app.run(host="127.0.0.1", port=8080, debug=False)