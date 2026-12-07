"""REST API on port 8080 serving the endpoints in docs/api_contract.md (v2).  OWNER: Simrah

Runs inside the Ryu controller process (Ryu's built-in web server), so it reads the
controller state directly. The response contents are built in api_payloads.py.

  GET  /topology            nodes and links of the loaded topology (any size)
  GET  /metrics             latest metrics snapshot
  POST /metrics             push a snapshot (what a monitor can use instead of the file)
  GET  /current_route       LIST of routes, one per flow
  GET  /current_route?flow=F1   the route of one flow, as a single object
  GET  /events              route changes and alerts, newest last (?since=ID, ?flow=F1)
  GET  /mode                {"mode": "adaptive", "modes": [...], "params": {}, ...}
  POST /mode                body {"mode": "ospf_static"} (or hopcount, latency_only,
                            adaptive; "baseline" is accepted for hopcount) switches
                            router and resets all routing state. Optional "params":
                            {"margin": 0.1, "confirmations": 2, ...}.
"""
import json

from ryu.app.wsgi import ControllerBase, route
from webob import Response

from controller.api_payloads import (events_payload, metrics_payload, mode_payload,
                                     parse_int, parse_mode_body, route_payload, to_json,
                                     topology_payload)

API_NAME = "netrescue_api"


def json_response(payload, status=200):
    return Response(status=status, content_type="application/json",
                    body=to_json(payload).encode("utf-8"))


class NetRescueApi(ControllerBase):
    def __init__(self, req, link, data, **config):
        super().__init__(req, link, data, **config)
        self.app = data["app"]          # the AdaptiveController

    @route(API_NAME, "/topology", methods=["GET"])
    def get_topology(self, req, **kwargs):
        return json_response(topology_payload(self.app.get_state()["topology"]))

    @route(API_NAME, "/metrics", methods=["GET"])
    def get_metrics(self, req, **kwargs):
        return json_response(metrics_payload(self.app.get_state()))

    @route(API_NAME, "/metrics", methods=["POST"])
    def post_metrics(self, req, **kwargs):
        try:
            snapshot = _json_body(req.body)
            self.app.handle_snapshot(snapshot)
        except ValueError as exc:
            return json_response({"error": str(exc)}, status=400)
        return json_response({"ok": True, "route_changes": self.app.get_state()["route_changes"]})

    @route(API_NAME, "/current_route", methods=["GET"])
    def get_current_route(self, req, **kwargs):
        try:
            return json_response(route_payload(self.app.get_state(), req.GET.get("flow")))
        except KeyError as exc:
            return json_response({"error": "unknown flow %s" % exc}, status=404)

    @route(API_NAME, "/events", methods=["GET"])
    def get_events(self, req, **kwargs):
        try:
            since = req.GET.get("since")
            since = None if since is None else parse_int(since, "since")
        except ValueError as exc:
            return json_response({"error": str(exc)}, status=400)
        return json_response(events_payload(self.app.get_state(), since, req.GET.get("flow")))

    @route(API_NAME, "/mode", methods=["GET"])
    def get_mode(self, req, **kwargs):
        return json_response(mode_payload(self.app.get_state()))

    @route(API_NAME, "/mode", methods=["POST"])
    def post_mode(self, req, **kwargs):
        try:
            mode, params = parse_mode_body(req.body)
            self.app.set_mode(mode, **params)
        except (ValueError, TypeError) as exc:
            return json_response({"error": str(exc)}, status=400)
        return json_response(mode_payload(self.app.get_state()))


def _json_body(raw):
    try:
        return json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
    except (ValueError, UnicodeDecodeError):
        raise ValueError("body must be a JSON metrics snapshot") from None
