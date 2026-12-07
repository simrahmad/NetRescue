# Topology files

Single source of truth for the network. The routing engine, the Mininet builder, the
controller, the monitoring code, the scenario scripts and the dashboard all read these files.
Owner: Zainab Fatima. Do not hard-code switch names, ports or link values anywhere else.

| File | Use |
|---|---|
| `isp11.json` | The Week 2 target network: 11 switches (Abilene-style US backbone), 11 hosts, 14 core links. |
| `diamond.json` | The old 4-switch diamond (2 paths), kept for old tests and for comparing with the Week 1 results. |

## Schema

```json
{
  "name": "isp11",
  "switches": [ {"id": "s1", "name": "Seattle", "pos": [80, 60]} ],
  "hosts":    [ {"id": "h1", "switch": "s1", "ip": "10.0.0.1"} ],
  "links":    [ {"id": "s1-s2", "a": "s1", "b": "s2", "bw_mbps": 20, "delay_ms": 11} ]
}
```

| Field | Meaning |
|---|---|
| `switches[].id` | `s1`, `s2`, ... Switch id used everywhere. |
| `switches[].name` | City name (display only). |
| `switches[].pos` | `[x, y]` for the dashboard, on a 1000 x 500 canvas (display only). |
| `hosts[].switch` | The switch the host is attached to. One host per switch in `isp11`. |
| `hosts[].ip` | Host IP address, no prefix length. `h<k>` is `10.0.0.<k>`. |
| `links[].id` | `<a>-<b>` with the lower-numbered switch first (`s2-s4`, never `s4-s2`). Must equal `a` + `-` + `b`. |
| `links[].bw_mbps` | Link capacity in Mbit/s (Mininet `bw=`; also the capacity used for utilization). |
| `links[].delay_ms` | One-way propagation delay in ms (Mininet `delay=`). Probe RTT of a healthy link is about twice this. |

## Port numbering rule (everyone must agree)

* On every switch **port 1 is the host port**. It is reserved even on a switch that has no
  host (the two middle switches of `diamond.json`), so that the rule is the same everywhere.
* Core ports are numbered **2, 3, 4, ...** in the order the switch's links appear in the
  `links` array. **The order of `links` therefore fixes the port numbers: do not reorder or
  insert links in the middle of the file.** Append new links at the end.
* The Mininet builder must pass these numbers to `addLink(..., port1=, port2=)` explicitly.
* Interface names follow Mininet: `s4-eth4` is port 4 of `s4`.

Example (`isp11`): the links of `s4` are `s1-s4`, `s2-s4`, `s4-s5` in file order, so
`port(s4, s1) = 2`, `port(s4, s2) = 3`, `port(s4, s5) = 4`, and the `s4-s5` link is the pair of
interfaces `s4-eth4` and `s5-eth2`.

`routing/topo.py` implements this rule and is checked against `topology/loader.py` in
`tests/test_routing_topology.py` as soon as that loader exists.

## isp11 at a glance

14 links. Capacities 20 and 10 Mbit/s, one-way delays 2 to 12 ms (see the JSON for each link).
The mix is deliberate: the shortest path in hops is not the fastest, and the 10 Mbit/s links
are easy to congest, so static and adaptive routing choose differently.

Test flows (brief, section 4.4): F1 `h1 -> h11`, F2 `h3 -> h10`, F3 `h2 -> h8`.
On the default path F1 (`s1-s4-s5-s7-s8-s11`) and F3 (`s2-s4-s5-s7-s8`) both cross `s4-s5`;
F2 (`s3-s6-s9-s10`) does not and acts as the control.
