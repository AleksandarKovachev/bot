# Vantage NAS100 research run

Data: `data/vantage/`, 1m MT5 bars, Aug. 31–Dec. 9, 2026. Each symbol has 101 daily Parquet files:

- NAS100ft: 98,746 bars
- SP500ft: 98,745 bars
- DJ30ft: 98,745 bars
- Total cache: 7,548,784 bytes; zero duplicate timestamps or invalid OHLC/volume rows

The partial Dec. 10 session is fetched on every run but is not written until the UTC day closes.
MT5 currently exposes no earlier bars than Aug. 31 on this terminal.

## Nasdaq grid

Each cost run tried 84 combinations of signal timeframes (1m/5m/15m and pairs), `any`/`all`,
`new`/`on_chart`, optional 1h bias, and RR 1.5 / RR 2 / dealing-range EQ targets.

| Modeled round-trip cost | Walk-forward OOS (n, avg R, total R) | Random baseline (n, avg R) | Locked 4-week holdout (n, avg R, total R) |
| --- | --- | --- | --- |
| 0.00 (idealized) | 392, +0.884, +346.420 | 1,350, +1.036 | 560, -0.137, -76.842 |
| 1.70 (current spread proxy) | 15, +0.244, +3.666 | 11, -0.579 | 18, -0.632, -11.383 |
| 3.40 (2x proxy stress) | 65, -0.239, -15.560 | 84, +0.043 | 109, -0.011, -1.170 |

No candidate survived multiple-testing adjustment (Holm-adjusted p-values were 1.0). The top
configuration changed across cost assumptions, and none had a positive locked holdout. This
sample does not validate a trading protocol.

The 1.70 estimate comes from a single MT5 spread observation, not historical spread data; it is
used as a round-trip cost proxy. Commission and historical spread variation are not represented.
