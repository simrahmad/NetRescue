| Method | Checked | Mismatches |
|---|---|---|
| Reference: NetworkX dijkstra_path_length, random graphs of 4-40 nodes, 8 % failed links | 2000 graphs | 0 |
| Reference: NetworkX single-source distances, every source and target | 106214 pairs | 0 |
| Exhaustive: every simple path enumerated, graphs of 2-8 nodes | 1500 pairs | 0 |
| Second algorithm: Bellman-Ford (NetworkX), graphs of 4-40 nodes | 1000 graphs | 0 |
| Property: valid path | 400 graphs | 0 |
| Property: triangle inequality | 400 graphs | 0 |
| Property: symmetry | 400 graphs | 0 |
| Property: optimal substructure | 400 graphs | 0 |
| Property: deterministic under reordering | 400 graphs | 0 |
| Property: off path increase keeps path | 400 graphs | 0 |
| Edge cases (empty, disconnected, zero-cost, negative, NaN, ties, directed ...) | 16 cases | 0 |
