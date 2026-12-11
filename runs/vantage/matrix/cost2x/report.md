# The Matrix setups (Purge & Revert, Sweep Reversal) on the Vantage indices

1m bars 2026-08-31 to 2026-12-08 (UTC); locked holdout from 2026-11-11. Costs: {'NAS100ft': 3.4, 'SP500ft': 0.9, 'DJ30ft': 6.0}. 72 candidates (36 setup variants x the indicator's T1 / T2 plan or 2R), pooled over the three indices.

## The honest numbers (pooled)

- Walk-forward out of sample: 85 trades, win 25%, avg -0.391 R, total -33.2 R, p 0.992
- Random-direction baseline (final pick, same distances): 103 trades, win 25%, avg -0.102 R, total -10.5 R, p 0.681
- Final pick: `sweep smt:any A/M flow -> plan`; locked holdout: 74 trades, win 26%, avg -0.165 R, total -12.2 R, p 0.731

## Each setup type's own pick (exploratory: one holdout look each)

| setup | pick | walk-forward OOS | baseline | holdout |
|---|---|---|---|---|
| purge | `purge smt:none mss A/M flow -> plan` | 67 trades, win 45%, avg -0.075 R, total -5.0 R, p 0.698 | 90 trades, win 47%, avg -0.198 R, total -17.9 R, p 0.964 | 35 trades, win 40%, avg -0.375 R, total -13.1 R, p 0.963 |
| sweep | `sweep smt:any A/M flow -> plan` | 130 trades, win 25%, avg -0.220 R, total -28.6 R, p 0.900 | 103 trades, win 25%, avg -0.102 R, total -10.5 R, p 0.681 | 74 trades, win 26%, avg -0.165 R, total -12.2 R, p 0.731 |

## Candidates on the training span (top 25 by avg R)

| candidate | n | win | avg R | total R | p | Holm | BH | NAS100ft | SP500ft | DJ30ft |
|---|---|---|---|---|---|---|---|---|---|---|
| `sweep smt:any A/M flow -> plan` | 103 | 35% | +0.317 | +32.7 | 0.100 | 1.00 | 1.00 | -0.00 | +0.91 | +0.36 |
| `sweep smt:none A/M flow -> plan` | 108 | 33% | +0.249 | +26.9 | 0.147 | 1.00 | 1.00 | -0.05 | +0.84 | +0.26 |
| `purge smt:none mss A/M flow -> plan` | 81 | 58% | +0.195 | +15.8 | 0.144 | 1.00 | 1.00 | +0.35 | +0.40 | -0.16 |
| `sweep smt:any flow -> plan` | 143 | 31% | +0.191 | +27.3 | 0.178 | 1.00 | 1.00 | -0.22 | +0.55 | +0.56 |
| `sweep smt:any A/M flow -> 2R` | 110 | 45% | +0.176 | +19.3 | 0.107 | 1.00 | 1.00 | +0.09 | +0.32 | +0.21 |
| `sweep smt:none flow -> plan` | 148 | 30% | +0.145 | +21.5 | 0.234 | 1.00 | 1.00 | -0.25 | +0.51 | +0.48 |
| `sweep smt:none A/M flow -> 2R` | 115 | 43% | +0.118 | +13.6 | 0.195 | 1.00 | 1.00 | +0.04 | +0.26 | +0.13 |
| `purge smt:none mss flow -> plan` | 102 | 56% | +0.115 | +11.7 | 0.223 | 1.00 | 1.00 | +0.32 | +0.19 | -0.17 |
| `purge smt:30m+ mss flow -> 2R` | 75 | 45% | +0.101 | +7.6 | 0.238 | 1.00 | 1.00 | +0.00 | +0.14 | +0.17 |
| `sweep smt:any flow -> 2R` | 153 | 42% | +0.090 | +13.8 | 0.224 | 1.00 | 1.00 | -0.01 | +0.19 | +0.17 |
| `purge smt:any mss A/M flow -> plan` | 80 | 57% | +0.088 | +7.0 | 0.279 | 1.00 | 1.00 | +0.35 | +0.05 | -0.16 |
| `purge smt:30m+ mss A/M flow -> 2R` | 62 | 45% | +0.063 | +3.9 | 0.341 | 1.00 | 1.00 | -0.02 | +0.06 | +0.16 |
| `sweep smt:none flow -> 2R` | 158 | 41% | +0.051 | +8.0 | 0.331 | 1.00 | 1.00 | -0.04 | +0.15 | +0.11 |
| `purge smt:30m+ mss A/M -> 2R` | 177 | 41% | +0.038 | +6.8 | 0.348 | 1.00 | 1.00 | -0.16 | +0.36 | -0.03 |
| `purge smt:none mss flow -> 2R` | 101 | 44% | +0.038 | +3.8 | 0.380 | 1.00 | 1.00 | +0.07 | +0.10 | -0.05 |
| `purge smt:any mss flow -> plan` | 101 | 55% | +0.029 | +2.9 | 0.408 | 1.00 | 1.00 | +0.32 | -0.07 | -0.17 |
| `purge smt:none mss A/M flow -> 2R` | 86 | 44% | +0.026 | +2.3 | 0.422 | 1.00 | 1.00 | +0.06 | +0.08 | -0.06 |
| `purge smt:any mss flow -> 2R` | 100 | 43% | +0.020 | +2.0 | 0.437 | 1.00 | 1.00 | +0.07 | +0.05 | -0.05 |
| `purge smt:30m+ mss A/M flow -> plan` | 56 | 61% | +0.014 | +0.8 | 0.460 | 1.00 | 1.00 | +0.10 | -0.02 | -0.04 |
| `purge smt:30m+ mss -> 2R` | 243 | 40% | +0.011 | +2.6 | 0.448 | 1.00 | 1.00 | -0.18 | +0.36 | -0.09 |
| `purge smt:any mss A/M flow -> 2R` | 85 | 44% | +0.005 | +0.4 | 0.485 | 1.00 | 1.00 | +0.06 | +0.01 | -0.06 |
| `purge smt:none mss A/M -> plan` | 245 | 52% | -0.011 | -2.7 | 0.550 | 1.00 | 1.00 | +0.04 | +0.20 | -0.25 |
| `purge smt:30m+ mss flow -> plan` | 75 | 59% | -0.017 | -1.2 | 0.560 | 1.00 | 1.00 | +0.11 | -0.11 | -0.05 |
| `sweep smt:any A/M -> plan` | 309 | 25% | -0.022 | -6.9 | 0.565 | 1.00 | 1.00 | -0.01 | +0.19 | -0.21 |
| `purge smt:none mss -> 2R` | 303 | 39% | -0.024 | -7.3 | 0.626 | 1.00 | 1.00 | -0.16 | +0.30 | -0.16 |

## The final pick on the training span, by tag

**label**

| label | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| AM A | 22 | 0.318 | 0.459 | 10.108 |
| AM M | 54 | 0.352 | 0.155 | 8.375 |
| LO A | 5 | 0.200 | -0.375 | -1.875 |
| LO M | 22 | 0.409 | 0.729 | 16.047 |

**phase**

| phase | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| A | 27 | 0.296 | 0.305 | 8.233 |
| M | 76 | 0.368 | 0.321 | 24.421 |

**macro**

| macro | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| False | 63 | 0.365 | 0.176 | 11.113 |
| True | 40 | 0.325 | 0.539 | 21.542 |

**smt**

| smt | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| any | 103 | 0.350 | 0.317 | 32.654 |

**side**

| side | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| long | 45 | 0.289 | -0.102 | -4.608 |
| short | 58 | 0.397 | 0.642 | 37.262 |

**symbol**

| symbol | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| DJ30ft | 30 | 0.433 | 0.359 | 10.774 |
| NAS100ft | 49 | 0.224 | -0.001 | -0.054 |
| SP500ft | 24 | 0.500 | 0.914 | 21.935 |

