# The Matrix setups v2 (Purge & Revert, Sweep Reversal) on the Vantage indices

**Exploratory.** The last 4 weeks hold the replay days the rules were fitted on and were scored by earlier runs: they are not a clean holdout.

1m bars 2026-08-31 to 2026-12-08 (UTC); last 4 weeks from 2026-11-11. Costs: {'NAS100ft': 1.7, 'SP500ft': 0.45, 'DJ30ft': 3.0}.

Grid, fixed before the run: setup (Purge & Revert with confirmation first / MSS / reclaim; Sweep Reversal) x SMT at the sweep (any, 30M+, none) x extreme in the A / M third (off, on) x 90m order flow (off, on) x entry (gap edge, market) x management (T1 / T2 plan, 2R): 192 candidates, pooled over the three indices.

## The numbers (pooled)

- Walk-forward out of sample: 176 trades, win 39%, avg -0.062 R, total -11.0 R, p 0.736
- Random-direction baseline (final pick, same distances): 492 trades, win 37%, avg -0.022 R, total -10.6 R, p 0.642
- Final pick: `purge mss smt:30m+ A/M market -> 2R`; last 4 weeks: 155 trades, win 41%, avg +0.069 R, total +10.7 R, p 0.260

## Each setup type's own pick

| setup | pick | walk-forward OOS | baseline | last 4 weeks |
|---|---|---|---|---|
| purge | `purge mss smt:30m+ A/M market -> 2R` | 164 trades, win 41%, avg +0.016 R, total +2.6 R, p 0.438 | 492 trades, win 37%, avg -0.022 R, total -10.6 R, p 0.642 | 155 trades, win 41%, avg +0.069 R, total +10.7 R, p 0.260 |
| sweep | `sweep smt:none A/M edge -> 2R` | 571 trades, win 26%, avg -0.104 R, total -59.1 R, p 0.857 | 706 trades, win 33%, avg -0.126 R, total -88.9 R, p 0.992 | 241 trades, win 32%, avg -0.127 R, total -30.6 R, p 0.921 |

## Candidates on the training span (top 25 by avg R)

| candidate | n | win | avg R | total R | p | Holm | BH | NAS100ft | SP500ft | DJ30ft |
|---|---|---|---|---|---|---|---|---|---|---|
| `sweep smt:30m+ flow edge -> plan` | 244 | 22% | +0.124 | +30.2 | 0.286 | 1.00 | 1.00 | +0.38 | -0.28 | +0.26 |
| `purge mss smt:30m+ A/M flow market -> plan` | 129 | 51% | +0.097 | +12.5 | 0.232 | 1.00 | 1.00 | +0.29 | -0.05 | +0.07 |
| `purge mss smt:30m+ A/M flow market -> 2R` | 131 | 44% | +0.092 | +12.0 | 0.213 | 1.00 | 1.00 | +0.04 | +0.07 | +0.15 |
| `purge mss smt:any A/M flow market -> plan` | 150 | 51% | +0.083 | +12.5 | 0.243 | 1.00 | 1.00 | +0.27 | +0.00 | +0.01 |
| `purge mss smt:none A/M flow market -> plan` | 150 | 51% | +0.083 | +12.5 | 0.243 | 1.00 | 1.00 | +0.27 | +0.00 | +0.01 |
| `purge mss smt:30m+ flow market -> plan` | 151 | 50% | +0.065 | +9.8 | 0.293 | 1.00 | 1.00 | +0.17 | +0.02 | +0.01 |
| `purge mss smt:30m+ flow market -> 2R` | 155 | 42% | +0.064 | +10.0 | 0.270 | 1.00 | 1.00 | +0.02 | +0.11 | +0.06 |
| `purge mss smt:30m+ A/M market -> 2R` | 492 | 41% | +0.063 | +31.1 | 0.146 | 1.00 | 1.00 | +0.06 | +0.22 | -0.06 |
| `sweep smt:any flow edge -> plan` | 337 | 23% | +0.061 | +20.4 | 0.360 | 1.00 | 1.00 | +0.31 | -0.26 | +0.12 |
| `purge mss smt:any A/M flow market -> 2R` | 153 | 42% | +0.060 | +9.3 | 0.282 | 1.00 | 1.00 | +0.01 | +0.05 | +0.11 |
| `purge mss smt:none A/M flow market -> 2R` | 154 | 42% | +0.057 | +8.7 | 0.294 | 1.00 | 1.00 | +0.01 | +0.05 | +0.10 |
| `purge mss smt:any flow market -> plan` | 177 | 50% | +0.051 | +9.0 | 0.318 | 1.00 | 1.00 | +0.15 | +0.02 | +0.00 |
| `purge mss smt:none flow market -> plan` | 177 | 50% | +0.051 | +9.0 | 0.318 | 1.00 | 1.00 | +0.15 | +0.02 | +0.00 |
| `sweep smt:none flow edge -> plan` | 343 | 23% | +0.046 | +15.8 | 0.390 | 1.00 | 1.00 | +0.30 | -0.27 | +0.10 |
| `sweep smt:any A/M flow edge -> plan` | 184 | 23% | +0.044 | +8.1 | 0.419 | 1.00 | 1.00 | +0.21 | -0.24 | +0.14 |
| `sweep smt:any A/M flow edge -> 2R` | 180 | 39% | +0.043 | +7.8 | 0.345 | 1.00 | 1.00 | +0.25 | -0.18 | +0.03 |
| `sweep smt:none A/M flow edge -> plan` | 187 | 24% | +0.037 | +6.9 | 0.431 | 1.00 | 1.00 | +0.21 | -0.26 | +0.14 |
| `sweep smt:none A/M flow edge -> 2R` | 183 | 39% | +0.036 | +6.6 | 0.368 | 1.00 | 1.00 | +0.25 | -0.20 | +0.03 |
| `purge mss smt:any flow market -> 2R` | 182 | 41% | +0.027 | +4.9 | 0.388 | 1.00 | 1.00 | -0.02 | +0.05 | +0.04 |
| `purge mss smt:none flow market -> 2R` | 183 | 40% | +0.024 | +4.4 | 0.400 | 1.00 | 1.00 | -0.02 | +0.05 | +0.03 |
| `purge mss smt:any A/M market -> 2R` | 577 | 40% | +0.020 | +11.3 | 0.360 | 1.00 | 1.00 | +0.03 | +0.16 | -0.11 |
| `sweep smt:30m+ flow edge -> 2R` | 246 | 38% | +0.020 | +4.8 | 0.416 | 1.00 | 1.00 | +0.15 | -0.22 | +0.10 |
| `purge mss smt:none A/M market -> 2R` | 578 | 40% | +0.019 | +10.8 | 0.366 | 1.00 | 1.00 | +0.03 | +0.16 | -0.11 |
| `purge mss smt:30m+ market -> 2R` | 562 | 40% | +0.017 | +9.6 | 0.379 | 1.00 | 1.00 | +0.01 | +0.19 | -0.12 |
| `sweep smt:30m+ A/M flow edge -> 2R` | 145 | 38% | +0.005 | +0.8 | 0.482 | 1.00 | 1.00 | +0.16 | -0.28 | +0.15 |

## The final pick on the training span, by tag

**label**

| label | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| AM A | 61 | 0.311 | -0.104 | -6.341 |
| AM D | 67 | 0.388 | -0.119 | -7.980 |
| AM M | 67 | 0.448 | 0.146 | 9.750 |
| LO D | 66 | 0.348 | -0.053 | -3.500 |
| LO M | 66 | 0.485 | 0.296 | 19.553 |
| PM A | 49 | 0.551 | 0.433 | 21.222 |
| PM D | 66 | 0.394 | -0.074 | -4.892 |
| PM M | 50 | 0.400 | 0.066 | 3.316 |

**phase**

| phase | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| A | 353 | 0.425 | 0.114 | 40.268 |
| M | 139 | 0.381 | -0.066 | -9.139 |

**macro**

| macro | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| False | 244 | 0.422 | 0.087 | 21.109 |
| True | 248 | 0.403 | 0.040 | 10.020 |

**smt**

| smt | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| 30m+ | 492 | 0.413 | 0.063 | 31.129 |

**level_smt**

| level_smt | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| False | 90 | 0.444 | 0.136 | 12.248 |
| True | 402 | 0.405 | 0.047 | 18.881 |

**side**

| side | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| long | 258 | 0.419 | 0.096 | 24.773 |
| short | 234 | 0.406 | 0.027 | 6.356 |

**symbol**

| symbol | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| DJ30ft | 192 | 0.375 | -0.064 | -12.383 |
| NAS100ft | 142 | 0.408 | 0.063 | 8.931 |
| SP500ft | 158 | 0.462 | 0.219 | 34.581 |

