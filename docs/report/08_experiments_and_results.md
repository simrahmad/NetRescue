# Experimental setup and results

Owner: M5 (chapter skeleton prepared from the implemented pipeline). Code: `experiments/`, `topology/isp_topo.py`. **No measured results exist yet**: every `RESULT` marker below is filled from `experiments/results/summary.md` after the full run (Sat 12 Dec). Do not use `dashboard/sample_results.csv`: it is made up.

## 1. Setup

**Network.** isp11: 11 OpenFlow 1.3 switches (OVS), 11 hosts, 14 core links of 10 or 20 Mbit/s and 2 to 12 ms delay, built from `data/topologies/isp11.json` with explicit port numbers (`topology/isp_topo.py`, `TCLink` with bandwidth and delay). **Flows.** Three TCP flows (iperf3) run at the same time: F1 h1 to h11, F2 h3 to h10 (control: its path does not use s4-s5), F3 h2 to h8; on the starting paths F1 and F3 both cross s4-s5. One continuous ping (every 0.2 s) runs beside each flow. **Routers.** `hopcount` (fewest hops), `ospf_static` (Dijkstra with static capacity-based weights, the fair baseline), `latency_only` (live latency only), `adaptive` (latency, loss and utilization, with hysteresis: margin 20 %, 3 confirmations). **Scenarios**, all on s4-s5 at t = 15 s and cleared at t = 75 s: `delay` (+100 ms), `loss` (5 %), `bandwidth` (2 Mbit/s), `link_fail`, `multi_fail` (s4-s5 and s5-s7).

**Run timeline.** 90 s per run: 0 to 15 s warm-up, 15 to 75 s impairment window, 75 to 90 s recovery. Before each run the controller is reset with `POST /mode`, so no state leaks between runs; afterwards `clear_all.sh` and a 10 s settle. 4 routers x 5 scenarios x 5 repeats = 100 runs (200 if 10 repeats fit), in a seeded random order (seed 2026) so no router is systematically run first or at the same time of day; the runner resumes after a crash and writes one CSV row per run. Full protocol: `experiments/PROTOCOL.md`.

## 2. Metrics

All metrics except route changes are computed over the impairment window.

* **Recovery time.** Pre-event rate = mean of F1's per-second throughput from t0 + 5 s to the event. Threshold = 80 % of it. Recovery time = time from the scenario script's `EVENT` line to the start of the first 3-second run at or above the threshold that follows the first second below it. Never below: 0. Not back before the scenario is cleared: censored at 60 s and counted (`recovered = 0`), so a static router that cannot reroute reports a lower bound, not a true recovery time. Resolution 1 s.
* **Packets lost:** pings without a reply, summed over the three flows. **Mean and p95 latency:** of the answered pings of all flows. **Throughput:** sum over the flows of each flow's mean rate. **Fairness:** Jain's index (sum x)^2 / (3 sum x^2) of the three per-flow means. **Route changes:** real path switches during the run, from the controller.

## 3. Statistics

Mean, sample standard deviation and a 95 % confidence interval from the t distribution (n-1 degrees of freedom) per scenario, router and metric. Each router is compared with `ospf_static` and with `hopcount` by Welch's t-test and the Mann-Whitney U test, with Cohen's d (pooled standard deviation) as the effect size and Holm-corrected p-values across the comparisons of each metric. With 5 repeats the smallest possible two-sided Mann-Whitney p-value is 0.008 and normality cannot be checked, so conclusions rest on the size of the effect and the interval, not on a single p-value. The code (`experiments/stats.py`) is checked against SciPy and against hand computed intervals in `tests/test_experiments.py`.

## 4. Results

RESULT Table 1: recovery time (mean, sd, 95 % CI, p vs `ospf_static` and `hopcount`) per scenario and router: `summary.md`, section `recovery_time_s`. Figure: `bars_recovery_time_s.png`.

RESULT Table 2: packets lost, p95 latency, throughput (same layout). Figures: `bars_packets_lost.png`, `bars_p95_latency_ms.png`, `bars_throughput_mbps.png`.

RESULT Figure: one `link_fail` run of `adaptive` with the event, the clear time, the 80 % threshold and F1's recovery: `reroute_series.png`. Figure: per-ping latency in the window, `latency_box.png`. Fairness and route changes: `bars_fairness_jain.png`, `bars_route_changes.png`.

## 5. Discussion (to be written from the results)

Write one paragraph per scenario and answer, for each, which router is best, by how much (effect size and interval), and why. The honest cases to examine, whatever the data say:

1. **Static routers cannot recover.** `hopcount` and `ospf_static` keep a dead or throttled link on their path until the fault is cleared, so their recovery time is censored at 60 s for `link_fail`, and the interesting comparison is adaptive against `latency_only`. State the number of censored runs.
2. **Where adaptive and `latency_only` tie.** A delay fault is visible in latency alone, so the loss and utilization terms should add nothing there. If the data confirm it, say so: the extra terms are justified only by the loss and bandwidth scenarios.
3. **Hysteresis delay.** `adaptive` waits for 3 confirmations at a 1.5 s monitoring interval (about 4.5 s) before leaving a degraded path, but leaves a down link at once. Compare its recovery time for `delay` and `loss` (degradation) with `link_fail` (hard failure).
4. **Probe overhead and noise.** The monitor's loss estimate has a 10-point resolution per reading (`06_monitoring.md`), so the loss scenario may show late or unstable decisions. Report the number of route changes.
5. **Oscillation.** The utilization term depends on the traffic the router itself moves; the bandwidth scenario can make flows swap links. Look at `route_changes` and the reroute time series.
6. **Throughput and fairness.** A router that moves F1 and F3 onto the same alternative link can recover quickly and still lower the aggregate rate or fairness. Report it if it happens.

## 6. Threats to validity

Mininet is an emulator on one machine: scheduling jitter, no hardware queues. Impairments are one-directional (s4 to s5) while the reverse path stays healthy. One topology, one fault location, three flows and 5 repeats limit generality. Results depend on the cost weights (0.4, 0.4, 0.2), the hysteresis settings and the monitoring interval; the sensitivity sweep in `04_evaluation_of_routing.md` was run on synthetic traces, not on Mininet. Recovery time has a 1 s resolution and uses F1 only. The ping and iperf3 traffic are separate flows through the same links, so ICMP latency can differ from TCP delay.
