Benchmark machine: Intel(R) Xeon(R) Processor @ 2.10GHz, Python 3.13.18, Linux

### shortest_path runtime (random connected graphs, average degree 6)

| Nodes V | Edges E | Median time (us) | Min time (us) |
|---|---|---|---|
| 10 | 30 | 26.7 | 25.1 |
| 15 | 45 | 41.4 | 37.7 |
| 22 | 66 | 37.8 | 34.5 |
| 32 | 96 | 52.5 | 48.4 |
| 46 | 138 | 131.4 | 86.0 |
| 68 | 204 | 116.6 | 114.0 |
| 100 | 300 | 182.2 | 174.4 |
| 147 | 441 | 331.6 | 276.9 |
| 215 | 645 | 529.9 | 385.0 |
| 316 | 948 | 859.3 | 619.4 |
| 464 | 1392 | 1176.3 | 937.5 |
| 681 | 2043 | 2232.1 | 1701.2 |
| 1000 | 3000 | 2922.2 | 2187.4 |

Log-log fit over V = 10..1000: **slope 1.06** (R^2 = 0.9820). Fit of time = c * E * log2(V): c = 0.103 us (R^2 = 0.9900).

### decide() on isp11, three flows per round

| Router | One round, 3 flows (ms, median) | Per flow (ms) |
|---|---|---|
| hopcount | 0.232 | 0.077 |
| ospf_static | 0.351 | 0.117 |
| latency_only | 0.503 | 0.168 |
| adaptive | 0.385 | 0.128 |
