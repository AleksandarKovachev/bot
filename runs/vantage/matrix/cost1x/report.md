# The Matrix setups (Purge & Revert, Sweep Reversal) on the Vantage indices

1m bars 2026-08-31 to 2026-12-08 (UTC); locked holdout from 2026-11-11. Costs: {'NAS100ft': 1.7, 'SP500ft': 0.45, 'DJ30ft': 3.0}. 72 candidates (36 setup variants x the indicator's T1 / T2 plan or 2R), pooled over the three indices.

## The honest numbers (pooled)

- Walk-forward out of sample: 153 trades, win 20%, avg -0.227 R, total -34.7 R, p 0.867
- Random-direction baseline (final pick, same distances): 93 trades, win 47%, avg -0.188 R, total -17.5 R, p 0.960
- Final pick: `purge smt:none mss A/M flow -> plan`; locked holdout: 35 trades, win 40%, avg -0.329 R, total -11.5 R, p 0.943

## Each setup type's own pick (exploratory: one holdout look each)

| setup | pick | walk-forward OOS | baseline | holdout |
|---|---|---|---|---|
| purge | `purge smt:none mss A/M flow -> plan` | 69 trades, win 45%, avg +0.073 R, total +5.1 R, p 0.346 | 93 trades, win 47%, avg -0.188 R, total -17.5 R, p 0.960 | 35 trades, win 40%, avg -0.329 R, total -11.5 R, p 0.943 |
| sweep | `sweep smt:any A/M flow -> plan` | 356 trades, win 15%, avg -0.257 R, total -91.5 R, p 0.966 | 232 trades, win 17%, avg -0.111 R, total -25.8 R, p 0.717 | 130 trades, win 20%, avg +0.298 R, total +38.8 R, p 0.234 |

## Candidates on the training span (top 25 by avg R)

| candidate | n | win | avg R | total R | p | Holm | BH | NAS100ft | SP500ft | DJ30ft |
|---|---|---|---|---|---|---|---|---|---|---|
| `purge smt:none mss A/M flow -> plan` | 84 | 57% | +0.303 | +25.5 | 0.068 | 1.00 | 1.00 | +0.39 | +0.68 | -0.15 |
| `sweep smt:any A/M flow -> plan` | 232 | 23% | +0.259 | +60.0 | 0.119 | 1.00 | 1.00 | -0.42 | +0.62 | +0.81 |
| `sweep smt:none A/M flow -> plan` | 238 | 22% | +0.224 | +53.4 | 0.147 | 1.00 | 1.00 | -0.44 | +0.60 | +0.76 |
| `purge smt:none mss flow -> plan` | 105 | 56% | +0.210 | +22.1 | 0.104 | 1.00 | 1.00 | +0.35 | +0.43 | -0.15 |
| `purge smt:any mss A/M flow -> plan` | 83 | 57% | +0.200 | +16.6 | 0.129 | 1.00 | 1.00 | +0.39 | +0.37 | -0.15 |
| `purge smt:30m+ mss flow -> 2R` | 75 | 45% | +0.138 | +10.3 | 0.166 | 1.00 | 1.00 | +0.03 | +0.18 | +0.21 |
| `purge smt:any mss flow -> plan` | 104 | 56% | +0.127 | +13.2 | 0.192 | 1.00 | 1.00 | +0.35 | +0.19 | -0.15 |
| `sweep smt:any flow -> plan` | 330 | 22% | +0.114 | +37.7 | 0.250 | 1.00 | 1.00 | -0.45 | +0.34 | +0.67 |
| `purge smt:30m+ mss A/M flow -> 2R` | 62 | 45% | +0.101 | +6.3 | 0.255 | 1.00 | 1.00 | +0.01 | +0.11 | +0.20 |
| `purge smt:none mss flow -> 2R` | 104 | 44% | +0.101 | +10.5 | 0.207 | 1.00 | 1.00 | +0.10 | +0.16 | +0.04 |
| `purge smt:none mss A/M flow -> 2R` | 89 | 45% | +0.096 | +8.5 | 0.236 | 1.00 | 1.00 | +0.09 | +0.14 | +0.05 |
| `purge smt:none reclaim A/M flow -> plan` | 124 | 31% | +0.089 | +11.0 | 0.341 | 1.00 | 1.00 | -0.21 | +0.24 | +0.30 |
| `purge smt:any mss flow -> 2R` | 103 | 44% | +0.083 | +8.6 | 0.250 | 1.00 | 1.00 | +0.10 | +0.11 | +0.04 |
| `sweep smt:none flow -> plan` | 339 | 21% | +0.082 | +27.7 | 0.311 | 1.00 | 1.00 | -0.48 | +0.31 | +0.63 |
| `purge smt:any mss A/M flow -> 2R` | 88 | 44% | +0.075 | +6.6 | 0.287 | 1.00 | 1.00 | +0.09 | +0.08 | +0.05 |
| `purge smt:any reclaim A/M flow -> plan` | 121 | 31% | +0.072 | +8.7 | 0.371 | 1.00 | 1.00 | -0.19 | +0.16 | +0.30 |
| `purge smt:30m+ mss A/M -> 2R` | 181 | 41% | +0.067 | +12.1 | 0.246 | 1.00 | 1.00 | -0.14 | +0.38 | +0.01 |
| `sweep smt:30m+ A/M flow -> plan` | 156 | 15% | +0.054 | +8.5 | 0.421 | 1.00 | 1.00 | -0.62 | -0.19 | +1.29 |
| `purge smt:30m+ mss A/M flow -> plan` | 56 | 61% | +0.054 | +3.0 | 0.344 | 1.00 | 1.00 | +0.12 | +0.03 | -0.00 |
| `purge smt:30m+ mss -> 2R` | 247 | 40% | +0.042 | +10.3 | 0.305 | 1.00 | 1.00 | -0.16 | +0.38 | -0.05 |
| `purge smt:none mss A/M -> plan` | 258 | 50% | +0.028 | +7.2 | 0.380 | 1.00 | 1.00 | +0.04 | +0.35 | -0.26 |
| `purge smt:30m+ mss flow -> plan` | 75 | 60% | +0.022 | +1.7 | 0.420 | 1.00 | 1.00 | +0.13 | -0.06 | -0.01 |
| `purge smt:none mss -> 2R` | 316 | 39% | +0.016 | +5.1 | 0.413 | 1.00 | 1.00 | -0.16 | +0.33 | -0.08 |
| `purge smt:none mss A/M -> 2R` | 248 | 39% | +0.015 | +3.7 | 0.428 | 1.00 | 1.00 | -0.15 | +0.28 | -0.04 |
| `purge smt:any mss -> 2R` | 314 | 39% | +0.014 | +4.2 | 0.427 | 1.00 | 1.00 | -0.16 | +0.32 | -0.07 |

## The final pick on the training span, by tag

**label**

| label | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| AM A | 14 | 0.500 | 0.119 | 1.667 |
| AM M | 21 | 0.714 | 0.157 | 3.289 |
| LO A | 25 | 0.400 | 0.663 | 16.587 |
| LO M | 24 | 0.667 | 0.164 | 3.927 |

**phase**

| phase | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| A | 39 | 0.436 | 0.468 | 18.254 |
| M | 45 | 0.689 | 0.160 | 7.216 |

**macro**

| macro | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| False | 48 | 0.500 | 0.260 | 12.501 |
| True | 36 | 0.667 | 0.360 | 12.968 |

**smt**

| smt | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| - | 84 | 0.571 | 0.303 | 25.470 |

**side**

| side | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| long | 39 | 0.641 | 0.150 | 5.864 |
| short | 45 | 0.511 | 0.436 | 19.606 |

**symbol**

| symbol | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| DJ30ft | 28 | 0.464 | -0.149 | -4.164 |
| NAS100ft | 29 | 0.655 | 0.388 | 11.241 |
| SP500ft | 27 | 0.593 | 0.681 | 18.393 |

