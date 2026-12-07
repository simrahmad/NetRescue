"""NetRescue routing package.  OWNER: Zainab Fatima

Run code from the repo root (or put the repo root on PYTHONPATH) so that
`from routing.routers import make_router` works, e.g. from the Ryu app.

Week 2 interface:   make_router(name, topo, **params).decide(flow_id, src, dst, snapshot)
Week 1 interface:   AdaptiveRouter().decide(snapshot)   (diamond only, kept for the old controller)
"""
from .cost import (DEFAULT_PARAMS, DEFAULT_WEIGHTS, DOWN_COST, all_link_costs,
                   cost_breakdown, link_cost, normalize, path_summary)
from .dijkstra import PathSelector, shortest_path, single_source
from .engine import AdaptiveRouter, RoutingEngine
from .graph import (CORE_LINKS, PATHS, all_path_costs, build_graph, full_route, link_id,
                    path_cost, path_links, topology_graph, topology_links)
from .routers import ROUTER_NAMES, make_router
from .topo import Topology, load_topology

__all__ = [
    "AdaptiveRouter", "RoutingEngine", "make_router", "ROUTER_NAMES",
    "PathSelector", "shortest_path", "single_source",
    "Topology", "load_topology",
    "DEFAULT_PARAMS", "DEFAULT_WEIGHTS", "DOWN_COST", "CORE_LINKS", "PATHS",
    "all_link_costs", "cost_breakdown", "link_cost", "normalize", "path_summary",
    "all_path_costs", "build_graph", "full_route", "link_id", "path_cost", "path_links",
    "topology_graph", "topology_links",
]
