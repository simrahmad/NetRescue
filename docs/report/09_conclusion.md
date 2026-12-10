# Conclusion

Owner: Zainab Fatima. Status: skeleton. Sections 1 and 2 are final; every `RESULT` marker is
filled in from `experiments/results/summary.md` and `08_experiments_and_results.md` after the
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

RESULT: answer per fault class, with the effect size and 95 % interval for recovery time and
packets lost of `adaptive` against `ospf_static`:

* Hard failures (`link_fail`, `multi_fail`): RESULT. State how many static runs were censored at
  60 s.
* Degradations (`delay`, `loss`): RESULT. Include the cost of hysteresis (about 4.5 s before
  leaving a degraded path).
* Congestion (`bandwidth`): RESULT. Report route changes and whether flows oscillated.

RESULT: does `adaptive` add anything over `latency_only`? Expected only for `loss` and
`bandwidth`; state whether the data confirm it.

RESULT: one sentence answering the research question as a whole, with its scope (one topology,
one fault location, three flows, n = 5 per cell).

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
