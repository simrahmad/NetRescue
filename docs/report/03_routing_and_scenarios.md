# Link cost, routing algorithm and failure scenarios

Owner: Zainab Fatima. Code: `routing/`, `topology/scenarios/`, `data/topologies/`.
Tests: `tests/test_routing*.py`, `tests/test_dijkstra_correctness.py`, `tests/test_scenarios.py`.
Evaluation (correctness, complexity, sensitivity): `04_evaluation_of_routing.md`.

## 1. Topology

`data/topologies/isp11.json` is an Abilene-style ISP backbone: 11 switches, 11 hosts
(h*k* = 10.0.0.*k* on s*k*), 14 core links of 20 or 10 Mbit/s and 2-12 ms delay. `diamond.json`
is the original 4-switch test topology. Both use the same schema (see
`data/topologies/README.md`). Port numbers are derived from the file: port 1 of every switch is
its host port (reserved even when the switch has no host), core ports are 2, 3, 4... in the order
the links appear in the file. The link order must therefore never be changed.

Three flows are used in all experiments: F1 h1->h11, F2 h3->h10 (control flow, never touches
s4-s5) and F3 h2->h8. Default paths: F1 s1-s4-s5-s7-s8-s11, F3 s2-s4-s5-s7-s8, F2 s3-s6-s9-s10.
F1 and F3 share the link s4-s5, which is where all faults are injected.

## 2. Cost model (v2)

    C(link) = alpha*L + beta*P + gamma*U          alpha, beta, gamma = 0.4, 0.4, 0.2
    L = latency_ms / 100                          (unclipped)
    P = -ln(1 - p) / -ln(1 - 0.05)                (p = loss fraction, capped at 0.99)
    U = utilization^2                             (or min(u/(1-u), 10) as option "mm1")
    down link: C = infinity

**Why this form.**

* *Additive per link.* Dijkstra is only correct when the path cost is the sum of non-negative
  link costs. Every term is non-negative and finite for any usable link; only a `down` link is
  infinite, and the algorithm treats it as absent.
* *No clipping.* Version 1 clipped each term to [0,1]. A 300 ms link then cost the same as a
  200 ms link, and the router could not tell "bad" from "much worse". Unclipped terms keep the
  ranking meaningful at every severity.
* *Loss as -ln(1-p).* End-to-end delivery probability of a path is the product of the per-link
  delivery probabilities, so taking -ln turns that product into a sum. The path term then equals
  -ln(1 - path loss), exactly, and Dijkstra minimises the path loss. A plain sum of percentages
  would only be an approximation.
* *Convex utilization.* Queueing delay grows faster than linearly as a link fills. u^2 is
  nearly free at low load (0.3 -> 0.09) and expensive near saturation (0.9 -> 0.81), so
  moderately loaded links are not penalised but nearly full ones are avoided.
* *Missing data.* No latency reading counts as 1000 ms (worst case); missing loss/utilization
  count as 0. A missing reading therefore never makes a link look better than a measured one.

**Reference constants.** L_ref = 100 ms and P_ref = 5 % are the values at which a term equals 1.
They decide how the three terms trade off against each other. P_ref was originally 10 %; the
sensitivity sweep (04, section 3) showed that with 10 % a 5 % loss fault is only 0.5 of a cost
unit, too small to beat the 20 % margin, so the router left the lossy link in 50 % of runs
(never at 20 %). With 5 % the loss scenario is detected in every run. The constants are
therefore justified by the sweep, not just asserted.

## 3. Algorithm and hysteresis

`routing/dijkstra.py` implements Dijkstra with a binary heap (O(E log V)). It keeps a
predecessor map, stops once the destination is final, rejects negative costs up front, and treats
infinite/None/NaN edges as absent. Ties are broken by the lowest node name in natural order
(s2 before s10), so the result does not depend on insertion order.

Per flow, `PathSelector` does at every reading:

    best      = Dijkstra(costs)                       # always computed: Dijkstra decides
    current   = cost of the flow's current path, re-evaluated with the new link costs
    if no current path:                switch to best (initial)
    elif current has a down link:      switch to best at once (failover)
    elif in cooldown:                  hold
    elif best is cheaper than current by >= margin:
         count += 1; if count >= confirmations: switch   else: pending
    else: count = 0; hold

Defaults: margin 20 %, confirmations 3, cooldown 0. Hysteresis exists because utilization
feeds back on itself: moving a flow to a path raises that path's cost. State is kept per flow
so one flow's switch never delays another's.

## 4. Routers

`make_router(name, topology, ...)` returns an object with
`decide(flow_id, src, dst, snapshot) -> dict`.

| Name | Cost | Reacts to |
|---|---|---|
| `hopcount` | BFS, fewest hops | nothing (static; optional failure reaction) |
| `ospf_static` | 100 Mbit / capacity (OSPF default) | link failure only |
| `latency_only` | latency, same hysteresis | latency and failures |
| `adaptive` | composite cost v2, hysteresis | latency, loss, utilization, failures |

The decision dict carries the path, cost, `changed`, `initial`, `from_path`, the reason, the
best candidate, all link costs, and a list of events. `changed` is true on a flow's first
decision.

## 5. Scenario scripts

All faults hit `s4-s5` at t = 15 s and are cleared at 75 s of a 90 s run.

| Scenario | Command | Mechanism |
|---|---|---|
| Delay | `sudo bash topology/scenarios/delay.sh add 100ms` | netem delay |
| Loss | `sudo bash topology/scenarios/loss.sh add 5%` | netem loss |
| Bandwidth | `sudo bash topology/scenarios/bandwidth.sh add 2mbit` | htb rate |
| Link failure | `sudo bash topology/scenarios/link_fail.sh down` / `up` | `ip link set` both ends |
| Multi-failure | `sudo bash topology/scenarios/multi_fail.sh down` / `up` | s4-s5 and s5-s7 down |
| Reset | `sudo bash topology/scenarios/clear_all.sh` | restores every link to the JSON values |

Interface names, base delay and base rate are looked up from the topology JSON
(`topology/scenarios/topo_info.py`), so nothing is hard-coded. `NR_LINK` selects another link,
`NR_TOPOLOGY` another topology, `NETRESCUE_LINKS` the multi-failure set. Every call prints an
`EVENT <epoch> <name> <link> <detail>` line with the exact time of the change.

## 6. Limitations

* The sensitivity sweep uses a synthetic trace model, not Mininet measurements.
* Utilization is measured against nominal capacity; when `bandwidth.sh` lowers the rate, a
  throttled but idle link can look healthy, which causes herd effects (04, section 3).
* Link costs depend on probe quality (monitoring layer); noisy probes act like noise in the sweep.
* Hysteresis trades reaction time for stability: with 3 confirmations at 1.5 s a soft fault is
  acted on after about 3 s, hard failures immediately.
* Timings in 04 were measured in a sandbox and must be re-run on the project VM.
