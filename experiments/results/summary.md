### recovery_time_s

| scenario | router | n | mean | sd | 95%% CI | p vs ospf_static (Holm) | p vs hopcount (Holm) |
|---|---|---|---|---|---|---|---|
| delay | hopcount | 5 | 49.92 | 22.47 | [22.03, 77.81] (4 censored) | 1.000 | - |
| delay | ospf_static | 5 | 51.74 | 18.38 | [28.92, 74.56] (4 censored) | - | 1.000 |
| delay | latency_only | 5 | 58.94 | 1.42 | [57.18, 60.70] (3 censored) | 1.000 | 1.000 |
| delay | adaptive | 5 | 59.96 | 0.01 | [59.95, 59.97] (5 censored) | 1.000 | 1.000 |
| loss | hopcount | 5 | 59.96 | 0.01 | [59.94, 59.98] (5 censored) | 1.000 | - |
| loss | ospf_static | 5 | 59.96 | 0.02 | [59.94, 59.98] (5 censored) | - | 1.000 |
| loss | latency_only | 5 | 59.97 | 0.01 | [59.96, 59.98] (5 censored) | 1.000 | 1.000 |
| loss | adaptive | 5 | 59.96 | 0.01 | [59.95, 59.97] (5 censored) | 1.000 | 1.000 |
| bandwidth | hopcount | 5 | 59.97 | 0.01 | [59.96, 59.99] (5 censored) | 1.000 | - |
| bandwidth | ospf_static | 5 | 59.97 | 0.01 | [59.96, 59.99] (5 censored) | - | 1.000 |
| bandwidth | latency_only | 5 | 59.98 | 0.00 | [59.98, 59.98] (5 censored) | 1.000 | 1.000 |
| bandwidth | adaptive | 5 | 59.97 | 0.03 | [59.94, 60.00] (5 censored) | 1.000 | 1.000 |
| link_fail | hopcount | 5 | 59.97 | 0.01 | [59.96, 59.98] (5 censored) | 1.000 | - |
| link_fail | ospf_static | 5 | 49.81 | 22.75 | [21.57, 78.05] (4 censored) | - | 1.000 |
| link_fail | latency_only | 5 | 59.98 | 0.02 | [59.96, 59.99] (5 censored) | 1.000 | 1.000 |
| link_fail | adaptive | 5 | 52.26 | 17.28 | [30.80, 73.71] (4 censored) | 1.000 | 1.000 |
| multi_fail | hopcount | 5 | 59.89 | 0.02 | [59.87, 59.91] (5 censored) | 1.000 | - |
| multi_fail | ospf_static | 5 | 54.38 | 12.31 | [39.10, 69.67] (4 censored) | - | 1.000 |
| multi_fail | latency_only | 5 | 59.89 | 0.01 | [59.87, 59.91] (5 censored) | 1.000 | 1.000 |
| multi_fail | adaptive | 5 | 50.97 | 18.61 | [27.86, 74.07] (3 censored) | 1.000 | 1.000 |

### packets_lost

| scenario | router | n | mean | sd | 95%% CI | p vs ospf_static (Holm) | p vs hopcount (Holm) |
|---|---|---|---|---|---|---|---|
| delay | hopcount | 5 | 5.00 | 1.22 | [3.48, 6.52] | 1.000 | - |
| delay | ospf_static | 5 | 5.40 | 2.88 | [1.82, 8.98] | - | 1.000 |
| delay | latency_only | 5 | 4.60 | 2.41 | [1.61, 7.59] | 1.000 | 1.000 |
| delay | adaptive | 5 | 5.40 | 2.07 | [2.83, 7.97] | 1.000 | 1.000 |
| loss | hopcount | 5 | 32.40 | 3.91 | [27.54, 37.26] | 1.000 | - |
| loss | ospf_static | 5 | 34.80 | 5.07 | [28.51, 41.09] | - | 1.000 |
| loss | latency_only | 5 | 38.00 | 5.39 | [31.31, 44.69] | 1.000 | 0.802 |
| loss | adaptive | 5 | 27.00 | 6.32 | [19.15, 34.85] | 0.848 | 1.000 |
| bandwidth | hopcount | 5 | 19.80 | 3.96 | [14.88, 24.72] | 0.869 | - |
| bandwidth | ospf_static | 5 | 15.40 | 2.30 | [12.54, 18.26] | - | 0.652 |
| bandwidth | latency_only | 5 | 14.80 | 5.76 | [7.65, 21.95] | 1.000 | 1.000 |
| bandwidth | adaptive | 5 | 20.20 | 4.60 | [14.48, 25.92] | 0.914 | 1.000 |
| link_fail | hopcount | 5 | 588.80 | 1.10 | [587.44, 590.16] | <0.001 | - |
| link_fail | ospf_static | 5 | 19.00 | 10.93 | [5.43, 32.57] | - | <0.001 |
| link_fail | latency_only | 5 | 16.80 | 4.82 | [10.82, 22.78] | 1.000 | <0.001 |
| link_fail | adaptive | 5 | 10.80 | 5.12 | [4.45, 17.15] | 1.000 | <0.001 |
| multi_fail | hopcount | 5 | 589.00 | 1.00 | [587.76, 590.24] | <0.001 | - |
| multi_fail | ospf_static | 5 | 19.80 | 14.67 | [1.59, 38.01] | - | <0.001 |
| multi_fail | latency_only | 5 | 17.00 | 6.28 | [9.20, 24.80] | 1.000 | <0.001 |
| multi_fail | adaptive | 5 | 17.00 | 13.06 | [0.79, 33.21] | 1.000 | <0.001 |

### avg_latency_ms

| scenario | router | n | mean | sd | 95%% CI | p vs ospf_static (Holm) | p vs hopcount (Holm) |
|---|---|---|---|---|---|---|---|
| delay | hopcount | 5 | 138.26 | 1.84 | [135.98, 140.55] | 1.000 | - |
| delay | ospf_static | 5 | 138.50 | 1.66 | [136.44, 140.56] | - | 1.000 |
| delay | latency_only | 5 | 140.19 | 1.07 | [138.87, 141.52] | 0.580 | 0.257 |
| delay | adaptive | 5 | 142.36 | 2.42 | [139.36, 145.37] | 0.191 | 0.090 |
| loss | hopcount | 5 | 72.52 | 3.13 | [68.64, 76.40] | 1.000 | - |
| loss | ospf_static | 5 | 72.82 | 1.38 | [71.11, 74.53] | - | 1.000 |
| loss | latency_only | 5 | 57.50 | 0.63 | [56.71, 58.28] | <0.001 | 0.002 |
| loss | adaptive | 5 | 84.45 | 6.35 | [76.56, 92.33] | 0.135 | 0.059 |
| bandwidth | hopcount | 5 | 325.45 | 7.84 | [315.72, 335.18] | 0.349 | - |
| bandwidth | ospf_static | 5 | 335.57 | 5.60 | [328.62, 342.52] | - | 0.200 |
| bandwidth | latency_only | 5 | 237.60 | 9.75 | [225.49, 249.70] | <0.001 | <0.001 |
| bandwidth | adaptive | 5 | 248.04 | 3.50 | [243.70, 252.38] | <0.001 | <0.001 |
| link_fail | hopcount | 5 | 111.67 | 5.28 | [105.12, 118.22] | <0.001 | - |
| link_fail | ospf_static | 5 | 145.80 | 1.74 | [143.63, 147.96] | - | <0.001 |
| link_fail | latency_only | 5 | 143.15 | 1.02 | [141.89, 144.42] | 0.193 | 0.001 |
| link_fail | adaptive | 5 | 144.89 | 2.63 | [141.63, 148.16] | 1.000 | <0.001 |
| multi_fail | hopcount | 5 | 116.05 | 5.31 | [109.46, 122.64] | <0.001 | - |
| multi_fail | ospf_static | 5 | 143.40 | 2.81 | [139.91, 146.89] | - | <0.001 |
| multi_fail | latency_only | 5 | 145.35 | 1.89 | [143.00, 147.70] | 1.000 | <0.001 |
| multi_fail | adaptive | 5 | 146.67 | 4.44 | [141.17, 152.18] | 1.000 | <0.001 |

### p95_latency_ms

| scenario | router | n | mean | sd | 95%% CI | p vs ospf_static (Holm) | p vs hopcount (Holm) |
|---|---|---|---|---|---|---|---|
| delay | hopcount | 5 | 156.80 | 0.45 | [156.24, 157.36] | 1.000 | - |
| delay | ospf_static | 5 | 156.89 | 0.25 | [156.58, 157.20] | - | 1.000 |
| delay | latency_only | 5 | 157.00 | 0.00 | [157.00, 157.00] | 1.000 | 1.000 |
| delay | adaptive | 5 | 168.93 | 3.04 | [165.15, 172.71] | 0.009 | 0.005 |
| loss | hopcount | 5 | 137.07 | 8.85 | [126.08, 148.06] | 1.000 | - |
| loss | ospf_static | 5 | 140.40 | 4.39 | [134.95, 145.85] | - | 1.000 |
| loss | latency_only | 5 | 104.81 | 9.46 | [93.06, 116.55] | 0.004 | 0.004 |
| loss | adaptive | 5 | 153.05 | 1.94 | [150.64, 155.46] | 0.012 | 0.071 |
| bandwidth | hopcount | 5 | 531.66 | 3.85 | [526.88, 536.44] | 1.000 | - |
| bandwidth | ospf_static | 5 | 528.40 | 2.79 | [524.93, 531.87] | - | 0.670 |
| bandwidth | latency_only | 5 | 505.53 | 7.22 | [496.57, 514.49] | 0.009 | 0.003 |
| bandwidth | adaptive | 5 | 499.39 | 8.45 | [488.90, 509.88] | 0.009 | 0.003 |
| link_fail | hopcount | 5 | 149.70 | 2.90 | [146.10, 153.30] | <0.001 | - |
| link_fail | ospf_static | 5 | 186.40 | 0.89 | [185.29, 187.51] | - | <0.001 |
| link_fail | latency_only | 5 | 176.80 | 0.45 | [176.24, 177.36] | <0.001 | <0.001 |
| link_fail | adaptive | 5 | 180.40 | 4.83 | [174.41, 186.39] | 0.341 | <0.001 |
| multi_fail | hopcount | 5 | 151.32 | 1.42 | [149.56, 153.08] | <0.001 | - |
| multi_fail | ospf_static | 5 | 177.70 | 2.11 | [175.08, 180.32] | - | <0.001 |
| multi_fail | latency_only | 5 | 178.00 | 1.22 | [176.48, 179.52] | 1.000 | <0.001 |
| multi_fail | adaptive | 5 | 182.80 | 6.87 | [174.27, 191.33] | 1.000 | 0.003 |

### throughput_mbps

| scenario | router | n | mean | sd | 95%% CI | p vs ospf_static (Holm) | p vs hopcount (Holm) |
|---|---|---|---|---|---|---|---|
| delay | hopcount | 5 | 16.91 | 0.12 | [16.76, 17.07] | 0.788 | - |
| delay | ospf_static | 5 | 17.12 | 0.19 | [16.88, 17.36] | - | 0.879 |
| delay | latency_only | 5 | 16.79 | 0.19 | [16.55, 17.03] | 0.279 | 1.000 |
| delay | adaptive | 5 | 11.54 | 1.78 | [9.33, 13.75] | 0.023 | 0.027 |
| loss | hopcount | 5 | 12.16 | 0.13 | [12.00, 12.32] | 1.000 | - |
| loss | ospf_static | 5 | 12.15 | 0.09 | [12.03, 12.26] | - | 1.000 |
| loss | latency_only | 5 | 8.16 | 0.17 | [7.94, 8.38] | <0.001 | <0.001 |
| loss | adaptive | 5 | 8.78 | 0.63 | [7.99, 9.56] | 0.003 | 0.002 |
| bandwidth | hopcount | 5 | 11.59 | 0.13 | [11.44, 11.75] | 1.000 | - |
| bandwidth | ospf_static | 5 | 11.60 | 0.06 | [11.53, 11.68] | - | 1.000 |
| bandwidth | latency_only | 5 | 8.09 | 0.85 | [7.04, 9.15] | 0.009 | 0.008 |
| bandwidth | adaptive | 5 | 6.96 | 0.56 | [6.27, 7.65] | <0.001 | <0.001 |
| link_fail | hopcount | 5 | 9.56 | 0.03 | [9.52, 9.60] | 1.000 | - |
| link_fail | ospf_static | 5 | 9.60 | 0.05 | [9.53, 9.66] | - | 1.000 |
| link_fail | latency_only | 5 | 9.56 | 0.07 | [9.47, 9.65] | 1.000 | 1.000 |
| link_fail | adaptive | 5 | 9.55 | 0.05 | [9.48, 9.61] | 1.000 | 1.000 |
| multi_fail | hopcount | 5 | 9.56 | 0.03 | [9.52, 9.59] | 1.000 | - |
| multi_fail | ospf_static | 5 | 9.53 | 0.04 | [9.49, 9.58] | - | 1.000 |
| multi_fail | latency_only | 5 | 9.58 | 0.04 | [9.53, 9.64] | 0.788 | 1.000 |
| multi_fail | adaptive | 5 | 9.55 | 0.03 | [9.51, 9.59] | 1.000 | 1.000 |

### fairness_jain

| scenario | router | n | mean | sd | 95%% CI | p vs ospf_static (Holm) | p vs hopcount (Holm) |
|---|---|---|---|---|---|---|---|
| delay | hopcount | 5 | 0.80 | 0.00 | [0.80, 0.81] | 0.559 | - |
| delay | ospf_static | 5 | 0.81 | 0.01 | [0.80, 0.82] | - | 0.335 |
| delay | latency_only | 5 | 0.91 | 0.10 | [0.79, 1.03] | 0.532 | 0.300 |
| delay | adaptive | 5 | 0.93 | 0.03 | [0.89, 0.97] | 0.009 | 0.005 |
| loss | hopcount | 5 | 0.52 | 0.01 | [0.51, 0.53] | 1.000 | - |
| loss | ospf_static | 5 | 0.52 | 0.01 | [0.51, 0.53] | - | 1.000 |
| loss | latency_only | 5 | 0.65 | 0.01 | [0.64, 0.67] | <0.001 | <0.001 |
| loss | adaptive | 5 | 0.82 | 0.06 | [0.75, 0.89] | 0.002 | 0.001 |
| bandwidth | hopcount | 5 | 0.48 | 0.01 | [0.47, 0.49] | 1.000 | - |
| bandwidth | ospf_static | 5 | 0.48 | 0.01 | [0.47, 0.49] | - | 1.000 |
| bandwidth | latency_only | 5 | 0.84 | 0.09 | [0.73, 0.96] | 0.009 | 0.005 |
| bandwidth | adaptive | 5 | 0.91 | 0.07 | [0.83, 0.99] | 0.001 | <0.001 |
| link_fail | hopcount | 5 | 0.33 | 0.00 | [0.33, 0.33] | <0.001 | - |
| link_fail | ospf_static | 5 | 0.98 | 0.02 | [0.96, 1.00] | - | <0.001 |
| link_fail | latency_only | 5 | 0.95 | 0.02 | [0.93, 0.96] | 0.076 | <0.001 |
| link_fail | adaptive | 5 | 0.96 | 0.03 | [0.92, 1.01] | 1.000 | <0.001 |
| multi_fail | hopcount | 5 | 0.33 | 0.00 | [0.33, 0.33] | <0.001 | - |
| multi_fail | ospf_static | 5 | 0.96 | 0.02 | [0.94, 0.98] | - | <0.001 |
| multi_fail | latency_only | 5 | 0.98 | 0.01 | [0.96, 1.00] | 0.531 | <0.001 |
| multi_fail | adaptive | 5 | 0.97 | 0.03 | [0.94, 1.01] | 1.000 | <0.001 |

### route_changes

| scenario | router | n | mean | sd | 95%% CI | p vs ospf_static (Holm) | p vs hopcount (Holm) |
|---|---|---|---|---|---|---|---|
| delay | hopcount | 5 | 0.00 | 0.00 | [0.00, 0.00] | - | - |
| delay | ospf_static | 5 | 0.00 | 0.00 | [0.00, 0.00] | - | - |
| delay | latency_only | 5 | 4.40 | 1.67 | [2.32, 6.48] | 0.010 | 0.004 |
| delay | adaptive | 5 | 28.20 | 8.73 | [17.36, 39.04] | 0.008 | 0.004 |
| loss | hopcount | 5 | 0.00 | 0.00 | [0.00, 0.00] | - | - |
| loss | ospf_static | 5 | 0.00 | 0.00 | [0.00, 0.00] | - | - |
| loss | latency_only | 5 | 8.40 | 1.67 | [6.32, 10.48] | 0.002 | 0.002 |
| loss | adaptive | 5 | 26.80 | 6.38 | [18.88, 34.72] | 0.004 | 0.003 |
| bandwidth | hopcount | 5 | 0.00 | 0.00 | [0.00, 0.00] | - | - |
| bandwidth | ospf_static | 5 | 0.00 | 0.00 | [0.00, 0.00] | - | - |
| bandwidth | latency_only | 5 | 26.40 | 3.36 | [22.23, 30.57] | <0.001 | <0.001 |
| bandwidth | adaptive | 5 | 34.60 | 0.89 | [33.49, 35.71] | <0.001 | <0.001 |
| link_fail | hopcount | 5 | 0.00 | 0.00 | [0.00, 0.00] | - | - |
| link_fail | ospf_static | 5 | 4.00 | 0.00 | [4.00, 4.00] | - | - |
| link_fail | latency_only | 5 | 8.00 | 1.41 | [6.24, 9.76] | 0.010 | 0.001 |
| link_fail | adaptive | 5 | 10.20 | 1.10 | [8.84, 11.56] | 0.002 | <0.001 |
| multi_fail | hopcount | 5 | 0.00 | 0.00 | [0.00, 0.00] | - | - |
| multi_fail | ospf_static | 5 | 4.00 | 0.00 | [4.00, 4.00] | - | - |
| multi_fail | latency_only | 5 | 7.80 | 0.45 | [7.24, 8.36] | <0.001 | <0.001 |
| multi_fail | adaptive | 5 | 11.00 | 3.00 | [7.28, 14.72] | 0.010 | 0.004 |

### ping_recovery_s

| scenario | router | n | mean | sd | 95%% CI | p vs ospf_static (Holm) | p vs hopcount (Holm) |
|---|---|---|---|---|---|---|---|
| delay | hopcount | 5 | 8.24 | 17.06 | [-12.94, 29.41] | 1.000 | - |
| delay | ospf_static | 5 | 8.43 | 18.13 | [-14.08, 30.94] | - | 1.000 |
| delay | latency_only | 5 | 4.04 | 7.67 | [-5.49, 13.56] | 1.000 | 1.000 |
| delay | adaptive | 5 | 4.96 | 10.68 | [-8.30, 18.22] | 1.000 | 1.000 |
| loss | hopcount | 5 | 2.63 | 2.65 | [-0.65, 5.92] | 1.000 | - |
| loss | ospf_static | 5 | 4.55 | 3.14 | [0.65, 8.45] | - | 1.000 |
| loss | latency_only | 5 | 4.16 | 2.41 | [1.17, 7.16] | 1.000 | 1.000 |
| loss | adaptive | 5 | 5.32 | 5.88 | [-1.98, 12.62] | 1.000 | 1.000 |
| bandwidth | hopcount | 5 | 7.93 | 5.63 | [0.94, 14.92] | 0.719 | - |
| bandwidth | ospf_static | 5 | 1.21 | 0.60 | [0.46, 1.95] | - | 0.498 |
| bandwidth | latency_only | 5 | 14.77 | 17.86 | [-7.40, 36.94] | 1.000 | 1.000 |
| bandwidth | adaptive | 5 | 3.33 | 4.91 | [-2.76, 9.43] | 1.000 | 1.000 |
| link_fail | hopcount | 5 | 59.97 | 0.01 | [59.96, 59.98] | <0.001 | - |
| link_fail | ospf_static | 5 | 2.01 | 1.11 | [0.64, 3.39] | - | <0.001 |
| link_fail | latency_only | 5 | 1.89 | 0.54 | [1.23, 2.56] | 1.000 | <0.001 |
| link_fail | adaptive | 5 | 0.76 | 0.45 | [0.20, 1.33] | 0.771 | <0.001 |
| multi_fail | hopcount | 5 | 59.89 | 0.02 | [59.87, 59.91] | <0.001 | - |
| multi_fail | ospf_static | 5 | 1.56 | 1.27 | [-0.02, 3.14] | - | <0.001 |
| multi_fail | latency_only | 5 | 2.56 | 1.56 | [0.62, 4.50] | 1.000 | <0.001 |
| multi_fail | adaptive | 5 | 8.18 | 14.03 | [-9.23, 25.59] | 1.000 | 0.012 |
