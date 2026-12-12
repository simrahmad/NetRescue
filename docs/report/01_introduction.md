# Introduction

Owner: Zainab Fatima (draft prepared from the implemented code and the other report sections).
Status: draft. The contributions list is final; the last paragraph of section 4 is filled in from
`08_experiments_and_results.md`.

## 1. Problem

Most production networks still route on static weights. OSPF and IS-IS compute shortest paths
from link weights that an operator sets once, usually from link capacity, and they only react to
a change in topology: a link that fails is removed, but a link that becomes slow, lossy or
congested keeps carrying traffic until it fails completely or someone changes its weight. For
interactive and real-time traffic a link with 100 ms of extra delay or 5 % loss is almost as bad
as a dead one, yet a static router does not see it.

Software-defined networking (SDN) separates the control plane from the switches. A central
controller sees the whole topology, can read live measurements and can install a new path on
every switch along it in one step. This makes it possible to route on the current state of the
network instead of a fixed weight. It also raises two questions that this project answers
experimentally: does routing on live measurements actually improve delivery under realistic
faults, and can it be done without the classic weakness of load-sensitive routing, route
flapping, where traffic moves to a link, makes it look worse, and moves back.

## 2. Research question

> Can routing that considers live latency, loss and congestion outperform static
> shortest-path routing in a realistic network, and is our Dijkstra-based algorithm correct?

The question has two parts. The first is empirical and is answered by controlled Mininet
experiments (`08_experiments_and_results.md`). The second is about the implementation and is
answered by testing the algorithm against independent references (`04_evaluation_of_routing.md`).

## 3. Approach

NetRescue is a closed control loop on an 11-switch, Abilene-style ISP backbone (`isp11`) emulated
in Mininet with Open vSwitch and controlled by a Ryu controller over OpenFlow 1.3. Every 1.5 s a
monitor measures latency, loss and utilization on each of the 14 core links separately, using
probes pinned to one link each (`06_monitoring.md`). The controller turns each reading into a
link cost, runs Dijkstra per flow, and installs the chosen path hop by hop
(`03_routing_and_scenarios.md`, `05_system_architecture.md`). Hysteresis (a 20 % improvement
margin confirmed over 3 readings) prevents flapping on degraded links, while a link that goes
down is left at once. A Flask dashboard shows the live topology, the paths and the events
(`07_dashboard.md`).

The adaptive router is compared with three baselines that run in the same controller and are
selected through the same REST call, so only the routing decision differs between them: hop count
(fewest hops), `ospf_static` (Dijkstra on static capacity-based weights, the fair stand-in for
OSPF) and `latency_only` (live latency, nothing else). Five faults are injected on the link that
two of the three test flows share: added delay, packet loss, reduced bandwidth, a link failure and
a double failure.

## 4. Contributions

1. **A link cost model with a justified form.** The cost is additive, so Dijkstra stays correct;
   loss enters as -ln(1 - p), so the path term equals the exact end-to-end loss; utilization is
   convex, so moderately loaded links are not penalised. The reference constants were chosen from
   a sensitivity sweep rather than assumed.
2. **A verified routing algorithm.** Dijkstra with deterministic tie-breaking, checked against
   NetworkX on 2000 random graphs and 106,214 source/target pairs, against exhaustive path
   enumeration and Bellman-Ford, with zero mismatches; ten deliberately broken versions were all
   caught by the tests.
3. **Per-link measurement.** DSCP-marked probes pinned to one link each, so alternative paths are
   measured before traffic needs them.
4. **A controlled comparison** of four routers under five faults, with a written protocol
   (`experiments/PROTOCOL.md`; deviations are listed in `08_experiments_and_results.md`), randomised run order, confidence intervals and effect sizes.
5. **A reproducible system**: one topology file drives every component, more than 370 tests run
   without Mininet on every pull request, and the experiment runner resumes after a crash.

**Headline finding.** In 100 Mininet runs (n = 5 per cell), reactive routing cut the packets lost in a link failure from about 589 (hop count) to about 11 (adaptive), and ping recovery from about 60 s to about 1 s. Adaptive was not significantly different from static OSPF-style routing on hard failures (19 pings, about 2 s), and adding loss and utilization to a latency-based cost gave no measurable gain over latency-only routing; it increased route changes and worsened latency under loss. Under bandwidth congestion, load-aware routing cut mean latency from 336 to 248 ms and raised fairness, at the cost of lower aggregate throughput.

## 5. Structure of the report

Section 2 gives the background and related work. Section 3 describes the topology, the cost
model, the algorithm and the fault scenarios, and section 4 evaluates the routing layer offline
(correctness, complexity, sensitivity). Section 5 describes the system architecture, section 6
the monitoring and section 7 the dashboard. Section 8 presents the experimental setup and
results, and section 9 concludes.
