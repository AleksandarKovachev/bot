# Pattern research on the Vantage indices

Data: 1m bars 2026-08-31 to 2026-12-08 (UTC); locked holdout from 2026-11-11.
Costs (round trip, price units): {'NAS100ft': 1.7, 'SP500ft': 0.45, 'DJ30ft': 3.0}. 48 candidates, the same rules on NAS100ft, SP500ft and DJ30ft (each against the other two), pooled.

## The honest numbers (pooled)

- Walk-forward out of sample: 185 trades, win 41%, avg +0.032 R, total +6.0 R, p 0.370
- Random-direction baseline (final pick's entries and stops): 169 trades, win 39%, avg +0.034 R, total +5.7 R, p 0.369
- Final pick: `checklist:no-filters -> 2R`; locked holdout: 71 trades, win 38%, avg -0.026 R, total -1.9 R, p 0.568

## Each family's own pick (exploratory: one holdout look per family)

| family | pick | walk-forward OOS | baseline | holdout |
|---|---|---|---|---|
| sweep | `sweep:london+smt -> 2R` | 83 trades, win 39%, avg +0.064 R, total +5.3 R, p 0.345 | 39 trades, win 44%, avg +0.188 R, total +7.3 R, p 0.221 | 25 trades, win 52%, avg +0.392 R, total +9.8 R, p 0.102 |
| csd | `csd:RH+RL:kz -> 2R` | 357 trades, win 43%, avg +0.057 R, total +20.5 R, p 0.209 | 345 trades, win 37%, avg +0.007 R, total +2.4 R, p 0.463 | 217 trades, win 31%, avg -0.138 R, total -30.0 R, p 0.935 |
| checklist | `checklist:no-filters -> 2R` | 159 trades, win 45%, avg +0.181 R, total +28.8 R, p 0.042 | 169 trades, win 39%, avg +0.034 R, total +5.7 R, p 0.369 | 71 trades, win 38%, avg -0.026 R, total -1.9 R, p 0.568 |
| orb | `orb:mid -> 1R` | 116 trades, win 48%, avg -0.081 R, total -9.3 R, p 0.852 | 143 trades, win 52%, avg +0.027 R, total +3.9 R, p 0.365 | 54 trades, win 52%, avg -0.025 R, total -1.4 R, p 0.578 |
| midnight | `midnight:after-sweep -> level` | 96 trades, win 41%, avg +0.056 R, total +5.4 R, p 0.420 | 98 trades, win 46%, avg -0.021 R, total -2.1 R, p 0.556 | 28 trades, win 50%, avg +0.018 R, total +0.5 R, p 0.469 |
| smt | `smt:15m:any:on_chart -> 2R` | 829 trades, win 32%, avg -0.192 R, total -159.0 R, p 1.000 | 110 trades, win 42%, avg +0.030 R, total +3.3 R, p 0.340 | 104 trades, win 43%, avg -0.005 R, total -0.5 R, p 0.588 |

## Each instrument alone

| instrument | pick | OOS | holdout |
|---|---|---|---|
| NAS100ft | `sweep:london -> 2R` | 90 trades, win 37%, avg -0.104 R, total -9.3 R, p 0.770 | 20 trades, win 35%, avg +0.031 R, total +0.6 R, p 0.462 |
| SP500ft | `checklist:no-filters -> 2R` | 69 trades, win 54%, avg +0.022 R, total +1.5 R, p 0.438 | 25 trades, win 20%, avg -0.556 R, total -13.9 R, p 0.996 |
| DJ30ft | `midnight:all -> level` | 71 trades, win 41%, avg +0.001 R, total +0.1 R, p 0.497 | 18 trades, win 67%, avg +0.346 R, total +6.2 R, p 0.130 |

## Candidates on the training span (top 20 by avg R)

| candidate | n | win | avg R | total R | p | Holm | BH | NAS100ft | SP500ft | DJ30ft |
|---|---|---|---|---|---|---|---|---|---|---|
| `sweep:asia+smt -> level` | 9 | 44% | +1.697 | +15.3 | 0.106 | 1.00 | 1.00 | -1.07 | +2.08 | +4.09 |
| `sweep:asia+smt -> 2R` | 9 | 44% | +0.247 | +2.2 | 0.327 | 1.00 | 1.00 | -1.07 | -0.12 | +1.93 |
| `checklist:no-filters -> 2R` | 169 | 46% | +0.200 | +33.8 | 0.025 | 1.00 | 0.57 | +0.16 | +0.24 | +0.20 |
| `checklist:no-smt -> 2R` | 245 | 44% | +0.142 | +34.7 | 0.046 | 1.00 | 0.57 | +0.10 | +0.02 | +0.31 |
| `checklist:mss-only -> 2R` | 89 | 46% | +0.136 | +12.1 | 0.128 | 1.00 | 1.00 | +0.04 | +0.05 | +0.31 |
| `csd:RH+RL:kz -> 2R` | 339 | 42% | +0.127 | +42.9 | 0.047 | 1.00 | 0.57 | +0.02 | +0.02 | +0.33 |
| `midnight:after-sweep -> level` | 98 | 44% | +0.124 | +12.2 | 0.327 | 1.00 | 1.00 | -0.23 | -0.23 | +0.68 |
| `sweep:london+smt -> 2R` | 39 | 41% | +0.111 | +4.3 | 0.323 | 1.00 | 1.00 | +0.50 | -0.06 | -0.11 |
| `csd:RH+RL+FCL2+FCL1:kz -> 2R` | 527 | 41% | +0.106 | +55.6 | 0.042 | 1.00 | 0.57 | +0.09 | +0.01 | +0.21 |
| `midnight:all -> level` | 140 | 41% | +0.068 | +9.6 | 0.390 | 1.00 | 1.00 | -0.33 | -0.41 | +0.95 |
| `csd:RH+RL:kz -> eq` | 334 | 59% | +0.047 | +15.8 | 0.208 | 1.00 | 1.00 | +0.01 | +0.04 | +0.09 |
| `csd:RH+RL+FCL2+FCL1:kz -> eq` | 563 | 61% | +0.032 | +18.2 | 0.218 | 1.00 | 1.00 | +0.04 | +0.01 | +0.05 |
| `checklist:no-filters -> level` | 149 | 44% | +0.002 | +0.3 | 0.493 | 1.00 | 1.00 | +0.04 | -0.01 | -0.02 |
| `sweep:london -> 2R` | 115 | 36% | -0.035 | -4.0 | 0.602 | 1.00 | 1.00 | +0.47 | -0.32 | -0.23 |
| `checklist:mss-only -> level` | 48 | 67% | -0.039 | -1.8 | 0.654 | 1.00 | 1.00 | -0.14 | -0.04 | +0.11 |
| `smt:15m:any:on_chart -> 2R` | 111 | 39% | -0.043 | -4.8 | 0.738 | 1.00 | 1.00 | -0.18 | -0.03 | +0.07 |
| `csd:RH+RL+FCL2+FCL1:all -> 2R` | 1420 | 37% | -0.044 | -62.5 | 0.893 | 1.00 | 1.00 | -0.07 | -0.05 | -0.01 |
| `orb:mid -> 1R` | 143 | 49% | -0.048 | -6.9 | 0.730 | 1.00 | 1.00 | -0.04 | -0.01 | -0.10 |
| `csd:RH+RL:all -> 2R` | 911 | 37% | -0.057 | -52.4 | 0.909 | 1.00 | 1.00 | -0.10 | -0.11 | +0.05 |
| `orb:range -> 1R` | 143 | 46% | -0.064 | -9.2 | 0.836 | 1.00 | 1.00 | +0.01 | -0.04 | -0.16 |
