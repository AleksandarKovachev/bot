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

## Matrix v2: replayed against the screenshots first (2026-12-17)

Before any new backtest, the Liquidity Sweeper (`po3bt.indicator.sweeper`) and setup engine v2
(`po3bt.cfd.matrix`) were made to reproduce what the Po43 screenshots show on our own bars
(`tests/replay`, design: `docs/superpowers/specs/2026-12-17-liquidity-sweeper-and-setups-design.md`).

**Liquidity tables** (NQ Nov. 27, Dec. 3, Dec. 8; Dow Dec. 8): every level within 4 points (NQ)
/ 2 points (Dow) of theirs after the day's offset (MNQ - NAS100ft +0.6 to +1.0; IC Dow - DJ30ft
-48.5), every "taken" time within a minute. Only the Dow's PD / PPD / PW prices sit off, by the
cash-vs-futures basis (+4.5 / +6 / +8 to +16.5 points, shrinking toward the Dec. 18 expiry); their
taken times match.

**Setups**: 9 of the 11 setups the screenshots draw on replayable days are found at the same
minute (+/- 2) with the same direction, cycle, swept level, T1 / T2, 30m phase, macro flag,
extreme, entry and stop (4 / 2 points). Two cannot be reproduced from our feed: NQ Dec. 8 ~07:10
(type and time hidden; its entry is our 07:12 gap edge, but nothing of ours decides then) and
NQ Dec. 8 09:16 "Swept: AM A L +5" (no level of ours near their extreme).

The replays settled these rules (each a test in `tests/cfd/test_matrix.py`):

- Purge & Revert confirms at the first of an MSS (swing n = 1) and a reclaim, and a reclaim
  needs a close beyond the purged level first: NQ Nov. 27's purge bar closed back inside (a
  wick), so the MSS decides (ours 04:22, theirs 04:20), while the Dow's 08:49 purge closed below
  and 08:50 back above (ours 08:51, theirs 08:52).
- A Purge & Revert re-arms when price passes its stop, filled or not (NQ Dec. 8: ours 09:48
  missed, then 09:57 after the new high, theirs 09:57 / 09:58).
- Sweep Reversal keeps one armed level per session block and side (the deepest swept; Po43's
  "Sweep (armed)" row), re-armed only after a filled setup was stopped.
- A failed level comes only from a filled setup that was stopped (the Dow's 08:52 long, stopped
  at 08:57, leaves "Failed L"; 09:00 sweeps it: ours 09:01, theirs 09:01).
- 30m candles: the last 3 finished candles of the session (all four 30m sweeps in the screenshots
  are among them); the old guess of 6 across sessions made far more setups.

| P&R confirmation | seen setups matched |
| --- | --- |
| first of MSS / reclaim (default) | 9 / 9 |
| reclaim | 8 / 9 |
| MSS | 7 / 9 |
| CISD | 6 / 9 |

Stop buffer: their stop minus their extreme / our ATR(14) at the decision: 0.37 (NQ Nov. 27),
0.08, 0.16, 0.22 (Dow 08:52, 09:01, 09:30): median 0.19, default `stop_atr = 0.2`. The rule is
approximate (the ratios spread 4x).

Our engine still makes more setups than the screenshots show: 2-14 per session block and type
on the replay days that no screenshot draws (the test bounds them at 15; arming every swept
level gave up to 34). Our SMT at the sweep is a weak filter: 69 % of the setups carry a 30M+ SMT
within 10 bars; NQ's 09:57 short, "SMT ✗" in Po43, has only a 3M / 10M one in ours.

## The Dec. 11-17 replays (2026-12-18)

Added from the screenshots of 2026-12-17 (26 = NQ Dec. 11, 18 / 19 / 21 = NQ Dec. 16, 27 = NQ
Dec. 17); the replay span now ends with the data (Dec. 17 14:24). MGC (20, 23, 25) has no Vantage
data; the Dow's Dec. 15 30s chart (22) has no table to fit the cash-vs-futures offset.

**Liquidity tables** (Dec. 11, Dec. 16, Dec. 17's PW H): every level and taken time matches but
three feed differences:

- The contract roll. NAS100ft rolls from the December to the March future at the Dec. 15 close
  (+275 points at 18:00; SP500ft at the Dec. 14 close, +54; DJ30ft at the Dec. 16 close, +380).
  MNQ1! was on March from Dec. 15, so our Dec. 15 sits ~270 points under theirs: Dec. 16's PD
  (and Dec. 17's PPD) cannot match. These roll gaps are not price moves: backtests across a roll
  day see them as one.
- Dec. 10's high, printed on the 18:00 reopen bar after a +108 gap (ours 27055.82, MNQ 27071.50),
  and Dec. 9's low, one 16:40 bar with a 520-point wick (ours 26351.20, MNQ 26334.50).

**Setups**: of the 5 new ones, Dec. 11's 08:24 Sweep Reversal short is found at the same minute
with its level (30m 07:30 H), extreme, T1 / T2 and SMT, but not its entry (theirs 26097, at our
08:23 close; ours the 08:22 gap's edge, 11 points higher). The other four are misses:

| setup | ours | theirs |
| --- | --- | --- |
| Dec. 11 SR long, AM A L | 08:49 (the first close back above) | 09:12 (slot "reclaimed") |
| Dec. 16 P&R short, AM A H | 09:20 (the 09:19 close back under) | 09:24 (close under the 09:20 swing low) |
| Dec. 16 SR long, "AM A L +5" | 09:54 (the 09:53 close back above) | 10:02 (close over the 09:54 swing high); at 09:55 still "needs close > 26209.25" |
| Dec. 17 short (label hidden) | none | 04:53, entry 27029 (fills on our 04:53 bar too) |

In the first three, Po43 lets the first close back past the level go by and decides 4-23
minutes later on the same sweep and extreme. No rule of ours explains it without losing
matched setups (all 16, `tests/replay`):

| variant | matched |
| --- | --- |
| current: P&R first of MSS / reclaim, SR reclaim, slot named by its deepest level | 9 + Dec. 11 08:24 but its entry |
| P&R: a close past the latest 1m swing (gives Dec. 16 09:24) | 7 |
| SR: a reclaim and a close past the latest swing (gives Dec. 16 10:02) | 8 |
| SR: a reclaim and an SMT since the sweep (30m+ SMT) | 9 (7) |
| SR: slot named by its first level ("AM A L +5" = the first of 6 swept) | 8 |
| SR / P&R: after the reclaim, wait for a bar with a new SMT (ours; theirs 09:12 and 09:24 sit on one) | 7 / 5 |
| SR: no reclaim on the bar that makes the extreme (Dec. 16 then 10:00, but in AM M, T1 PPD H, no gap) | 10, 2180 setups |
| the entry gap only up to the decision bar (no 2-bar look-ahead) / up to 1 bar after | 7 / 7 |
| current without the 15m swing levels | 9 + Dec. 11 08:24 but its entry, 2291 setups (2449 with) |

So the rules stay. Across the 16 screenshot setups on replayable days, 10 are reproduced at the
same minute (one with another entry); 2 misses are feed differences, 4 are Po43's own timing (3)
or a hidden type (1). On the same sweeps, ours can decide up to 23 minutes before Po43 does.

## Matrix v2 backtest (`python -m po3bt.cfd.matrix_report`, 2026-12-17)

**Exploratory**: the last 4 weeks hold the replay days the rules were fitted on and were scored
by the earlier runs. The grid was fixed before the run: setup (Purge & Revert with confirmation
first / MSS / reclaim; Sweep Reversal) x SMT at the sweep (any, 30M+, none) x extreme in the
A / M third x 90m order flow x entry (gap edge limit, market) x T1 / T2 plan or 2R = 192
candidates, pooled over the three indices (about 690 Purge & Revert and 2,250 Sweep Reversal
setups per index over 14 weeks). Reports in `runs/vantage/matrix/cost1x/` and `cost2x/`.

| | 1x cost | 2x cost |
| --- | --- | --- |
| Walk-forward OOS, pooled | 176 trades, -0.062 R | 142 trades, -0.163 R |
| Random baseline (final pick, training span) | 492 trades, -0.022 R | 879 trades, -0.082 R |
| Final pick | P&R, MSS, 30M+ SMT, A/M, market, 2R | Sweep Reversal, no SMT, A/M, market, plan |
| Last 4 weeks (not clean) | 155 trades, +0.069 R (p 0.26) | 510 trades, -0.113 R |
| Best p / Holm / BH | 0.15 / 1.00 / 1.00 | 0.10 / 1.00 / 1.00 |

- Purge & Revert with the MSS confirmation tops the training span (+0.06 to +0.10 R, 130-490
  trades), the only family near positive out of sample at 1x (+0.016 R, 164 trades), negative at
  2x. The MSS beats the "first" confirmation the replays favour: matching the screenshots and
  trading well are different questions.
- Sweep Reversal wins 22-33 % and loses out of sample in every reading (-0.09 to -0.18 R); its
  best training variant (30M+ SMT, order flow, gap entry, plan: +0.12 R, 244 trades) does not
  survive.
- The gap-edge limit entry does not beat market entries for Purge & Revert; the order-flow and
  A / M filters lift the training numbers only, as filters chosen on the same data do.
- 25 (1x) / 27 (2x) of the 192 candidates are positive on the training span; the best p is
  0.15 / 0.10, 1.00 after Holm and BH.
- A limit is only placed once the setup exists (from the decision, or from the gap's close when
  the gap forms later); a first run let gaps formed before the decision fill early, about 9 % of
  the gap-entry trades (fixed, numbers above are after the fix).

## Pre-registered clean test (written 2026-12-18, before any run on the new history)

The user added Vantage 1m bars of all three indices from 2020-09-28 (commit 70174a3). Checked:
2.2 M bars per index, no duplicates, the cash-open spike at 09:30 NY in every year including the
weeks where US and EU daylight saving differ, so the UTC conversion holds. No rule, filter or
parameter above has seen 2020-09-28 .. 2026-08-30. That span is scored ONCE, with the code as
committed in this commit's parent plus a scoring runner, for exactly these five candidates:

| # | candidate | from |
| --- | --- | --- |
| P1 | `checklist:no-filters -> 2R` | pattern report, "worth watching" 1 |
| P2 | `sweep:london+smt -> 2R` | pattern report, "worth watching" 2 |
| M1 | `purge mss smt:30m+ A/M market -> 2R` | Matrix v2, overall pick at 1x and Purge & Revert's pick |
| M2 | `sweep smt:none A/M edge -> 2R` | Matrix v2, Sweep Reversal's pick at 1x |
| M3 | `sweep smt:none A/M market -> plan` | Matrix v2, overall pick at 2x |

- Span: trades starting in [2020-09-28 00:00, 2026-08-31 00:00) UTC; the indicators warm up on
  the same bars (no data after the span is read). Pooled over NAS100ft, SP500ft and DJ30ft.
- Costs: 1.70 / 0.45 / 3.00 points round trip (1x) and double (2x), as before.
- Baseline: each candidate's setups with seeded random directions and the same stop / target
  distances (the reports' baseline), on the same span.
- **A candidate passes only if** at 1x its mean R > 0 with a one-sided p < 0.05 after Holm over
  these five, its mean R at 2x is > 0, and at 1x it beats its baseline's mean R.
- Reported as description only (no pass / fail): each year and each index.
- Dec. 9-17, 2026 is also unseen; it is kept for replays of the Dec. 14-17 screenshots.

### Result (run once, 2026-12-18; `python -m po3bt.cfd.holdout_report`, `runs/vantage/holdout/`)

**No candidate passes. All five lose at 1x cost over the six unseen years.**

| # | 1x: trades, mean R | 2x mean R | baseline | passed |
| --- | --- | --- | --- | --- |
| P1 checklist, no filters, 2R | 4,553, -0.025 R | -0.061 R | -0.004 R | no |
| P2 London sweep + SMT, 2R | 1,239, -0.102 R | -0.126 R | -0.108 R | no |
| M1 P&R, MSS, 30M+ SMT, A/M, market, 2R | 13,603, -0.058 R | -0.099 R | -0.074 R | no |
| M2 Sweep Reversal, A/M, gap entry, 2R | 15,066, -0.142 R | -0.180 R | -0.107 R | no |
| M3 Sweep Reversal, A/M, market, plan | 44,392, -0.131 R | -0.167 R | -0.135 R | no |

By year (1x, description): P1 -0.09 to +0.04 (positive only in 2024 and 2025), P2 -0.24 to
+0.03, M1 -0.12 to -0.00 (never positive), M2 / M3 -0.21 to -0.09 (never positive). Every index
is negative for every candidate. The 14-week results that chose them (+0.18 R, +0.39 R on the
4 weeks) were noise: on six years the same rules lose about what their costs and random
direction lose.

## What this says

The Liquidity Sweeper is built into ICT PO3 v28.3 (Projected Liquidity) as chart context; the
clean test above says its setups are not a signal on their own.

Nothing here is a validated trading pattern. 14 weeks is a short sample, and the holdout fell
in a different market (from their October highs NAS100 fell about 20 %, the S&P 500 and the Dow
11-13 %): no candidate is significant
after the correction for 48 tries, and none keeps its edge on the holdout.

Worth watching (forward test, paper or alerts, before any money):

1. The 90-minute checklist without the premium / order-flow filters, 2R target.
2. The London sweep + SMT in NY AM, 2R target.

The Matrix setups as the screenshots draw them show no edge on this data, in any variant: v2
reproduces 9 of the 11 replayable screenshot setups at the same minute, and out of sample it
loses (-0.06 R at 1x, -0.16 R at 2x) about as much as random directions with the same distances
lose on the training span (-0.02 / -0.08 R). The Sweeper itself (the levels, sweep and purge states) is
a faithful copy of the Po43 liquidity tables and is worth having on the chart as context.

What would make the next run worth more than this one:

- **More history.** Raise MT5 "Max. bars in chart" to Unlimited (Tools -> Options -> Charts),
  scroll the 1m charts back, and re-download: a year of 1m bars turns 14 weekly folds into 50.
- **Real spreads.** The 1.70 is one snapshot; MT5's tick history (bid / ask) gives the spread at
  each entry, which matters most for the tight intraday stops.
- **Keep the grid fixed.** Every new variant is another try for the Holm / BH correction; choose
  the variants before looking at the results, as above.
