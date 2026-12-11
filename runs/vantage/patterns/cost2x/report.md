# Pattern research on the Vantage indices

Data: 1m bars 2026-08-31 to 2026-12-08 (UTC); locked holdout from 2026-11-11.
Costs (round trip, price units): {'NAS100ft': 3.4, 'SP500ft': 0.9, 'DJ30ft': 6.0}. 48 candidates, the same rules on NAS100ft, SP500ft and DJ30ft (each against the other two), pooled.

## The honest numbers (pooled)

- Walk-forward out of sample: 170 trades, win 45%, avg +0.058 R, total +9.9 R, p 0.276
- Random-direction baseline (final pick's entries and stops): 169 trades, win 39%, avg -0.005 R, total -0.8 R, p 0.519
- Final pick: `checklist:no-filters -> 2R`; locked holdout: 71 trades, win 38%, avg -0.058 R, total -4.1 R, p 0.647

## Each family's own pick (exploratory: one holdout look per family)

| family | pick | walk-forward OOS | baseline | holdout |
|---|---|---|---|---|
| sweep | `sweep:london+smt -> 2R` | 51 trades, win 37%, avg -0.000 R, total -0.0 R, p 0.500 | 21 trades, win 43%, avg +0.149 R, total +3.1 R, p 0.329 | 19 trades, win 53%, avg +0.345 R, total +6.5 R, p 0.166 |
| csd | `csd:RH+RL:kz -> 2R` | 316 trades, win 44%, avg +0.024 R, total +7.7 R, p 0.372 | 345 trades, win 37%, avg -0.036 R, total -12.5 R, p 0.688 | 217 trades, win 31%, avg -0.180 R, total -39.0 R, p 0.975 |
| checklist | `checklist:no-filters -> 2R` | 158 trades, win 46%, avg +0.154 R, total +24.3 R, p 0.072 | 169 trades, win 39%, avg -0.005 R, total -0.8 R, p 0.519 | 71 trades, win 38%, avg -0.058 R, total -4.1 R, p 0.647 |
| orb | `orb:range -> 1R` | 116 trades, win 48%, avg -0.054 R, total -6.3 R, p 0.763 | 143 trades, win 57%, avg +0.061 R, total +8.7 R, p 0.176 | 54 trades, win 54%, avg +0.094 R, total +5.1 R, p 0.190 |
| midnight | `midnight:after-sweep -> 2R` | 81 trades, win 43%, avg -0.177 R, total -14.3 R, p 0.923 | 92 trades, win 38%, avg -0.079 R, total -7.3 R, p 0.718 | 28 trades, win 36%, avg -0.047 R, total -1.3 R, p 0.571 |
| smt | `smt:1h:any:on_chart -> eq` | 44 trades, win 66%, avg -0.049 R, total -2.2 R, p 0.866 | 101 trades, win 66%, avg +0.055 R, total +5.6 R, p 0.170 | 128 trades, win 61%, avg -0.051 R, total -6.5 R, p 0.974 |

## Each instrument alone

| instrument | pick | OOS | holdout |
|---|---|---|---|
| NAS100ft | `sweep:london -> 2R` | 64 trades, win 44%, avg -0.041 R, total -2.6 R, p 0.599 | 19 trades, win 37%, avg +0.051 R, total +1.0 R, p 0.440 |
| SP500ft | `checklist:no-filters -> 2R` | 69 trades, win 54%, avg -0.034 R, total -2.3 R, p 0.597 | 25 trades, win 20%, avg -0.594 R, total -14.8 R, p 0.997 |
| DJ30ft | `csd:RH+RL:kz -> 2R` | 60 trades, win 43%, avg +0.067 R, total +4.0 R, p 0.350 | 56 trades, win 41%, avg +0.015 R, total +0.9 R, p 0.467 |

## Candidates on the training span (top 20 by avg R)

| candidate | n | win | avg R | total R | p | Holm | BH | NAS100ft | SP500ft | DJ30ft |
|---|---|---|---|---|---|---|---|---|---|---|
| `sweep:asia+smt -> level` | 8 | 50% | +1.975 | +15.8 | 0.094 | 1.00 | 1.00 | -1.15 | +3.59 | +4.02 |
| `sweep:asia+smt -> 2R` | 8 | 50% | +0.344 | +2.8 | 0.282 | 1.00 | 1.00 | -1.15 | +0.30 | +1.86 |
| `checklist:no-filters -> 2R` | 169 | 46% | +0.162 | +27.4 | 0.056 | 1.00 | 1.00 | +0.13 | +0.19 | +0.16 |
| `sweep:london+smt -> 2R` | 21 | 43% | +0.149 | +3.1 | 0.328 | 1.00 | 1.00 | +0.58 | +0.04 | -0.13 |
| `checklist:mss-only -> 2R` | 89 | 45% | +0.115 | +10.2 | 0.167 | 1.00 | 1.00 | +0.03 | +0.02 | +0.29 |
| `checklist:no-smt -> 2R` | 244 | 44% | +0.110 | +26.7 | 0.097 | 1.00 | 1.00 | +0.07 | -0.01 | +0.27 |
| `csd:RH+RL:kz -> 2R` | 339 | 42% | +0.084 | +28.4 | 0.134 | 1.00 | 1.00 | -0.01 | -0.03 | +0.28 |
| `csd:RH+RL+FCL2+FCL1:kz -> 2R` | 510 | 41% | +0.063 | +32.1 | 0.155 | 1.00 | 1.00 | +0.05 | -0.07 | +0.21 |
| `csd:RH+RL:kz -> eq` | 334 | 58% | +0.002 | +0.5 | 0.489 | 1.00 | 1.00 | -0.02 | -0.02 | +0.04 |
| `csd:RH+RL+FCL2+FCL1:kz -> eq` | 522 | 58% | -0.019 | -9.7 | 0.670 | 1.00 | 1.00 | -0.00 | -0.07 | +0.01 |
| `checklist:no-filters -> level` | 149 | 44% | -0.040 | -5.9 | 0.634 | 1.00 | 1.00 | +0.01 | -0.06 | -0.06 |
| `smt:1h:any:on_chart -> eq` | 86 | 63% | -0.051 | -4.4 | 0.828 | 1.00 | 1.00 | +0.00 | -0.19 | +0.02 |
| `smt:15m:any:on_chart -> 2R` | 106 | 38% | -0.062 | -6.6 | 0.835 | 1.00 | 1.00 | -0.19 | -0.07 | +0.08 |
| `checklist:mss-only -> level` | 48 | 67% | -0.062 | -3.0 | 0.739 | 1.00 | 1.00 | -0.16 | -0.07 | +0.08 |
| `orb:mid -> 1R` | 143 | 48% | -0.074 | -10.6 | 0.826 | 1.00 | 1.00 | -0.06 | -0.04 | -0.13 |
| `smt:1h:any:on_chart -> 2R` | 113 | 44% | -0.076 | -8.6 | 0.884 | 1.00 | 1.00 | -0.07 | -0.15 | -0.02 |
| `csd:RH+RL+FCL2+FCL1:all -> 2R` | 1331 | 37% | -0.077 | -102.0 | 0.982 | 1.00 | 1.00 | -0.11 | -0.09 | -0.03 |
| `orb:range -> 1R` | 143 | 45% | -0.079 | -11.2 | 0.884 | 1.00 | 1.00 | -0.00 | -0.06 | -0.18 |
| `sweep:asia -> level` | 34 | 24% | -0.088 | -3.0 | 0.589 | 1.00 | 1.00 | -0.55 | +0.11 | +0.28 |
| `smt:15m:any:on_chart -> eq` | 112 | 60% | -0.096 | -10.7 | 0.993 | 1.00 | 1.00 | -0.10 | -0.04 | -0.16 |
