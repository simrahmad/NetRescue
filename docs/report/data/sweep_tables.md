Synthetic trace model, 10 seeds per cell, 1.5 s per reading, flow rate 3 Mbit/s each.

**False route changes in a 90 s run with no fault (3 flows)**

| margin \ confirmations | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| 0% | 61.8 | 4.4 | 0.1 | 0.1 | 0.1 |
| 5% | 0.7 | 0.1 | 0.1 | 0.1 | 0.1 |
| 10% | 0.1 | 0.1 | 0.1 | 0.1 | 0.1 |
| 20% | 0.1 | 0.1 | 0.1 | 0.1 | 0.1 |
| 30% | 0.1 | 0.1 | 0.1 | 0.1 | 0.1 |
| 40% | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |

**Route changes during the delay, loss and bandwidth scenarios (ideal 4)**

| margin \ confirmations | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| 0% | 142.5 | 67.7 | 46.5 | 33.2 | 27.2 |
| 5% | 134.3 | 64.7 | 46.1 | 32.7 | 26.4 |
| 10% | 126.8 | 60.2 | 38.6 | 26.5 | 18.8 |
| 20% | 63.8 | 30.9 | 21.5 | 18.4 | 12.2 |
| 30% | 44.8 | 24.1 | 18.2 | 14.4 | 11.9 |
| 40% | 42.9 | 22.6 | 15.7 | 11.7 | 9.6 |

**Seconds to reroute, mean of delay, loss, bandwidth (never = 60 s)**

| margin \ confirmations | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| 0% | 0.0 | 1.5 | 3.0 | 4.5 | 6.0 |
| 5% | 0.0 | 1.5 | 3.0 | 4.5 | 6.0 |
| 10% | 0.0 | 1.5 | 3.0 | 4.5 | 6.0 |
| 20% | 0.0 | 1.5 | 3.0 | 4.5 | 6.0 |
| 30% | 0.0 | 1.5 | 3.0 | 4.5 | 6.0 |
| 40% | 6.0 | 10.3 | 17.2 | 19.3 | 20.4 |

**Weights (margin 20%, 3 confirmations)**

| Setting | Route changes (none) | Changes (delay / loss / bandwidth) | Seconds to reroute (delay / loss / bandwidth) | Rerouted (delay / loss / bandwidth) |
|---|---|---|---|---|
| default 0.4/0.4/0.2 | 0.1 | 10.4 / 12.0 / 42.1 | 3.0 / 3.0 / 3.0 | 100% / 100% / 100% |
| latency-heavy 0.7/0.2/0.1 | 0.0 | 6.0 / 0.0 / 42.0 | 3.0 / 60.0 / 3.0 | 100% / 0% / 100% |
| loss-heavy 0.2/0.7/0.1 | 0.7 | 16.1 / 15.8 / 42.5 | 3.2 / 3.0 / 3.0 | 100% / 100% / 100% |
| util-heavy 0.2/0.2/0.6 | 5.6 | 47.9 / 47.9 / 47.9 | 3.0 / 3.0 / 3.0 | 100% / 100% / 100% |
| equal 1/3 each | 0.1 | 23.4 / 18.7 / 47.1 | 3.0 / 3.0 / 3.0 | 100% / 100% / 100% |
| latency only 1/0/0 | 0.0 | 4.0 / 0.0 / 7.4 | 3.0 / 60.0 / 17.0 | 100% / 0% / 80% |

**Cost-model reference constants (default weights)**

| Setting | Route changes (none) | Changes (delay / loss / bandwidth) | Seconds to reroute (delay / loss / bandwidth) | Rerouted (delay / loss / bandwidth) |
|---|---|---|---|---|
| P_ref 2.5% | 0.4 | 15.5 / 21.0 / 42.6 | 3.0 / 3.0 / 3.0 | 100% / 100% / 100% |
| P_ref 5% | 0.1 | 10.4 / 12.0 / 42.1 | 3.0 / 3.0 / 3.0 | 100% / 100% / 100% |
| P_ref 10% | 0.0 | 9.4 / 2.0 / 42.0 | 3.0 / 31.5 / 3.0 | 100% / 50% / 100% |
| P_ref 20% | 0.0 | 9.8 / 0.0 / 42.0 | 3.0 / 60.0 / 3.0 | 100% / 0% / 100% |
| L_ref 50 ms | 0.0 | 6.0 / 2.0 / 42.0 | 3.0 / 31.5 / 3.0 | 100% / 50% / 100% |
| L_ref 100 ms | 0.1 | 10.4 / 12.0 / 42.1 | 3.0 / 3.0 / 3.0 | 100% / 100% / 100% |
| L_ref 200 ms | 1.4 | 31.4 / 30.3 / 47.4 | 3.0 / 3.0 / 3.0 | 100% / 100% / 100% |
| util square | 0.1 | 10.4 / 12.0 / 42.1 | 3.0 / 3.0 / 3.0 | 100% / 100% / 100% |
| util M/M/1 | 0.0 | 47.0 / 47.0 / 47.0 | 3.0 / 3.0 / 3.0 | 100% / 100% / 100% |

**Cooldown**

| Setting | Route changes (none) | Changes (delay / loss / bandwidth) | Seconds to reroute (delay / loss / bandwidth) | Rerouted (delay / loss / bandwidth) |
|---|---|---|---|---|
| cooldown 0 | 0.1 | 10.4 / 12.0 / 42.1 | 3.0 / 3.0 / 3.0 | 100% / 100% / 100% |
| cooldown 3 | 0.1 | 7.6 / 7.8 / 18.0 | 3.0 / 3.0 / 3.0 | 100% / 100% / 100% |
| cooldown 6 | 0.1 | 6.3 / 6.1 / 12.2 | 3.0 / 3.0 / 3.0 | 100% / 100% / 100% |
| cooldown 10 | 0.1 | 6.2 / 6.5 / 10.8 | 3.3 / 3.3 / 3.3 | 100% / 100% / 100% |
| cooldown 20 | 0.1 | 4.3 / 4.3 / 6.2 | 4.0 / 4.0 / 4.0 | 100% / 100% / 100% |

Link failures at the default setting (independent of margin and confirmations): link_fail: 0.0 s to reroute, 100% of affected flows rerouted; multi_fail: 0.0 s to reroute, 100% of affected flows rerouted
