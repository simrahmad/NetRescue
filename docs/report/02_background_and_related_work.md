# Background and related work

Owner: Zainab Fatima. Status: draft. References are listed at the end of the section.

## 1. Shortest-path routing with static weights

Link-state protocols such as OSPF [1] and IS-IS flood the topology to every router and compute
shortest paths with Dijkstra's algorithm [2]. The weights are configured by the operator; a
common default (Cisco's) sets the weight inversely proportional to the link's bandwidth. The
weights change only when the operator changes them, and paths change only when the topology does.
Traffic engineering on top of OSPF therefore means choosing good static weights offline for an
expected traffic matrix [3]. Equal-cost multipath (ECMP) spreads load over paths of the same
weight but does not react to their quality. Our `ospf_static` baseline reproduces this behaviour:
Dijkstra on fixed capacity-based weights, failover on link loss only. The `hopcount` baseline is
the simplest case, every link weighing 1, as in distance-vector protocols like RIP.

## 2. Load- and delay-sensitive routing

Routing on measured conditions is not new. The ARPANET used delay-based link metrics from 1979,
and the experience was instructive: under heavy load the metric caused traffic to oscillate
between paths, because moving traffic onto a link raised its measured delay and pushed traffic
off again. The revised metric of Khanna and Zinky [4] bounded how much a link's cost could change
per update and how far it could rise above an idle link, which damped the oscillation. Two lessons
carry over directly to NetRescue. First, a cost that depends on the traffic the router itself
places needs damping; we use a margin and a confirmation count per flow instead of limiting the
metric itself. Second, a hard failure and a degradation should be treated differently: a down
link is left at once, a degraded link only after the improvement is confirmed.

## 3. Software-defined networking

OpenFlow [5] lets a controller install match-action rules on switches through a standard
protocol, so the routing decision moves from every router to one program with a global view.
This makes per-flow paths and fast, consistent rerouting possible, and it is the basis of large
production traffic-engineering systems. Google's B4 [6] and Microsoft's SWAN [7] centrally
allocate inter-datacenter WAN capacity among services and reach far higher link utilization than
shortest-path routing. Hedera [8] schedules large flows in a datacenter fabric using measured
demand instead of static hashing. These systems optimise mainly for throughput and utilization
on networks with well-known demand. NetRescue addresses a smaller, complementary question:
reacting per flow to measured latency, loss and congestion of individual links, and quantifying
how much that helps against static routing on an ISP-like backbone.

## 4. Measuring links

Adaptive routing is only as good as its measurements. Controllers can read port and flow counters
from the switches (OpenFlow statistics requests) to estimate throughput and utilization;
latency and loss require active probes. A known difficulty is that probes follow the same rules
as data, so they measure only the paths in use. NetRescue pins one ICMP probe per link with a
DSCP mark and dedicated high-priority rules, so unused alternative links are measured as well
(`06_monitoring.md`). The cost is a small, fixed probe load, quantified in
`data/monitoring_overhead.md`.

## 5. Emulation and evaluation

Mininet [9] runs a whole network of virtual hosts and Open vSwitch switches on one machine using
Linux network namespaces, with link bandwidth, delay and loss shaped by `tc`. Its results depend
on the host's scheduling, so experiments must be repeated and reported with confidence
intervals, not single runs. The topology follows the Abilene research backbone, a standard
ISP-scale test topology (also distributed in the Internet Topology Zoo [10]). Fairness between
flows is reported with Jain's index [11].

## 6. Position of this work

Compared with the systems above, NetRescue is small in scale but explicit in its evaluation: the
same controller runs four routers that differ only in their cost function and decision rule, the
faults are injected at a fixed time on a fixed link, the run order is randomised, and the routing
algorithm itself is verified against independent references. The contribution is therefore not a
new routing paradigm but a careful, reproducible answer to whether live, multi-metric link costs
with hysteresis beat static weights under specific, realistic faults.

## References

1. J. Moy, "OSPF Version 2," RFC 2328, IETF, 1998.
2. E. W. Dijkstra, "A note on two problems in connexion with graphs," *Numerische Mathematik*,
   vol. 1, pp. 269-271, 1959.
3. B. Fortz and M. Thorup, "Internet traffic engineering by optimizing OSPF weights," in *Proc.
   IEEE INFOCOM*, 2000.
4. A. Khanna and J. Zinky, "The revised ARPANET routing metric," in *Proc. ACM SIGCOMM*, 1989.
5. N. McKeown et al., "OpenFlow: enabling innovation in campus networks," *ACM SIGCOMM Computer
   Communication Review*, vol. 38, no. 2, 2008.
6. S. Jain et al., "B4: experience with a globally-deployed software defined WAN," in *Proc. ACM
   SIGCOMM*, 2013.
7. C.-Y. Hong et al., "Achieving high utilization with software-driven WAN," in *Proc. ACM
   SIGCOMM*, 2013.
8. M. Al-Fares et al., "Hedera: dynamic flow scheduling for data center networks," in *Proc.
   USENIX NSDI*, 2010.
9. B. Lantz, B. Heller and N. McKeown, "A network in a laptop: rapid prototyping for
   software-defined networks," in *Proc. ACM HotNets*, 2010.
10. S. Knight et al., "The Internet Topology Zoo," *IEEE Journal on Selected Areas in
    Communications*, vol. 29, no. 9, 2011.
11. R. Jain, D. Chiu and W. Hawe, "A quantitative measure of fairness and discrimination for
    resource allocation in shared computer systems," DEC Research Report TR-301, 1984.
