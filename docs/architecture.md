# NetRescue Architecture

```
 Mininet (isp11)              Ryu controller process                       Flask dashboard
 +----------------+  OpenFlow  +-----------------------------------------+  +-------------+
 | 11 switches    |<---------->| AdaptiveController   (Ryu shell)        |  | port 5000   |
 | 11 hosts       |    1.3     |   | ControllerCore   (pure, tested)     |  +------^------+
 | 14 core links  |            |   |   | routing/  make_router().decide()|         | REST
 +-------^--------+            |   |   |  Dijkstra + hysteresis, 4 routers|  +------+------+
         | ping probes,        |   +---+ flow_install  path -> rules     |  | REST API    |
         | port counters       |       REST API (port 8080) <------------+--+ port 8080   |
 +-------+--------+  metrics   |                                         |  +-------------+
 | monitoring/    |----------->| reads /tmp/netrescue/metrics.json       |
 | (M3)           |  file/POST +-----------------------------------------+
 +----------------+
```

One reading per 1.5 s: the monitor publishes a snapshot, the controller asks the active router for a path per flow, and sends only the OpenFlow rules that changed.

## Topology

The network comes from `data/topologies/<name>.json` (default `isp11`; set `NETRESCUE_TOPO`). Nothing else describes it: `topology/loader.py` reads the file, `topology/isp_topo.py` builds the Mininet network from it, and the controller, the routing code, monitoring and the scenario scripts all ask the loader for ports and interface names. The file format and the isp11 table are in `data/topologies/README.md`.

isp11: 11 switches `s1`..`s11` (Abilene-style backbone), one host per switch (`hK` = `10.0.0.K`), 14 core links of 20 or 10 Mbit/s and 2 to 12 ms. `diamond.json` is the original 4-switch test network.

## Ports and interfaces (the port rule)

| Rule | Value |
|---|---|
| Host port | **1** on every switch (reserved even if the switch has no host) |
| Core ports | **2, 3, 4...** in the order the switch's links appear in the JSON file |
| Interface name | `<switch>-eth<port>`, for example port 4 of s4 is `s4-eth4` |
| Datapath id | the switch number: `s4` has dpid 4 |
| Link id | lower-numbered switch first: `s4-s5` |

The order of the links in the file is therefore part of the format; do not re-sort it. Example: `s4-s5` is port 4 on s4 (`s4-eth4`) and port 2 on s5 (`s5-eth2`). `topology/isp_topo.py` passes these port numbers to Mininet explicitly, so the network cannot disagree with the loader. Print the whole table with `python3 topology/scenarios/topo_info.py links`.

The week-1 diamond used different port numbers (`diamond_topo.py`: s4 had the host on port 3); `diamond.json` follows the new rule instead (host port 1).

## Controller

* `controller/core.py` - `ControllerCore`, no Ryu import. Holds one route per flow, the active router, the rule table, the event log. `handle_snapshot()` returns the decisions and the rule changes; `set_mode()` switches router.
* `controller/flow_install.py` - `path_to_rules(topo, flow, path)` (switch, destination ip, output port, both directions, downstream first), `changed_rules(old, new)`, `default_rules(topo)`, `check_flows()`, `follow_rules()` (test oracle: loop-free and ends at the host).
* `controller/adaptive_controller.py` - the Ryu shell: OpenFlow messages and the metrics feed only.
* `controller/api.py`, `api_payloads.py` - REST API (`docs/api_contract.md`).
* `controller/probes.py` - loads M3's probe plan; `controller/dev_feed.py` - fake metrics for development.

**Rules.** A rule is *IPv4 to destination address → output port*.

| Priority | Rules | Changes? |
|---|---|---|
| 5 | hop-count route from every switch to every host | never (reachability for the whole network) |
| 10 | route rules of the flows, both directions | only when a flow's path changes |
| 20 | probe rules (DSCP-marked ICMP pinned to a port) | never |

When a switch connects its flow table is wiped, then priorities 5, 10, 20 are installed (the current route table, even after a reroute).

**One route per flow.** The controller keeps `path`, `cost` and a route-change counter per flow (`F1`, `F2`, `F3` on isp11; `NETRESCUE_FLOWS` changes them). On every snapshot it calls `router.decide(flow, src_switch, dst_switch, snapshot)` for each flow, and installs only the rules whose port differs from what the switches hold. A reroute of F3 therefore never re-sends a rule of F1 or F2, and the rules are sent downstream first so no switch points at a next hop that cannot yet forward.

**Leftover rules.** Rules of hops a path no longer uses stay on the switch. They are unreachable for the flow, are overwritten if a later path uses the hop again, and cannot form a loop (the tests check this on random reroute sequences); they are wiped when the switch reconnects.

**Flows must have distinct destinations.** Rules match the destination only, so two flows cannot take different paths to the same host. The controller refuses such flow sets at start-up (`check_flows`). F1/F2/F3 end at h11, h10 and h8, and their replies at h1, h3 and h2.

**Routers** (`routing/routers.py`, selected by `POST /mode`): `hopcount` (BFS), `ospf_static` (cost = 100 / capacity), `latency_only` (Dijkstra on latency), `adaptive` (Dijkstra on the composite cost with hysteresis). Switching resets all state; the start paths are fewest hops (static OSPF path for `ospf_static`).

**No usable path.** If a flow has no path (for example both links of its destination switch are down) its old rules stay, one `no_route` event is logged, and it routes again when a link returns.

## Metrics input

`monitoring/publisher.py` writes a snapshot to `/tmp/netrescue/metrics.json` every 1.5 s; the controller polls the file each second and processes a snapshot when the file changed (so one publication is one reading). `POST /metrics` is an alternative. `make adaptive-dev` reads a fake feed (`controller/dev_feed.py`, every read counts as a reading) so the controller can be tested without the network.

## Linux interface names (for tc and link scripts)

Computed from the topology file, never typed by hand: `topology/scenarios/topo_info.py link s4-s5` prints `NR_IF_DATA=s4-eth4` and `NR_IF_PEER=s5-eth2`. The scenario scripts (`topology/scenarios/`) use it.

## Design notes

- Switches run in secure fail mode and use OpenFlow 1.3.
- ARP is static (`autoStaticArp`) because the network has loops.
- The controller listens for switches on port 6653 and serves the API on 8080.
- Limitations: topology is read from a file (no discovery), a single controller, Mininet instead of hardware, probe traffic shares the links it measures.
