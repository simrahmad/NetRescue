# Experiment protocol and results schema (v2)

Owner: M5. Status: written before any run; changes after the freeze must be announced to the team.

## 1. Question and design

Does routing that uses live latency, loss and utilization recover faster and carry traffic better than static routing when the network is impaired? Four routers (`hopcount`, `ospf_static`, `latency_only`, `adaptive`) x five scenarios (`delay`, `loss`, `bandwidth`, `link_fail`, `multi_fail`) x at least 5 repeats = 100 runs (200 with 10 repeats).

Network `isp11` (11 switches, 14 links, 11 hosts). Three simultaneous TCP flows: F1 h1 to h11 (Seattle to New York), F2 h3 to h10 (control flow; its path does not use s4-s5), F3 h2 to h8. On the starting paths F1 and F3 both cross s4-s5.

## 2. Timeline of one run (90 s)

| time | what happens |
|---|---|
| before t0 | `clear_all.sh`; `POST /mode {router}` (resets the controller); 2 s for the rules to reach the switches |
| t0 | iperf3 TCP clients for F1, F2, F3 (90 s, 1 s reports) and one ping per flow (every 0.2 s) start. Each flow starts 0 to 0.5 s after t0 (seeded) |
| t0 + 0 to 15 s | warm-up with all three flows. The pre-event throughput of F1 is its mean from t0 + 5 s (TCP slow start excluded) to the event |
| t0 + 15 s | the scenario script is applied; its `EVENT <epoch>` line is the **event time** |
| t0 + 15 to 75 s | **impairment window** (60 s). All metrics except `route_changes` are computed here |
| t0 + 75 s | the scenario is cleared (`clear` / `up`) |
| t0 + 75 to 90 s | recovery and settle (not measured, except that traffic keeps running) |
| after | logs read, `clear_all.sh`, 10 s settle before the next run |

Impairments are applied to the link s4-s5 in the direction s4 to s5 (the direction of F1 and F3); `link_fail` and `multi_fail` take both directions down. `multi_fail` also takes down s5-s7.

## 3. Metrics (one CSV row per run)

| column | definition |
|---|---|
| `run_id` | scenario number x 100000 + router number x 1000 + repeat (stable when repeats are added) |
| `scenario`, `router`, `repeat` | identify the run (`router` replaces the old `mode`) |
| `recovery_time_s` | see 3.1 |
| `packets_lost` | pings with no reply, sent in the impairment window, summed over the three flows |
| `avg_latency_ms` | mean RTT of the answered pings of all three flows in the window |
| `p95_latency_ms` | 95th percentile of the same samples (linear interpolation) |
| `throughput_mbps` | aggregate goodput: sum over the flows of each flow's mean iperf3 rate in the window |
| `fairness_jain` | Jain's index of the three per-flow mean rates: (sum x)^2 / (3 sum x^2); 1 = equal, 1/3 = one flow takes all |
| `route_changes` | real path switches of all flows during the run (`GET /current_route`, summed); the first path is not counted |
| `recovered` | 1 if F1 recovered inside the window, 0 if `recovery_time_s` is censored |
| `seed` | 2026 + repeat: seeds the flow start offsets; the run order uses seed 2026 |

Empty cells mean "could not be measured" (never a fake zero).

### 3.1 Recovery time

Pre-event rate = mean of F1's per-second throughput from t0 + 5 s to the event. Threshold = 0.8 x pre-event rate. **Recovery time = the time from the EVENT line to the start of the first run of 3 consecutive one-second samples at or above the threshold that follows the first sample below it.**

* F1 never falls below the threshold after the event: `recovery_time_s = 0` (nothing to recover from; the scenario did not hurt F1 at this threshold).
* F1 falls and returns for 3 s before the scenario is cleared: that time, `recovered = 1`.
* F1 does not return before the clear time: **censored** at 60 s (clear time minus event time), `recovered = 0`. The value is a lower bound. Tables report the number of censored runs; the router did not fix the problem (it only recovers when the scenario is cleared).

Resolution is 1 s (iperf3 reports once per second). Controller reaction time (probe period 1.5 s x 3 confirmations) is therefore visible, but differences below 1 s are not.

## 4. Order, repeats, seed

All (scenario, router, repeat) combinations are shuffled once with a fixed seed (2026), so no router is systematically first or run at the same time of day, and the order is identical on every start. Rows already in the CSV are skipped (resume). A failed run (missing logs, wrong controller mode, no F1 traffic) is retried once, then logged in `results/failures.log` and left for the next start.

Commands (VM, network + controller + monitor running):

    sudo -E venv/bin/python experiments/run_experiment.py --preset dry     # H6: 4 runs, link_fail, about 8 min
    sudo -E venv/bin/python experiments/run_experiment.py                  # 100 runs, about 3 h
    sudo -E venv/bin/python experiments/run_experiment.py --repeats 10     # adds the missing 100 runs
    python3 experiments/stats.py && python3 experiments/plots.py           # = make results

The dry run writes `results/dry_run.csv`, the full run `results/results.csv`. Do not mix them. Optional: `--background-mbps 3` adds a UDP load h4 to h5 over s4-s5 (bandwidth case); report it if used.

## 5. Statistics

Per scenario, router and metric: n, mean, sample standard deviation, 95 % confidence interval of the mean (Student t, n-1 df). Against each baseline (`ospf_static`, `hopcount`): Welch's t-test, Mann-Whitney U, Cohen's d (pooled sd), and Holm-corrected Welch p-values within each metric and baseline. With 5 repeats the Mann-Whitney test cannot give a p-value below 0.008, and normality is unverifiable, so both tests are reported and conclusions rest on effect size plus interval, not on one p-value.

## 6. Known limits (state them in the report)

* Mininet is an emulator: one machine, kernel scheduling jitter, no real queues of a router.
* Impairments are one-directional (s4 to s5); the reverse (ACK) path is healthy.
* Results depend on the cost weights (0.4, 0.4, 0.2) and the hysteresis defaults (margin 20 %, 3 confirmations); see the sensitivity sweep in `docs/report/04_evaluation_of_routing.md`.
* One topology and one fault location; three flows only.
* Throughput resolution 1 s; ping interval 0.2 s (loss resolution 0.2 s of traffic).
* `hopcount` and `ospf_static` are static: they cannot recover from a fault on their path (censored recovery) and that is expected, not a bug.
