# Conclusion

Owner: Zainab Fatima. Status: final. Results are taken from `experiments/results/summary.md` and `08_experiments_and_results.md` after the
full run (Sat 12 Dec). Do not fill them from `dashboard/sample_results.csv`: it is made up.

## 1. Summary

NetRescue is an SDN control loop that measures latency, loss and utilization on every link of an
11-switch ISP backbone every 1.5 s, turns them into an additive link cost, and reroutes each flow
with Dijkstra when its path becomes slow, lossy, congested or fails. Hysteresis (20 % margin, 3
confirmations) damps reactions to degradations, while a failed link is left at once. The adaptive
router was compared with hop-count, static OSPF-style and latency-only routing under five faults
injected on a shared link.

## 2. Is the algorithm correct?

Yes, within what testing can show. The Dijkstra implementation agreed with NetworkX on 2000
random graphs and all 106,214 source/target pairs, with exhaustive path enumeration and with
Bellman-Ford, with no mismatch; six structural properties and 16 edge cases held, and ten
deliberately broken versions were all detected. Its run time grows as O(E log V), and a decision
round for three flows on isp11 takes under 1 ms, so routing is never the bottleneck of the loop
(`04_evaluation_of_routing.md`).

## 3. Does adaptive routing outperform static routing?

On hard failures (`link_fail`, `multi_fail`), reactive routing is decisive. Adaptive loses about 11 pings and recovers in about 1 s on `link_fail`, against about 589 lost pings and about 60 s for hop count (p < 0.001). Against `ospf_static` (19 pings, about 2 s) the difference is not significant at n = 5. Throughput-based recovery was censored in almost all runs, so we use ping recovery (see `08_experiments_and_results.md`).

* Hard failures (`link_fail`, `multi_fail`): hop count never recovers; `ospf_static`, `latency_only` and `adaptive` all reroute within a few seconds and are statistically indistinguishable at n = 5.
* Degradations (`delay`, `loss`): no router is clearly better in `delay`. In `loss`, adaptive's mean latency is not significantly different from `ospf_static` (p = 0.135) and is worse than `latency_only`, but its fairness is higher (0.82 vs 0.52). We did not measure the hysteresis delay (about 4.5 s) separately.
* Congestion (`bandwidth`): adaptive cuts mean latency from 336 to 248 ms and raises fairness from 0.48 to 0.91, at the cost of lower aggregate throughput (7.0 vs 11.6 Mbit/s) and 34.6 route changes per run, which suggests flows moved often.

Does `adaptive` add anything over `latency_only`? In our data, no. It was never significantly better, and it was significantly worse for p95 latency in `delay` and for mean and p95 latency in `loss` (Holm-corrected, additional analysis). It also made more route changes. The expectation that the loss and utilization terms would help in `loss` and `bandwidth` was not confirmed.

Overall: on one topology, one fault location and three flows, with n = 5 per cell, reactive routing greatly improves recovery from failures and load-aware routing improves latency and fairness under congestion, but the composite cost did not outperform latency-only routing.

## 4. Limitations

The experiments run in Mininet on one machine, with one topology, one fault location and three
flows, so the results show how the routers compare under these conditions, not in general. The
cost weights, hysteresis settings and reference constants were tuned on synthetic traces and
one Mininet setting. Faults are one-directional, recovery time is measured on one flow at 1 s
resolution, and the loss estimate has a 10-point resolution per reading. Full list:
`08_experiments_and_results.md`, section 6.

## 5. Future work

* Adapt the hysteresis to the fault: react faster when loss or latency jumps sharply, slower when
  a change is small.
* Split traffic over several paths instead of moving a whole flow, to avoid oscillation under
  congestion.
* Measure one-way delay and loss per direction instead of round trip.
* Evaluate on more topologies from the Internet Topology Zoo, with more flows and faults at
  random locations.
* Run the controller against hardware switches or a larger emulation to check that the per-link
  probe load stays small.
