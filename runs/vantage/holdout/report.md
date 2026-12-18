# Pre-registered clean test

Trades starting 2020-09-28 to 2026-08-31 (UTC, end exclusive), pooled over NAS100ft, SP500ft, DJ30ft; costs {'NAS100ft': 1.7, 'SP500ft': 0.45, 'DJ30ft': 3.0} (1x) and double (2x). The five candidates and the pass rule were committed before this run (runs/vantage/research-notes.md).

| # | candidate | 1x: trades, mean R, p | Holm p | 2x mean R | baseline mean R | passed |
|---|---|---|---|---|---|---|
| P1 | `checklist:no-filters -> 2R` | 4553, -0.025, 0.907 | 1.000 | -0.061 | -0.004 | no |
| P2 | `sweep:london+smt -> 2R` | 1239, -0.102, 0.994 | 1.000 | -0.126 | -0.108 | no |
| M1 | `purge mss smt:30m+ A/M market -> 2R` | 13603, -0.058, 1.000 | 1.000 | -0.099 | -0.074 | no |
| M2 | `sweep smt:none A/M edge -> 2R` | 15066, -0.142, 1.000 | 1.000 | -0.180 | -0.107 | no |
| M3 | `sweep smt:none A/M market -> plan` | 44392, -0.131, 1.000 | 1.000 | -0.167 | -0.135 | no |

## P1 `checklist:no-filters -> 2R` (description only)

- 1x: 4553 trades, win 38%, avg -0.025 R, total -114.9 R, p 0.907
- 2x: 4411 trades, win 38%, avg -0.061 R, total -270.7 R, p 0.999
- baseline: 4513 trades, win 39%, avg -0.004 R, total -19.1 R, p 0.586

**1x by year**

| year | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| 2020 | 184 | 0.380 | -0.052 | -9.563 |
| 2021 | 737 | 0.393 | -0.032 | -23.857 |
| 2022 | 747 | 0.356 | -0.092 | -68.383 |
| 2023 | 710 | 0.377 | -0.057 | -40.694 |
| 2024 | 784 | 0.397 | 0.027 | 21.296 |
| 2025 | 806 | 0.401 | 0.035 | 27.994 |
| 2026 | 585 | 0.362 | -0.037 | -21.659 |

**1x by symbol**

| symbol | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| DJ30ft | 1391 | 0.387 | -0.005 | -6.484 |
| NAS100ft | 1797 | 0.373 | -0.046 | -83.217 |
| SP500ft | 1365 | 0.389 | -0.018 | -25.166 |


## P2 `sweep:london+smt -> 2R` (description only)

- 1x: 1239 trades, win 34%, avg -0.102 R, total -126.1 R, p 0.994
- 2x: 731 trades, win 35%, avg -0.126 R, total -92.1 R, p 0.992
- baseline: 1243 trades, win 34%, avg -0.108 R, total -133.6 R, p 0.997

**1x by year**

| year | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| 2020 | 50 | 0.360 | -0.046 | -2.309 |
| 2021 | 190 | 0.342 | -0.109 | -20.675 |
| 2022 | 189 | 0.360 | -0.048 | -9.001 |
| 2023 | 198 | 0.298 | -0.241 | -47.776 |
| 2024 | 211 | 0.313 | -0.190 | -40.132 |
| 2025 | 234 | 0.359 | -0.046 | -10.836 |
| 2026 | 167 | 0.383 | 0.028 | 4.624 |

**1x by symbol**

| symbol | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| DJ30ft | 436 | 0.330 | -0.131 | -57.133 |
| NAS100ft | 454 | 0.366 | -0.033 | -14.899 |
| SP500ft | 349 | 0.327 | -0.155 | -54.072 |


## M1 `purge mss smt:30m+ A/M market -> 2R` (description only)

- 1x: 13603 trades, win 38%, avg -0.058 R, total -791.8 R, p 1.000
- 2x: 12073 trades, win 38%, avg -0.099 R, total -1193.3 R, p 1.000
- baseline: 13604 trades, win 37%, avg -0.074 R, total -1001.0 R, p 1.000

**1x by year**

| year | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| 2020 | 578 | 0.375 | -0.078 | -45.194 |
| 2021 | 2197 | 0.383 | -0.051 | -111.726 |
| 2022 | 2056 | 0.387 | -0.004 | -7.847 |
| 2023 | 2360 | 0.364 | -0.092 | -217.173 |
| 2024 | 2491 | 0.362 | -0.116 | -288.095 |
| 2025 | 2382 | 0.381 | -0.026 | -62.438 |
| 2026 | 1539 | 0.376 | -0.039 | -59.298 |

**1x by symbol**

| symbol | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| DJ30ft | 4586 | 0.378 | -0.049 | -225.023 |
| NAS100ft | 4499 | 0.368 | -0.076 | -343.432 |
| SP500ft | 4518 | 0.379 | -0.049 | -223.317 |


## M2 `sweep smt:none A/M edge -> 2R` (description only)

- 1x: 15066 trades, win 33%, avg -0.142 R, total -2134.0 R, p 1.000
- 2x: 7828 trades, win 33%, avg -0.180 R, total -1411.2 R, p 1.000
- baseline: 17603 trades, win 34%, avg -0.107 R, total -1886.8 R, p 1.000

**1x by year**

| year | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| 2020 | 637 | 0.339 | -0.126 | -80.476 |
| 2021 | 2228 | 0.320 | -0.198 | -440.684 |
| 2022 | 2938 | 0.339 | -0.101 | -296.234 |
| 2023 | 2339 | 0.318 | -0.206 | -480.908 |
| 2024 | 2338 | 0.337 | -0.135 | -316.304 |
| 2025 | 2724 | 0.339 | -0.117 | -317.612 |
| 2026 | 1862 | 0.335 | -0.108 | -201.754 |

**1x by symbol**

| symbol | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| DJ30ft | 4860 | 0.329 | -0.154 | -748.313 |
| NAS100ft | 5108 | 0.331 | -0.139 | -709.266 |
| SP500ft | 5098 | 0.336 | -0.133 | -676.393 |


## M3 `sweep smt:none A/M market -> plan` (description only)

- 1x: 44392 trades, win 18%, avg -0.131 R, total -5828.4 R, p 1.000
- 2x: 17407 trades, win 22%, avg -0.167 R, total -2903.7 R, p 1.000
- baseline: 44395 trades, win 18%, avg -0.135 R, total -5973.6 R, p 1.000

**1x by year**

| year | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| 2020 | 1718 | 0.193 | -0.191 | -328.399 |
| 2021 | 5566 | 0.184 | -0.173 | -965.443 |
| 2022 | 9465 | 0.173 | -0.110 | -1038.461 |
| 2023 | 5983 | 0.200 | -0.147 | -878.227 |
| 2024 | 6458 | 0.197 | -0.133 | -856.448 |
| 2025 | 8416 | 0.182 | -0.090 | -760.089 |
| 2026 | 6786 | 0.169 | -0.148 | -1001.294 |

**1x by symbol**

| symbol | n | win_rate | avg_r | total_r |
|---|---|---|---|---|
| DJ30ft | 14464 | 0.183 | -0.134 | -1938.868 |
| NAS100ft | 15958 | 0.173 | -0.135 | -2152.281 |
| SP500ft | 13970 | 0.195 | -0.124 | -1737.211 |

