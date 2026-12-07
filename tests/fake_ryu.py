"""A minimal stand-in for Ryu and webob, so the Ryu app and the REST API can be tested on a
machine without Ryu (CI, a laptop). Only what controller/adaptive_controller.py and
controller/api.py use is provided. The fake OpenFlow parser records what would be sent.

    with fake_ryu.installed(monkeypatch) as ryu:
        module = ryu.load("controller.adaptive_controller")
"""
import importlib
import logging
import sys
import types
from contextlib import contextmanager


class StopLoop(Exception):
    """Raised by the fake hub.sleep to end an endless feed loop in a test."""


class FakeResponse:
    def __init__(self, status=200, content_type=None, body=b""):
        self.status, self.content_type, self.body = status, content_type, body

    @property
    def json(self):
        import json
        return json.loads(self.body.decode("utf-8"))


class FakeRequest:
    def __init__(self, body=b"", query=None):
        self.body, self.GET = body, dict(query or {})


class Msg:
    """A recorded OpenFlow message: kind plus all keyword arguments as attributes."""

    def __init__(self, kind, **kw):
        self.kind = kind
        self.__dict__.update(kw)

    def __repr__(self):
        return "Msg(%s)" % ", ".join("%s=%r" % kv for kv in self.__dict__.items())


class FakeProto:
    OFPTT_ALL, OFPFC_DELETE, OFPP_ANY, OFPG_ANY, OFPIT_APPLY_ACTIONS = 0xFF, 3, 0xFFFFFFFF, 0xFFFFFFFF, 4


class FakeParser:
    OFPMatch = staticmethod(lambda **kw: Msg("match", **kw))
    OFPActionOutput = staticmethod(lambda port: Msg("output", port=port))
    OFPInstructionActions = staticmethod(lambda typ, actions: Msg("inst", type=typ, actions=actions))
    OFPFlowMod = staticmethod(lambda **kw: Msg("flowmod", **kw))


class FakeDatapath:
    def __init__(self, dpid):
        self.id = dpid
        self.ofproto, self.ofproto_parser = FakeProto, FakeParser
        self.sent = []

    def send_msg(self, msg):
        self.sent.append(msg)

    # helpers for assertions -------------------------------------------------------
    def adds(self, priority=None):
        """(dst_ip, port, priority) of every rule added (not the delete-all)."""
        out = []
        for m in self.sent:
            if m.kind == "flowmod" and not hasattr(m, "command"):
                port = m.instructions[0].actions[0].port
                if priority in (None, m.priority):
                    out.append((m.match.ipv4_dst, port, m.priority))
        return out


class Installed:
    def __init__(self):
        self.spawned = []
        self.registered = []
        self.sleeps = 0
        self.max_sleeps = 3

    def load(self, module_name):
        sys.modules.pop(module_name, None)
        return importlib.import_module(module_name)


@contextmanager
def installed(monkeypatch):
    state = Installed()

    def module(name, **attrs):
        m = types.ModuleType(name)
        m.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, m)
        return m

    class RyuApp:
        def __init__(self, *args, **kwargs):
            self.logger = logging.getLogger("fake_ryu_app")

    class WSGIApplication:
        def register(self, cls, data):
            state.registered.append((cls, data))

    class ControllerBase:
        def __init__(self, req, link, data, **config):
            pass

    def route(name, path, methods=None):
        def deco(fn):
            fn.route = (path, tuple(methods or ()))
            return fn
        return deco

    def sleep(_seconds):
        state.sleeps += 1
        if state.sleeps >= state.max_sleeps:
            raise StopLoop()

    class Event:
        pass

    module("ryu")
    module("ryu.base")
    module("ryu.base.app_manager", RyuApp=RyuApp)
    module("ryu.app")
    module("ryu.app.wsgi", WSGIApplication=WSGIApplication, ControllerBase=ControllerBase, route=route)
    module("ryu.controller")
    module("ryu.controller.ofp_event", EventOFPSwitchFeatures=Event, EventOFPStateChange=Event)
    module("ryu.controller.handler", CONFIG_DISPATCHER="config", DEAD_DISPATCHER="dead",
           MAIN_DISPATCHER="main", set_ev_cls=lambda *a, **k: (lambda fn: fn))
    module("ryu.lib")
    module("ryu.lib.hub", spawn=lambda fn, *a: state.spawned.append((fn, a)), sleep=sleep)
    module("ryu.ofproto")
    module("ryu.ofproto.ofproto_v1_3", OFP_VERSION=4)
    module("webob", Response=FakeResponse)
    for name in ("controller.adaptive_controller", "controller.api"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    try:
        yield state
    finally:
        for name in ("controller.adaptive_controller", "controller.api"):
            sys.modules.pop(name, None)
