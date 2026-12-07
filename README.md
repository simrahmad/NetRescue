# NetRescue

**Performance-Aware Adaptive Routing Under Dynamic Network Conditions**
Computer Networks semester project, NUST SEECS.

NetRescue is a software-defined networking project. A Mininet network (an 11-switch, Abilene-style ISP backbone, `isp11`) is controlled by a Ryu controller. The controller reads live latency, packet loss, and link utilization, computes a cost per link, picks a path for every flow with Dijkstra's algorithm, and installs OpenFlow rules hop by hop. It reroutes traffic when a path becomes congested, lossy, or fails, using hysteresis to avoid route flapping. A Flask dashboard shows the live state. The adaptive router is compared with three baselines: hop count, OSPF-style static weights, and latency-only.

**Research question:** Can routing that considers live latency, loss, and congestion outperform static shortest-path routing in a realistic network, and is our Dijkstra-based algorithm correct?

## Team

| Person | Role | Folders |
|---|---|---|
| Simrah Ahmad (Lead) | Controller, REST API, integration, repository health | `controller/`, `topology/loader.py`, root files, `docs/` |
| Zainab Fatima (Lead) | Routing algorithms, scenarios, report | `routing/`, `topology/scenarios/`, `data/topologies/`, `docs/report/` |
| M3 (GitHub: b1lquees; add full name) | Monitoring | `monitoring/`, `tests/test_monitoring.py` |
| M4 (GitHub: Zainab Saghir; add full name) | Dashboard | `dashboard/`, `data/mock_metrics.json`, `data/demo_run.json`, `tests/test_dashboard*.py`, `tests/js/` |
| M5 (add name) | Experiments and evaluation | `experiments/`, `topology/isp_topo.py`, `tests/test_experiments.py`, `tests/test_isp_topo.py` |

## Repository layout

| Folder | Purpose |
|---|---|
| `data/topologies/` | Topology files (`isp11.json`, `diamond.json`) and their format |
| `topology/` | Loader (ports, interfaces), Mininet builder, failure scenario scripts |
| `controller/` | Ryu controller, per-flow rule installation, REST API |
| `routing/` | Link cost model, Dijkstra with hysteresis, the four routers, benchmark and sensitivity sweep |
| `monitoring/` | Latency, loss, throughput, and utilization measurement |
| `dashboard/` | Flask dashboard |
| `experiments/` | Experiment runner, results, and plots |
| `data/` | Topologies and mock metrics for development without a live network |
| `docs/` | Architecture, API contract, and report sections |
| `tests/` | Tests (run without Mininet or Ryu) |

## Getting started

1. Use Ubuntu 20.04 or 22.04 (a VM is fine). Windows and macOS cannot run Mininet directly.
2. Clone the repo, then from the repo root: `bash setup.sh` (installs Mininet, Open vSwitch, Ryu, iperf3 and a Python venv).
3. `source venv/bin/activate`, then `make test` to check the installation.
4. Start the stack, one terminal each (run `sudo mn -c` before and after every session):

| Terminal | Command | What it does |
|---|---|---|
| 1 | `make adaptive` | Ryu controller with the adaptive router (REST API on port 8080) |
| 2 | `make topo` | the isp11 network and the Mininet CLI (needs sudo) |
| 3 | `make monitor` | metrics publisher (needs sudo) |
| 4 | `make dashboard` | Flask dashboard on port 5000 |

Other routers: `make adaptive ROUTER=ospf_static` (also `hopcount`, `latency_only`), or switch while running: `curl -X POST localhost:8080/mode -d '{"mode": "ospf_static"}'`. `make controller` starts the hop-count baseline. Without a network or monitor, `make adaptive-dev` plus `python controller/dev_feed.py congest` shows a reroute. Another topology: `make topo TOPO=diamond` and `make adaptive TOPO=diamond`.

Inject a fault on the link `s4-s5` (the link F1 and F3 share): `sudo bash topology/scenarios/delay.sh add 100ms` (also `loss.sh`, `bandwidth.sh`, `link_fail.sh`, `multi_fail.sh`; `clear_all.sh` resets). Details: `docs/architecture.md`, `docs/api_contract.md`, `topology/scenarios/`.

The dashboard developer can work on any operating system: `python dashboard/app.py` (mock data), `USE_MOCK=replay python dashboard/app.py` (a recorded, simulated link failure, for demos without Mininet), or `python dashboard/dev_api.py` plus `USE_MOCK=0 python dashboard/app.py` (a fake controller running the real routers). `python dashboard/make_mock.py` regenerates the mock files.

Experiments (VM, network + controller + monitor running): `make experiment-dry` (4 runs, the H6 dry run), `make experiment` (100 runs, about 3 h, resumable), then `make results` (statistics and figures). Protocol and CSV schema: `experiments/PROTOCOL.md`.

## Where to start

Open your own folder, read `CONTRIBUTING.md`, and work on your own branch. The API formats are in `docs/api_contract.md` and the system design in `docs/architecture.md`.

## Timeline

Week 2: Monday 7 Dec to Sunday 13 Dec 2026. Feature freeze Friday 11 Dec, 18:00 (tag `v1-freeze`); Saturday for the full experiment run and the report; Sunday final merge and demo.
