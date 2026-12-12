# Experimental setup and results

Owner: M5 (chapter skeleton prepared from the implemented pipeline). Code: `experiments/`, `topology/isp_topo.py`. Results are from `experiments/results/results.csv`. Do not use `dashboard/sample_results.csv`: it is made up.

## 1. Setup

**Network.** isp11: 11 OpenFlow 1.3 switches (OVS), 11 hosts, 14 core links of 10 or 20 Mbit/s and 2 to 12 ms delay, built from `data/topologies/isp11.json` with explicit port numbers (`topology/isp_topo.py`, `TCLink` with bandwidth and delay). **Flows.** Three TCP flows (iperf3) run at the same time: F1 h1 to h11, F2 h3 to h10 (control: its path does not use s4-s5), F3 h2 to h8; on the starting paths F1 and F3 both cross s4-s5. One continuous ping (every 0.2 s) runs beside each flow. **Routers.** `hopcount` (fewest hops), `ospf_static` (Dijkstra with static capacity-based weights, the fair baseline), `latency_only` (live latency only), `adaptive` (latency, loss and utilization, with hysteresis: margin 20 %, 3 confirmations). **Scenarios**, all on s4-s5 at t = 15 s and cleared at t = 75 s: `delay` (+100 ms), `loss` (5 %), `bandwidth` (2 Mbit/s), `link_fail`, `multi_fail` (s4-s5 and s5-s7).

**Run timeline.** 90 s per run: 0 to 15 s warm-up, 15 to 75 s impairment window, 75 to 90 s recovery. Before each run the controller is reset with `POST /mode`, so no state leaks between runs; afterwards `clear_all.sh` and a 10 s settle. 4 routers x 5 scenarios x 5 repeats = 100 runs, in a seeded random order (seed 2026) so no router is systematically run first or at the same time of day; the runner resumes after a crash and writes one CSV row per run. Full protocol: `experiments/PROTOCOL.md`.

## 2. Metrics

All metrics except route changes are computed over the impairment window.

* **Recovery time.** Pre-event rate = mean of F1's per-second throughput from t0 + 5 s to the event. Threshold = 80 % of it. Recovery time = time from the scenario script's `EVENT` line to the start of the first 3-second run at or above the threshold that follows the first second below it. Never below: 0. Not back before the scenario is cleared: censored at 60 s and counted (`recovered = 0`), so a static router that cannot reroute reports a lower bound, not a true recovery time. Resolution 1 s.
* **Packets lost:** pings without a reply, summed over the three flows. **Mean and p95 latency:** of the answered pings of all flows. **Throughput:** sum over the flows of each flow's mean rate. **Fairness:** Jain's index (sum x)^2 / (3 sum x^2) of the three per-flow means. **Route changes:** real path switches during the run, from the controller.

## 3. Statistics

Mean, sample standard deviation and a 95 % confidence interval from the t distribution (n-1 degrees of freedom) per scenario, router and metric. Each router is compared with `ospf_static` and with `hopcount` by Welch's t-test and the Mann-Whitney U test, with Cohen's d (pooled standard deviation) as the effect size and Holm-corrected p-values across the comparisons of each metric. With 5 repeats the smallest possible two-sided Mann-Whitney p-value is 0.008 and normality cannot be checked, so conclusions rest on the size of the effect and the interval, not on a single p-value. The code (`experiments/stats.py`) is checked against SciPy and against hand computed intervals in `tests/test_experiments.py`.

## 4. Results

All numbers are from `experiments/results/results.csv` (100 runs, n = 5 per cell). Full tables: `experiments/results/summary.md`. Figures: `bars_recovery_time_s.png`, `bars_packets_lost.png`, `bars_p95_latency_ms.png`, `bars_throughput_mbps.png`, `bars_fairness_jain.png`, `bars_route_changes.png`, `bars_ping_recovery_s.png`, `latency_box.png`, `reroute_series.png`.

**Throughput-based recovery was not usable.** The 80 % threshold was reached in almost no run (censored at 60 s in 3 to 5 of 5 runs in most cells). After a failure, F1 shares a 10 Mbit/s detour with the other flows and gets about 3 Mbit/s, below the threshold for every router. We report it but do not rank routers with it. We added **ping recovery**: the time from the event until 10 consecutive F1 pings are answered after the first loss (0 if no ping is lost).

**Hard failures (`link_fail`, `multi_fail`).** `hopcount` never reroutes and loses 588.8 and 589.0 pings on average, with ping recovery of about 60 s (the whole window). The other three routers lose 10.8 to 19.8 pings (p < 0.001 against hopcount) and recover in 0.8 to 2.6 s on `link_fail`. Adaptive has the lowest mean loss on `link_fail` (10.8 vs 19.0 for `ospf_static`) and the fastest ping recovery (0.76 vs 2.01 s), but neither difference is significant (Holm p = 1.0 and 0.77). On `multi_fail`, one adaptive run needed 33 s, giving a mean of 8.18 s (sd 14.0); we keep it.

**Degradations (`delay`, `loss`).** In `delay`, packet loss (4.6 to 5.4) and mean latency (138 to 142 ms) are the same for all routers. In `loss`, `latency_only` has the lowest mean latency (57.5 ms vs 72.8 for `ospf_static`, p < 0.001); adaptive does not differ significantly from `ospf_static` (84.5 ms, p = 0.135). Adaptive improves fairness (Jain 0.82 vs 0.52).

**Congestion (`bandwidth`).** Both load-aware routers cut mean latency (adaptive 248 ms, `latency_only` 238 ms, `ospf_static` 336 ms; p < 0.001) and raise fairness (0.91 and 0.84 vs 0.48). Their aggregate throughput is lower (6.96 and 8.09 vs 11.6 Mbit/s).

**Route changes.** Adaptive makes 28.2 (`delay`), 26.8 (`loss`) and 34.6 (`bandwidth`) route changes per run, against 0 for the static routers and 4.4, 8.4 and 26.4 for `latency_only`.

**Adaptive vs `latency_only`** (extra analysis after the main tests: 35 comparisons, Welch's t-test with Holm correction). Adaptive is never significantly better. It is significantly worse for p95 latency in `delay` (168.9 vs 157.0 ms, p = 0.031) and for mean and p95 latency in `loss` (84.5 vs 57.5 ms, p = 0.022; 153.1 vs 104.8 ms, p = 0.008).

## 5. Discussion

1. **Hard failures.** Reactive routing is decisive. `hopcount` never recovers. `ospf_static` also reroutes on a hard failure (4 route changes per run), so the useful comparison is among the reactive routers, and there the differences are not significant at n = 5.
2. **Do the extra cost terms help?** The data do not show a benefit of loss and utilization over latency alone. In `loss` they raise fairness (Holm p = 0.055, not significant) but worsen latency.
3. **Hysteresis.** Adaptive leaves a down link at once and its ping recovery on `link_fail` is about 1 s. We did not measure the hysteresis delay for `delay` and `loss`, because ping recovery does not measure an outage there.
4. **Oscillation (hypothesis, not tested).** The utilization term depends on the traffic the router moves. The 27 to 35 route changes per run fit this, but we did not isolate the cause.
5. **Throughput and fairness.** Load-aware routing trades aggregate throughput for lower latency and fairer sharing.

## 6. Threats to validity

Mininet is an emulator on one machine: scheduling jitter, no hardware queues. Impairments are one-directional (s4 to s5) while the reverse path stays healthy. One topology, one fault location, three flows and 5 repeats limit generality. Results depend on the cost weights (0.4, 0.4, 0.2), the hysteresis settings and the monitoring interval; the sensitivity sweep in `04_evaluation_of_routing.md` was run on synthetic traces, not on Mininet. Recovery time has a 1 s resolution and uses F1 only. The ping and iperf3 traffic are separate flows through the same links, so ICMP latency can differ from TCP delay. Hopcount's low mean latency in the failure scenarios counts only answered pings, because most of its pings get no reply.

## 7. Deviations from the protocol

1. Link queues were set to 50 packets after the first dry run, because the default 1000-packet queues gave about 1.7 s latency for every router (`dry_run_bufferbloat.csv`).
2. Throughput recovery was unreachable, so ping recovery was added.
3. Two earlier full runs were discarded because duplicate controller and monitor processes contaminated them (hopcount showed route changes). The final 100 runs used one controller and one monitor, checked before the run.
4. iperf3 logs appended across retries, so the runner now deletes old logs at the start of each run.
5. The adaptive vs `latency_only` comparison was added after the main tests.
