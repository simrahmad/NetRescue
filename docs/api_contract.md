# NetRescue API Contract (v2)

Every component uses these formats. If something must change, tell Simrah and update this file in the same pull request. Develop against `data/mock_metrics.json` (still the week-1 diamond until M4 updates it) or against the controller started with `make adaptive-dev`.

**What changed from v1:** any topology (isp11: 11 switches, 14 core links); one route per flow (`/current_route` is a list); four routers selectable through `/mode`; events carry a flow id; link ids and port numbers come from the topology file.

## Conventions

| Item | Rule |
|---|---|
| Latency | milliseconds, number (round-trip time measured by probes) |
| Loss | percent, 0 to 100 |
| Utilization (`util`) | fraction of link capacity, 0.0 to 1.0 |
| Throughput | Mbps, number |
| Time | ISO 8601 UTC string, for example `2026-12-07T10:30:00Z` |
| Link ID | the two switch names joined by a dash, **lower-numbered switch first**: `s4-s5`, `s2-s10`, never `s5-s4` |
| Routed links | the core links of the topology file. Host links (`h1-s1`) exist in `/topology` with `"routed": false` and never appear in metrics |
| Infinity | never appears in JSON: an unusable cost is `null` |

## Topology and ports

The topology is read from `data/topologies/<name>.json` (default `isp11`, change with `NETRESCUE_TOPO`; format in `data/topologies/README.md`). `topology/loader.py` is the only code that turns it into port numbers:

* port **1** of every switch is its host port (reserved even if the switch has no host);
* core ports are **2, 3, 4...** in the order the switch's links appear in the file;
* interface names are `<switch>-eth<port>`: `s4-eth4` is port 4 of s4 (the link to s5), `s5-eth2` is the other end.

```python
topo = load_topology("data/topologies/isp11.json")     # or load_topology() = $NETRESCUE_TOPO
topo.switches, topo.hosts, topo.links                  # items work as d["id"] and d.id
topo.port("s4", "s5")        # 4      port number on s4 facing s5
topo.host_port("s4")         # 1
topo.iface("s4", "s5")       # "s4-eth4"
```

**isp11** (Abilene-style, 11 switches, one host per switch: `hK` = `10.0.0.K` on `sK`). Flows used in all experiments:

| Flow | From | To | Default path |
|---|---|---|---|
| F1 | h1 (Seattle) | h11 (New York) | s1-s4-s5-s7-s8-s11 |
| F2 | h3 (Los Angeles) | h10 (Washington), control flow | s3-s6-s9-s10 |
| F3 | h2 (Sunnyvale) | h8 (Chicago) | s2-s4-s5-s7-s8 |

F1 and F3 share the link `s4-s5`, where every scenario is injected (t = 15 s of a 90 s run, cleared at 75 s).

## Link status values

| Status | Meaning |
|---|---|
| `up` | working normally |
| `congested` | still usable, but utilization or loss is above the threshold |
| `down` | failed (several probes in a row received no reply, or the interface is down) |

The monitoring code must keep `congested` and `down` separate: `down` is infinite cost, `congested` is only expensive.

## Objects

### Link metrics (produced by `monitoring/`)

```json
{
  "link": "s4-s5",
  "latency_ms": 12.4,
  "loss_pct": 0.5,
  "throughput_mbps": 8.2,
  "util": 0.41,
  "capacity_mbps": 20,
  "status": "up"
}
```

`latency_ms` is `null` when every probe was lost.

### Metrics snapshot (published every 1 to 2 seconds)

```json
{
  "timestamp": "2026-12-07T10:30:00Z",
  "links": [ { "...": "one link metrics object per core link: 14 on isp11" } ]
}
```

The controller **rejects** a snapshot that contains a link not in its topology (monitor and controller disagree about `NETRESCUE_TOPO`). A link missing from a snapshot is treated as healthy with its nominal delay and listed in the router's `unmeasured_links`. An empty `links` list is accepted.

### Route (one per flow, produced by `controller/`)

```json
{
  "flow": "F1",
  "src": "h1",
  "dst": "h11",
  "timestamp": "2026-12-07T10:30:05Z",
  "mode": "adaptive",
  "path": ["h1", "s1", "s2", "s3", "s6", "s9", "s10", "s11", "h11"],
  "switches": ["s1", "s2", "s3", "s6", "s9", "s10", "s11"],
  "path_name": "s1-s2-s3-s6-s9-s10-s11",
  "cost": 1.84,
  "route_changes": 2,
  "no_route": false,
  "links": [
    {"link": "s1-s2", "router_cost": 0.31, "status": "up", "latency_term": 0.18, "loss_term": 0.0,
     "util_term": 0.02, "cost": 0.2}
  ]
}
```

* `path` includes the two hosts (what the dashboard draws); `switches` is the switch path; `path_name` is the switches joined by dashes (week 1 had `A`/`B`).
* `mode` is the active router name.
* `cost` is the path cost under the active router (hop count for `hopcount`, OSPF cost for `ospf_static`, composite cost for the adaptive routers); `null` before the first decision or when the path is unusable.
* `route_changes` counts real switches of this flow since the last mode set; the first path of a flow is not a change.
* `no_route` is true while the flow has no usable path. Its previous rules stay installed.
* `links` (added for the dashboard cost panel, M4) has one entry per link of the path, in path order: `router_cost` is the cost the active router gave the link in its latest decision (`null` if it is down for that router or no decision exists); `latency_term`, `loss_term`, `util_term` are the three **weighted** terms of the composite model computed from the latest snapshot, and `cost` is their sum (`null` when the link is down). For `hopcount` and `ospf_static` the terms are information only: those routers do not use them. `status` is `up`, `congested`, `down` or `unmeasured` (the link is missing from the snapshot, terms are `null`). The list is empty until the first snapshot arrives.

### Event (produced by `controller/`)

```json
{
  "id": 3,
  "timestamp": "2026-12-07T10:30:05Z",
  "type": "route_change",
  "flow": "F1",
  "from_path": "s1-s4-s5-s7-s8-s11",
  "to_path": "s1-s2-s3-s6-s9-s10-s11",
  "reason": "path s1-s4-s5-s7-s8-s11 cost 4.10 is above path s1-s2-s3-s6-s9-s10-s11 cost 2.31 (loss 4.2 percent, utilization 0.92, latency 145 ms on s4-s5)"
}
```

`type` is one of `route_change`, `link_down`, `link_up`, `congestion`, `no_route`. Every event has a `flow`; a link event is reported once per flow whose path uses the link. With the adaptive routers a flow's first decision is a `route_change` with `from_path: null`: that is the initial route, **not** a reroute (`hopcount` and `ospf_static` have their starting path installed by `POST /mode` and log no such event; count `route_changes` in `/current_route`, not these events, when you need the number of switches). Event ids increase for the whole controller lifetime; the log keeps the latest 200 and is cleared by `POST /mode`.

## REST endpoints (served by `controller/api.py`, port 8080)

| Method | Path | Returns |
|---|---|---|
| GET | `/topology` | `{"name", "nodes": [...], "links": [...]}` of the loaded topology (below) |
| GET | `/metrics` | latest metrics snapshot (`{"timestamp": null, "links": []}` before the first) |
| POST | `/metrics` | body = metrics snapshot. The controller routes on it. `200 {"ok": true, "route_changes": n}`, `400 {"error": ...}` for an invalid snapshot. An alternative to the metrics file |
| GET | `/current_route` | **list** of route objects, one per flow, in flow order |
| GET | `/current_route?flow=F1` | the route of that flow as one object (week-1 shape); `404` for an unknown flow |
| GET | `/events` | list of events, newest last. `?since=ID` keeps events with a larger id, `?flow=F1` one flow |
| GET | `/mode` | `{"mode": "adaptive", "modes": [...], "params": {}, "route_changes": 0}` |
| POST | `/mode` | body `{"mode": "ospf_static"}` switches the router; the answer is the new `/mode` |

**`POST /mode`.** Accepted modes: `hopcount`, `ospf_static`, `latency_only`, `adaptive` (and `baseline`, the week-1 name of `hopcount`; the answer reports `hopcount`). An optional `"params"` object goes to the router: `{"mode": "adaptive", "params": {"margin": 0.1, "confirmations": 2, "cooldown": 3}}` (see `routing/routers.py`). Switching **resets** all routing state: hysteresis counters, route-change counters, the event log and the last metrics; the flows are put back on their starting paths (fewest hops; static OSPF path for `ospf_static`); the next reading is each adaptive router's initial decision. Posting the *current* mode starts a fresh run, so the experiment runner should POST `/mode` before every run. An invalid body answers `400 {"error": ...}` and changes nothing.

**`GET /topology`**

```json
{
  "name": "isp11",
  "nodes": [
    {"id": "s1", "type": "switch", "name": "Seattle", "pos": [80, 60]},
    {"id": "h1", "type": "host", "switch": "s1", "ip": "10.0.0.1"}
  ],
  "links": [
    {"id": "s1-s2", "a": "s1", "b": "s2", "bw_mbps": 20, "delay_ms": 11, "capacity_mbps": 20, "routed": true},
    {"id": "h1-s1", "a": "h1", "b": "s1", "routed": false}
  ]
}
```

`name` and `pos` of a switch appear when the topology file has them.

**Compatibility for the dashboard (M4).** `/topology` keeps the week-1 fields `nodes[].id/type` and `links[].id/routed`. `/current_route` is now a list; a client written for one route can call `/current_route?flow=F1`, which returns the week-1 object (`mode`, `path`, `path_name`, `cost`, `timestamp`) with the new fields added. `path_name` is now the switch path text, not `A`/`B`.

The dashboard (Flask, port 5000) calls these. Until the controller is up it reads `data/mock_metrics.json`, which has one key per endpoint: `topology`, `metrics`, `current_route`, `events`.

## Probe rules (between `controller/` and `monitoring/`)

The monitor measures a link by sending ICMP probes marked with a DSCP value; for a probe to follow a chosen path, the switches on it forward the marked probe to a fixed port. The controller installs these rules at start (priority 20, above all flow rules) and never changes them. The monitor describes them in `monitoring/probe_plan.py`:

```python
def probe_rules(topo):
    return [("s1", "10.0.0.11", 8, 2),      # (switch, dst_ip, dscp 0..63, output_port)
            ...]                             # a dict {"switch", "dst_ip", "dscp", "port"} also works
```

Switch names or numbers, ports from `topo.port()`. The controller checks every entry at start-up (unknown switch, ip, dscp or port is an error). If the module does not exist yet, no probe rules are installed and everything else still works.

## Flow rules (controller internals, for reference)

Per flow, one rule per switch on the path, in both directions: *IPv4 to this destination address, output this port*, priority 10 (priority 5: hop-count default routes to every host, so the whole network is reachable). A reroute sends only the rules whose port changed, downstream switches first. Rules match the destination only, so two flows may not need different ports for the same (switch, destination address); with F1/F2/F3 every flow has its own destination host.

## Controller environment variables

| Variable | Default | Meaning |
|---|---|---|
| `NETRESCUE_TOPO` | `isp11` | topology name or file |
| `NETRESCUE_FLOWS` | F1 h1→h11, F2 h3→h10, F3 h2→h8 | `ID:SRC_HOST:DST_HOST,...` |
| `NETRESCUE_ROUTER` | `adaptive` | router at start-up (`make controller` = `hopcount`) |
| `NETRESCUE_METRICS_FILE` | `/tmp/netrescue/metrics.json` | where the monitor publishes; a new reading is used when the file changes |
| `NETRESCUE_DEV_FEED` | unset | `make adaptive-dev`: read this file every second (written by `controller/dev_feed.py`); every read counts as one reading |

## Experiment results (produced by `experiments/`, schema owned by M5)

One CSV row per run, appended after each run, saved in `experiments/results/`. Draft v2 columns (M5 confirms the final schema to M4):

| Column | Meaning |
|---|---|
| `run_id` | unique number |
| `scenario` | `delay`, `loss`, `bandwidth`, `link_fail` or `multi_fail` |
| `router` | `hopcount`, `ospf_static`, `latency_only` or `adaptive` |
| `repeat` | 1 to 5 or more |
| `recovery_time_s` | time until traffic works again |
| `packets_lost` | packets lost during the event |
| `avg_latency_ms`, `p95_latency_ms` | end-to-end latency |
| `throughput_mbps` | average throughput |
| `fairness_jain` | Jain's fairness index over the flows |
| `route_changes` | path switches during the run (`/current_route` field, summed over flows) |
