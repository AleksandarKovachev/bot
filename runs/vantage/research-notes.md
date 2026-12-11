# Vantage index research

Data: `data/vantage/`, 1m MT5 bars of NAS100ft, SP500ft and DJ30ft, Aug. 31 to Dec. 8, 2026 (UTC),
about 97,400 bars each: 14 weeks. MT5 exposed no earlier bars on the terminal (its "Max. bars in
chart" setting caps the history near 100,000 bars).

## The clock (fixed 2026-12-11)

MT5 returned the bar times on Vantage's server clock, New York + 7 h (UTC+2 in winter, UTC+3 in
summer), and the first runs read them as UTC: every New York window (the SMT's 30M / 90M / AM-PM /
session / day cycles, the TMU cycles, sessions and killzones) sat 2-3 hours off. The evidence: the
mean 1m range jumps at "16:30" (the 09:30 NY cash open) before and after the US daylight-saving
change, including the week the EU had already switched, and the daily break sits at "00:00"
(17:00 NY). The feed now converts to UTC and the cache was rewritten into UTC days; the cash-open
jump lands at 09:30 NY on all three indices. The NAS100 grid below is the rerun on the fixed data.

## NAS100 SMT grid (84 candidates: 1m / 5m / 15m and pairs, any / all, new / on_chart, 1h bias,
RR 1.5 / RR 2 / EQ)

| Round-trip cost | Walk-forward OOS (n, avg R) | Random baseline (n, avg R) | Locked 4-week holdout (n, avg R) |
| --- | --- | --- | --- |
| 0.00 (idealized) | 521, +0.885 | 1,306, +0.674 | 556, -0.151 |
| 1.70 (spread proxy) | 34, +0.051 | 27, +0.288 | 35, +0.101 |
| 3.40 (2x) | 41, -0.161 | 21, +0.121 | 30, -0.000 |

At zero cost the random baseline is nearly as good: tiny stops and an EQ target make any direction
look good, so the zero-cost number measures the trade construction, not the SMT. With the spread,
most 1m / 5m SMT stops are tighter than 4x the cost and are skipped; what is left is noise. No
candidate survives Holm.

## Pattern families on all three indices (`python -m po3bt.cfd.pattern_report`)

48 candidates fixed before the run (`po3bt.cfd.patterns`), the same rules on all three indices
(each against the other two), pooled: London / Asia / previous-day sweeps in NY AM with and
without an SMT on the sweep, CSDs at the PO3 range edges (all day / killzones), the 90-minute
Purge -> SMT -> MSS / CSD checklist at market (strict, without filters, without the SMT, MSS only),
the opening-range break (a non-ICT control), the midnight-open fade, and the SMT on 15m / 30m /
1h. Costs 1.70 / 0.45 / 3.0 points (the same share of the price), then doubled. Reports:
`runs/vantage/patterns/cost1x/` and `cost2x/`.

| | 1x cost | 2x cost |
| --- | --- | --- |
| Walk-forward OOS, pooled | 185 trades, +0.032 R | 170 trades, +0.058 R |
| Random-direction baseline | 169 trades, +0.034 R | 169 trades, -0.005 R |
| Final pick | checklist, no filters, 2R | the same |
| Locked holdout (Nov. 11 - Dec. 8) | 71 trades, -0.026 R | 71 trades, -0.058 R |
| Best Holm / BH p | 1.00 / 0.57 | 1.00 / 1.00 |

Per family (its own walk-forward pick; one holdout look per family, so exploratory):

- **Checklist (90m Purge -> SMT -> MSS / CSD), no premium / order-flow filters, 2R**: the only
  candidate positive on all three indices in training (+0.16 / +0.24 / +0.20 R) and out of sample
  (+0.18 R, 159 trades, p 0.04), but -0.03 R on the holdout. In training the edge is the shorts
  (+0.42 R, 85 trades; longs -0.03 R) and the AM M cycle (+0.41 R): a direction that worked in
  one stretch of the market, not yet a pattern. The SMT adds little: without it +0.14 R.
- **London sweep + SMT, 2R**: +0.06 R out of sample (83 trades), +0.39 R on the holdout but only
  25 trades (p 0.10); in training it is positive on NAS100 only.
- **CSD at RH / RL in the killzones, 2R**: +0.13 R in training (339 trades), +0.06 R out of sample,
  -0.14 R on the holdout (217 trades). All day it loses.
- **SMT on 15m / 30m / 1h**: loses out of sample (-0.19 R over 829 trades at 1x).
- **Opening-range break** (the control) and **midnight fade**: about zero or negative; the fade
  works on DJ30 only.

## The Matrix setups from the screenshots (`python -m po3bt.cfd.matrix_report`)

The two setups of the "Po43 · The Matrix Unlocked" indicator the user shared, rebuilt on 1m bars
with every part the screenshots show (`po3bt.cfd.matrix`):

- **Purge & Revert**: a London / NY AM 90m cycle takes the previous cycle's high (low), then an
  MSS (or a close back inside) before the cycle ends; T1 = the previous cycle's other extreme (the
  DOL), T2 = the next untaken liquidity.
- **Sweep Reversal**: a bar takes the previous 30m cycle's high (low) and a 1m close comes back
  inside within 5 bars; T1 / T2 = the two nearest untaken liquidity levels.
- The SMT at the sweep (within 10 bars of it): any cycle on the 1m chart (3M / 10M fractal too),
  only 30M and longer, or none; the extreme in an A or M cycle ("High in A / Low in M") or
  anywhere; the 90m order flow or not. The liquidity book: PD, PW, Asia, London and today's
  finished LO / AM cycles. Traded the indicator's way (half at T1, the rest's stop to the entry,
  the rest at T2) or at 2R.

72 candidates (36 variants x 2 ways), pooled over the three indices, reports in
`runs/vantage/matrix/cost1x/` and `cost2x/`:

| | 1x cost | 2x cost |
| --- | --- | --- |
| Walk-forward OOS, pooled | 153 trades, -0.227 R | 85 trades, -0.391 R |
| Random-direction baseline | 93 trades, -0.188 R | 103 trades, -0.102 R |
| Final pick | Purge & Revert, no SMT, MSS, A/M, order flow, T1/T2 plan | Sweep Reversal, any SMT, A/M, order flow, plan |
| Locked holdout | 35 trades, -0.329 R | 74 trades, -0.165 R |
| Best Holm p | 1.00 | 1.00 |

- Purge & Revert with the order-flow filter is the best family in training (+0.30 R, 84 trades;
  +0.39 / +0.68 R on NAS100 / SP500, -0.15 R on DJ30) but +0.07 R out of sample and -0.33 R on
  the holdout.
- Sweep Reversal flips sign between the periods (training +0.26 R, out of sample -0.26 R,
  holdout +0.30 R): its wins are rare (15-23 %) and large, so a few trades decide each number.
- The SMT at the sweep adds nothing measurable: the best variants are "no SMT" or "any SMT",
  and requiring 30M+ does not lift them. The A/M and order-flow filters lift the training
  numbers, which is what filters chosen on the same data do.

## What this says

Nothing here is a validated trading pattern. 14 weeks is a short sample, and the holdout fell
in a different market (from their October highs NAS100 fell about 20 %, the S&P 500 and the Dow
11-13 %): no candidate is significant
after the correction for 48 tries, and none keeps its edge on the holdout.

Worth watching (forward test, paper or alerts, before any money):

1. The 90-minute checklist without the premium / order-flow filters, 2R target.
2. The London sweep + SMT in NY AM, 2R target.

The Matrix setups as the screenshots draw them show no edge on this data, in any variant.

What would make the next run worth more than this one:

- **More history.** Raise MT5 "Max. bars in chart" to Unlimited (Tools -> Options -> Charts),
  scroll the 1m charts back, and re-download: a year of 1m bars turns 14 weekly folds into 50.
- **Real spreads.** The 1.70 is one snapshot; MT5's tick history (bid / ask) gives the spread at
  each entry, which matters most for the tight intraday stops.
- **Keep the grid fixed.** Every new variant is another try for the Holm / BH correction; choose
  the variants before looking at the results, as above.
