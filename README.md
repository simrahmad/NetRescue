# NetRescue

**Performance-aware adaptive routing under dynamic network conditions**

NetRescue is a software-defined networking (SDN) system that routes traffic using the live state of the network. A Ryu controller manages an emulated 11-switch, Abilene-style ISP backbone over OpenFlow 1.3, measures every core link, and reroutes flows when conditions change.

Computer Networks semester project, NUST SEECS.

## Features

- **Live per-link monitoring** of latency, loss, throughput and utilization every 1.5 s
- **Composite link cost** combining latency, loss and congestion
- **Dijkstra routing** with deterministic tie-breaking
- **Hysteresis** to damp route flapping, with immediate failover on link failure
- **Incremental flow updates**, sending only the OpenFlow rules that changed
- **Four routers** behind one interface: `hopcount`, `ospf_static`, `latency_only`, `adaptive`
- **REST API and web dashboard** with live topology, costs, events and router comparison
- **Automated experiments** with fault injection, statistics and plots

## Architecture

```mermaid
flowchart LR
    N[Mininet isp11 network] --> M[Monitoring<br>probes and counters]
    M --> C[Ryu controller<br>and routing]
    C -->|OpenFlow 1.3| S[Open vSwitch]
    S --> N
    C -->|REST API :8080| D[Flask dashboard :5000]
```

## Network topology

![The isp11 topology with 11 switches and 14 core links](docs/images/topology.png)

*The isp11 network. Faults are injected on the red link, s4-s5.*

## Dashboard

![Live dashboard with topology, path costs, events and charts](docs/images/dashboard-live.png)

*Live page: map, cost panel, events and charts (mock source, simulated data).*

![Flows rerouted around a failed link](docs/images/dashboard-replay.png)

*Replay of a simulated link failure: affected flows move to a new path.*

## How routing works

```
cost(link) = 0.4 * L + 0.4 * P + 0.2 * U

L = latency_ms / 100
P = -ln(1 - loss) / -ln(1 - 0.05)
U = utilization^2
down link: cost = infinity
```

A flow moves to a new path only when that path is at least 20% cheaper for 3 consecutive readings. A path containing a failed link is replaced immediately.

## Getting started

Requires Ubuntu 20.04 or 22.04.

```bash
git clone <repository-url>
cd <repository-folder>
bash setup.sh
source venv/bin/activate
make test
```

Run each of these in its own terminal:

```bash
make adaptive               # controller with the adaptive router
make topo                   # Mininet network
make monitor                # link monitoring
USE_MOCK=0 make dashboard   # dashboard with live data
```

Open `http://localhost:5000`.

To try the dashboard without a network, run `make dashboard` to use mock data.

## Fault injection

Faults are applied to link `s4-s5` by default.

| Fault | Command |
|---|---|
| Delay | `sudo bash topology/scenarios/delay.sh add 100ms` |
| Packet loss | `sudo bash topology/scenarios/loss.sh add 5%` |
| Bandwidth limit | `sudo bash topology/scenarios/bandwidth.sh add 2mbit` |
| Link failure | `sudo bash topology/scenarios/link_fail.sh down` |
| Double failure | `sudo bash topology/scenarios/multi_fail.sh down` |
| Reset all links | `sudo bash topology/scenarios/clear_all.sh` |

## REST API

| Method and path | Purpose |
|---|---|
| `GET /topology` | Nodes and links |
| `GET, POST /metrics` | Read or push a metrics snapshot |
| `GET /current_route` | Path, cost and route changes per flow |
| `GET /events` | Route changes and alerts |
| `GET, POST /mode` | Read or switch the active router |

## Experiments

```bash
make experiment-dry   # 4 quick runs
make experiment       # full set of 100 runs
make results          # statistics and plots
```

The study covers four routers, five fault scenarios and five repeats, with 90 s per run.

Selected results:

- **Link failure:** the adaptive router lost about 11 pings on average, compared with about 589 for hop-count routing.
- **Fairness under soft faults:** Jain's index was higher than with OSPF-style static routing under delay (0.93 vs 0.81), loss (0.83 vs 0.52) and reduced bandwidth (0.91 vs 0.48).
- **Latency under reduced bandwidth:** mean latency was 248 ms, compared with 336 ms for OSPF-style static routing.

![Pings lost per scenario and router](docs/images/packets-lost.png)

![Jain fairness index per scenario and router](docs/images/fairness.png)

## Testing

About 350 automated tests run without Mininet, Open vSwitch or Ryu, and GitHub Actions runs them on every pull request. The Dijkstra implementation is checked against NetworkX, exhaustive enumeration and Bellman-Ford, with zero mismatches.

![Dijkstra run time from 10 to 1,000 nodes](docs/images/dijkstra-runtime.png)

## Project structure

| Folder | Contents |
|---|---|
| `topology/` | Topology loader, Mininet builder, fault scripts |
| `monitoring/` | Probes, port statistics, metrics publisher |
| `routing/` | Cost model, Dijkstra, hysteresis, routers |
| `controller/` | Ryu application, flow installation, REST API |
| `dashboard/` | Flask web interface |
| `experiments/` | Runner, metrics, statistics, plots |
| `data/` | Topology files and demo data |
| `tests/`, `docs/` | Tests and documentation |

## Team

| Member | Responsibility |
|---|---|
| Simrah Ahmad (Lead) | Controller, flow installation, REST API, topology loader, integration |
| Zainab Fatima (Lead) | Cost model, Dijkstra, hysteresis, routers, fault scenarios |
| Bilquees | Monitoring |
| Zainab Saghir | Dashboard |
| Aima Naqvi | Mininet builder, experiments and evaluation |
