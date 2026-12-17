# The Matrix setups v2 (Purge & Revert, Sweep Reversal) on the Vantage indices

**Exploratory.** The last 4 weeks hold the replay days the rules were fitted on and were scored by earlier runs: they are not a clean holdout.

1m bars 2026-08-31 to 2026-12-08 (UTC); last 4 weeks from 2026-11-11. Costs: {'NAS100ft': 3.4, 'SP500ft': 0.9, 'DJ30ft': 6.0}.

Grid, fixed before the run: setup (Purge & Revert with confirmation first / MSS / reclaim; Sweep Reversal) x SMT at the sweep (any, 30M+, none) x extreme in the A / M third (off, on) x 90m order flow (off, on) x entry (gap edge, market) x management (T1 / T2 plan, 2R): 192 candidates, pooled over the three indices.

## The numbers (pooled)

- Walk-forward out of sample: 142 trades, win 29%, avg -0.163 R, total -23.1 R, p 0.862
- Random-direction baseline (final pick, same distances): 879 trades, win 23%, avg -0.082 R, total -71.8 R, p 0.844
- Final pick: `sweep smt:none A/M market -> plan`; last 4 weeks: 510 trades, win 18%, avg -0.100 R, total -51.0 R, p 0.783

## Each setup type's own pick

| setup | pick | walk-forward OOS | baseline | last 4 weeks |
|---|---|---|---|---|
| purge | `purge mss smt:30m+ A/M market -> 2R` | 128 trades, win 38%, avg -0.119 R, total -15.3 R, p 0.858 | 483 trades, win 37%, avg -0.057 R, total -27.6 R, p 0.831 | 154 trades, win 41%, avg +0.045 R, total +7.0 R, p 0.338 |
| sweep | `sweep smt:none A/M market -> plan` | 144 trades, win 28%, avg -0.179 R, total -25.8 R, p 0.886 | 879 trades, win 23%, avg -0.082 R, total -71.8 R, p 0.844 | 510 trades, win 18%, avg -0.100 R, total -51.0 R, p 0.783 |

## Candidates on the training span (top 25 by avg R)

| candidate | n | win | avg R | total R | p | Holm | BH | NAS100ft | SP500ft | DJ30ft |
|---|---|---|---|---|---|---|---|---|---|---|
| `sweep smt:any A/M flow edge -> 2R` | 101 | 44% | +0.142 | +14.3 | 0.168 | 1.00 | 1.00 | +0.39 | -0.19 | +0.10 |
| `sweep smt:none A/M flow edge -> 2R` | 103 | 44% | +0.137 | +14.2 | 0.171 | 1.00 | 1.00 | +0.39 | -0.19 | +0.09 |
| `sweep smt:30m+ A/M flow edge -> 2R` | 80 | 42% | +0.131 | +10.5 | 0.214 | 1.00 | 1.00 | +0.27 | -0.24 | +0.37 |
| `sweep smt:any A/M flow market -> plan` | 265 | 28% | +0.110 | +29.0 | 0.234 | 1.00 | 1.00 | -0.03 | -0.27 | +0.73 |
| `sweep smt:none A/M market -> plan` | 878 | 27% | +0.107 | +93.9 | 0.103 | 1.00 | 1.00 | -0.01 | -0.17 | +0.53 |
| `sweep smt:any A/M flow market -> 2R` | 279 | 42% | +0.096 | +26.9 | 0.139 | 1.00 | 1.00 | +0.01 | -0.00 | +0.34 |
| `sweep smt:none A/M flow market -> plan` | 271 | 28% | +0.095 | +25.8 | 0.260 | 1.00 | 1.00 | -0.04 | -0.29 | +0.70 |
| `sweep smt:any A/M market -> plan` | 855 | 27% | +0.094 | +80.7 | 0.134 | 1.00 | 1.00 | -0.03 | -0.21 | +0.57 |
| `sweep smt:none A/M flow market -> 2R` | 285 | 42% | +0.081 | +23.2 | 0.177 | 1.00 | 1.00 | +0.00 | -0.03 | +0.32 |
| `sweep smt:30m+ A/M market -> plan` | 640 | 26% | +0.076 | +48.6 | 0.218 | 1.00 | 1.00 | -0.12 | -0.29 | +0.74 |
| `purge mss smt:30m+ A/M flow market -> plan` | 128 | 51% | +0.062 | +7.9 | 0.320 | 1.00 | 1.00 | +0.25 | -0.07 | +0.03 |
| `purge mss smt:30m+ A/M flow market -> 2R` | 130 | 44% | +0.056 | +7.3 | 0.312 | 1.00 | 1.00 | +0.00 | +0.04 | +0.11 |
| `purge mss smt:any A/M flow market -> plan` | 148 | 51% | +0.055 | +8.2 | 0.323 | 1.00 | 1.00 | +0.23 | -0.00 | -0.04 |
| `purge mss smt:none A/M flow market -> plan` | 148 | 51% | +0.055 | +8.2 | 0.323 | 1.00 | 1.00 | +0.23 | -0.00 | -0.04 |
| `sweep smt:none A/M edge -> plan` | 384 | 28% | +0.037 | +14.1 | 0.377 | 1.00 | 1.00 | +0.06 | -0.26 | +0.21 |
| `purge mss smt:any A/M flow market -> 2R` | 151 | 43% | +0.032 | +4.8 | 0.381 | 1.00 | 1.00 | -0.02 | +0.04 | +0.07 |
| `sweep smt:30m+ A/M flow market -> 2R` | 209 | 40% | +0.032 | +6.7 | 0.377 | 1.00 | 1.00 | -0.09 | -0.15 | +0.46 |
| `purge mss smt:30m+ flow market -> plan` | 150 | 50% | +0.029 | +4.4 | 0.402 | 1.00 | 1.00 | +0.13 | -0.01 | -0.03 |
| `purge mss smt:30m+ flow market -> 2R` | 154 | 42% | +0.029 | +4.4 | 0.392 | 1.00 | 1.00 | -0.01 | +0.08 | +0.01 |
| `purge mss smt:none flow market -> plan` | 174 | 51% | +0.028 | +4.9 | 0.397 | 1.00 | 1.00 | +0.11 | +0.03 | -0.04 |
| `purge mss smt:any flow market -> plan` | 174 | 51% | +0.028 | +4.9 | 0.397 | 1.00 | 1.00 | +0.11 | +0.03 | -0.04 |
| `purge mss smt:none A/M flow market -> 2R` | 152 | 43% | +0.028 | +4.3 | 0.394 | 1.00 | 1.00 | -0.02 | +0.04 | +0.06 |
| `purge mss smt:30m+ A/M market -> 2R` | 483 | 41% | +0.017 | +8.1 | 0.390 | 1.00 | 1.00 | +0.02 | +0.18 | -0.11 |
| `sweep smt:none A/M market -> 2R` | 895 | 39% | +0.008 | +7.0 | 0.436 | 1.00 | 1.00 | +0.00 | -0.10 | +0.11 |
| `sweep smt:any A/M market -> 2R` | 872 | 39% | +0.004 | +3.3 | 0.469 | 1.00 | 1.00 | -0.00 | -0.12 | +0.12 |

## The final pick on the training span, by tag

**label**

| label | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| AM A | 75 | 0.227 | -0.185 | -13.890 |
| AM D | 169 | 0.231 | 0.172 | 29.066 |
| AM M | 131 | 0.252 | -0.065 | -8.576 |
| LO A | 65 | 0.338 | 0.495 | 32.199 |
| LO D | 54 | 0.278 | 0.150 | 8.085 |
| LO M | 88 | 0.295 | 0.256 | 22.513 |
| PM A | 93 | 0.258 | 0.136 | 12.665 |
| PM D | 107 | 0.280 | 0.115 | 12.289 |
| PM M | 96 | 0.312 | -0.005 | -0.450 |

**phase**

| phase | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| A | 485 | 0.285 | 0.209 | 101.197 |
| M | 393 | 0.249 | -0.019 | -7.295 |

**macro**

| macro | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| False | 403 | 0.246 | -0.012 | -4.647 |
| True | 475 | 0.288 | 0.207 | 98.549 |

**smt**

| smt | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
|  | 23 | 0.348 | 0.575 | 13.216 |
| 30m+ | 640 | 0.259 | 0.076 | 48.632 |
| any | 215 | 0.288 | 0.149 | 32.055 |

**level_smt**

| level_smt | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| False | 268 | 0.261 | 0.024 | 6.535 |
| True | 610 | 0.272 | 0.143 | 87.367 |

**side**

| side | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| long | 441 | 0.249 | 0.075 | 33.033 |
| short | 437 | 0.288 | 0.139 | 60.868 |

**symbol**

| symbol | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| DJ30ft | 250 | 0.332 | 0.528 | 132.115 |
| NAS100ft | 414 | 0.232 | -0.006 | -2.350 |
| SP500ft | 214 | 0.266 | -0.168 | -35.864 |

