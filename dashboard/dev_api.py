"""Fake controller API for testing the dashboard's live mode without a VM (API v2).  OWNER: M4

NOT the real controller (controller/api.py runs inside Ryu on the VM). This serves the same endpoints and
JSON shapes, but runs the real routing logic (controller/core.py) on simulated metrics
(controller/dev_feed.py scenarios), so routes, costs, events and route changes behave like the real thing.

    python dashboard/dev_api.py                  serves http://127.0.0.1:8080
    USE_MOCK=0 python dashboard/app.py           the dashboard in live mode, pointed at it

Change the situation by opening:  /dev/scenario/normal | congest | fail | multi_fail | recover
The simulated monitor publishes a snapshot every 1.5 s (computed lazily when a request arrives).
"""
import os
import sys
import time

from flask import Flask, jsonify, request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from controller import api_payloads as ap                          # noqa: E402
from controller import dev_feed                                    # noqa: E402
from controller.core import ControllerCore                         # noqa: E402
from topology.loader import load_topology                          # noqa: E402

PUBLISH_S = 1.5


def create_dev_app(topo=None, clock=time.time):
    topo = topo or load_topology()
    app = Flask(__name__)
    s = {"core": ControllerCore(topo, router="adaptive"), "scenario": "normal", "last": None}

    def tick():
        now = clock()
        if s["last"] is None or now - s["last"] >= PUBLISH_S:
            s["last"] = now
            s["core"].handle_snapshot(dev_feed.snapshot(s["scenario"], topo))
        return s["core"].get_state()

    @app.route("/topology")
    def topology():
        return jsonify(ap.topology_payload(topo))

    @app.route("/metrics")
    def metrics():
        return jsonify(ap.clean(ap.metrics_payload(tick())))

    @app.route("/current_route")
    def current_route():
        try:
            return jsonify(ap.clean(ap.route_payload(tick(), request.args.get("flow"))))
        except KeyError:
            return jsonify({"error": "unknown flow"}), 404

    @app.route("/events")
    def events():
        return jsonify(ap.clean(ap.events_payload(tick(), request.args.get("since", type=int), request.args.get("flow"))))

    @app.route("/mode", methods=["GET", "POST"])
    def mode():
        core = s["core"]
        if request.method == "POST":
            try:
                name, params = ap.parse_mode_body(request.get_data())
                core.set_mode(name, **params)
                s["last"] = None
            except (ValueError, TypeError) as exc:
                return jsonify({"error": str(exc)}), 400
        return jsonify(ap.clean(ap.mode_payload(core.get_state())))

    @app.route("/dev/scenario/<name>")
    def scenario(name):
        if name not in dev_feed.SCENARIOS:
            return jsonify({"error": "unknown scenario"}), 404
        s["scenario"] = name
        s["last"] = None
        return jsonify({"scenario": name})

    return app


if __name__ == "__main__":
    create_dev_app().run(host="127.0.0.1", port=8080)
