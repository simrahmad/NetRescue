# System architecture and implementation

Owner: Simrah Ahmad (draft prepared from the implemented code). Code: `controller/`, `topology/`.
Status: draft. `TODO(VM)` marks facts that must be confirmed on the Mininet VM before the final report.

## 1. Overview

NetRescue is a closed control loop (Figure 1: Mininet, Ryu controller, routing engine, monitoring, REST API, dashboard; the ASCII diagram in `docs/architecture.md` is the source for the figure). Every 1.5 s the monitoring layer publishes a metrics snapshot with one entry per core link (latency, loss, utilization, status). The controller passes the snapshot to the selected router, once per flow. The router returns a switch path per flow, and the controller installs OpenFlow 1.3 rules on the switches along that path. A REST API exposes the state to the dashboard and to the experiment runner, which also uses it to select the router.

The network is described by a single file, `data/topologies/isp11.json`: 11 switches, 11 hosts and 14 links with capacities of 10 or 20 Mbit/s and delays of 2 to 12 ms. One loader (`topology/loader.py`) turns the file into port numbers and interface names, and every component asks it, so the Mininet builder, the controller, the monitor and the fault-injection scripts cannot disagree. The port rule is: port 1 of each switch is its host port; core ports are numbered 2, 3, 4... in the order of the links in the file; the interface name is `<switch>-eth<port>`. The Mininet builder (`topology/isp_topo.py`) passes these numbers to `addLink` explicitly.

## 2. Flow installation

Routing is destination-based. A rule says: IPv4 traffic for this address leaves through this port. For a flow, `path_to_rules(topo, flow, path)` returns one rule per switch on the path toward the destination host and one per switch on the reversed path toward the source host, so replies and acknowledgements follow the same route. The function is pure (no Ryu import) and validates its input: the path must start at the source switch, end at the destination switch, use existing links and visit no switch twice. The tests check, for all 110 ordered host pairs of isp11, that the generated rules form a loop-free route ending at the destination host.

The controller installs three groups of rules on each switch, by priority:

| Priority | Rules | Changes |
|---|---|---|
| 5 | hop-count route from every switch to every host (so the whole network is reachable) | never |
| 10 | the route rules of the flows | when a flow's path changes |
| 20 | probe rules: DSCP-marked ICMP pinned to a fixed port, taken from the monitoring layer's probe plan | never |

Probe pinning exists because a link must be measured even when no data uses it: a probe carrying a DSCP mark follows a fixed path regardless of the flow rules, so the monitor can measure alternative paths before a reroute needs them.

**A route change touches only the changed rules.** On every snapshot the controller compares the rules of the new paths with what the switches hold and sends only the difference (`changed_rules`). A reroute of one flow therefore never re-sends a rule of another flow, which is what keeps the other flows undisturbed (in the dev-feed test, congesting a link used only by F3 sends rules for F3's addresses and none for F1 or F2). The rules are sent downstream first, so a switch is never pointed at a next hop that cannot yet forward the traffic. Rules of hops that a path no longer uses are left on the switch: they are unreachable for the flow, are overwritten if a later path uses the hop, and the tests show on random reroute sequences that they cannot form a loop. When a switch connects, its table is wiped and the current rules are installed.

## 3. Controller state and routers

The controller keeps, per flow, the path in use, its cost and the number of route changes; for the whole controller it keeps the active router, the rule table, the latest snapshot and an event log of 200 entries. The decision logic is in a class without Ryu dependencies (`ControllerCore`), and the Ryu application is a thin shell around it that only sends OpenFlow messages. This split lets the full chain (snapshot → decisions → rule changes) be unit-tested without Mininet.

Four routers can be selected at run time (`POST /mode`): `hopcount` (breadth-first search), `ospf_static` (Dijkstra with cost = 100 Mbit/s / link capacity), `latency_only` (Dijkstra on latency) and `adaptive` (Dijkstra on the composite cost with hysteresis); the routing chapter describes them. Selecting a router resets all state (hysteresis counters, route-change counters, event log) and puts the flows on their starting paths, so that every experiment run starts from the same state. If a flow has no usable path (all routes cut), its old rules are kept, one `no_route` event is logged, and the flow is routed again when a link returns.

## 4. REST API

| Method | Path | Returns |
|---|---|---|
| GET | `/topology` | nodes and links of the loaded topology, with capacity and delay |
| GET | `/metrics`, POST `/metrics` | latest snapshot; push a snapshot |
| GET | `/current_route` | one route object per flow (path, cost, route changes) |
| GET | `/events` | route changes and alerts, each with its flow id (`?since`, `?flow`) |
| GET, POST | `/mode` | active router; switch router (optionally with parameters) |

The full contract is `docs/api_contract.md`. The API is served by Ryu's built-in web server inside the controller process, so it reads the controller state directly.

## 5. Testing and integration notes

The loader, the rule generation, the controller core, the Ryu application (against a fake Ryu) and the API handlers are covered by unit tests that run without Mininet or Ryu; they run on every pull request in CI. Deliberately broken versions of the code (mutation testing) were used to check that the tests detect errors such as sending all rules instead of the changed ones, wrong port numbers, wrong priority, and a switch that is not wiped on connect.

On the project VM the isp11 network came up with all 11 switches connected to the controller, which installed the default and route rules on each. A ping from h1 to h11 had 0 % loss and a round-trip time of about 56 ms. After link s4-s5 was taken down, the monitor marked it down, the controller logged route changes for flows F1 and F3 and installed new rules, and the same ping still had 0 % loss at about 82 ms (the longer detour). When the link was restored, the round-trip time returned to about 56 ms. `POST /mode` switched the router between experiment runs (the controller log shows `mode set to ospf_static` and `mode set to hopcount`). The rule-installation delay was not measured.

## 6. Limitations

* The topology is read from a file; there is no discovery (LLDP was a stretch goal).
* There is a single controller (no redundancy).
* Rules match the destination only, so two flows cannot take different paths to the same host; the flow set is validated at start-up. A source match would remove this restriction.
* Mininet is an emulation, not hardware: timings depend on the host machine.
* Probe traffic shares the links it measures and is therefore a small additional load.


