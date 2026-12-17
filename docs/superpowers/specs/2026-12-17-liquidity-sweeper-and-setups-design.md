# Liquidity Sweeper and the 90-minute setups, validated in Python first

Status: approved by the user (2026-12-17). Phase 1 is designed here in full; phases 2
and 3 are outlined and get their own designs.

## Intent and why

The user trades a Matrix Escape protocol (economic calendar, intermarket, delivery profile, HTF
order flow, DOL / POI, time of interest, SMT of at least a 3-minute cycle, CSD, entry at ranges /
PD arrays, stop beyond the previous accumulation / distribution, target at the range + PXH / PXL)
with our ICT PO3, TMU and ICT SMT Cycles indicators. Matrix Escape sells four indicators; ours
mirror three of them. Missing: the **Liquidity Sweeper** (session, daily and weekly highs and
lows marked untapped / just swept / purged, with a correlated-market check) and the setup engine
the user has seen on a private indicator ("Po43 · The Matrix Unlocked": **Purge & Revert** and
**Sweep Reversal** setups with SMT, entry, invalidation and two targets, tracked until filled,
missed or hit).

The user wants every pattern understood, tested and validated against real data before it
becomes an indicator: Python first (po3bt), Pine only for what passes.

The source material (local, git-ignored): `data/screenshots/matrix-unlocked/` with 30
screenshots, `CATALOGUE.md` (every drawing, what it is, validated or not) and `PROTOCOL.md` (the
protocol, the traders' notes, the HTF order-flow definitions).

## Goals

1. A Liquidity Sweeper model (po3bt) whose levels and "taken" times reproduce the Po43 liquidity
   tables on the replay days.
2. Setup engine v2 (po3bt.cfd.matrix) that finds the screenshot setups at the same minute
   (within 2 minutes), with the same direction, extreme and T1 source.
3. The screenshot replays as automatic tests, so every rule stays checked.
4. A fresh honest backtest of both setups (walk-forward, locked holdout, random baseline,
   Holm / BH) with a grid fixed before the run.

## Non-goals

The market-state, PPI and news panels; the purple / cyan circles (volume, per the user); SMT on
20s / 1m / 6m / 60m cycles; automated trading; order blocks.

## Anti-goals

- Tuning rules on the 14 weeks of data until a backtest looks good. Rules come from the
  screenshots and the protocol; the grid is fixed before the run; the holdout is scored once.
- Pine work before the Python version passes its replay tests.
- Calling a pattern validated when it only matched by eye.

## Constraints and facts

- Data: `data/vantage/` 1m bars of NAS100ft, SP500ft and DJ30ft, Aug. 31 to Dec. 8, 2026, in
  UTC (migrated from the MT5 server clock). Each index is traded against the other two.
- The screenshots are on CME micros (MNQ, MGC) and IC Markets CFDs. Our prices differ by a
  per-day offset (NAS100ft about MNQ - 1.5; DJ30ft about IC Dow + 48); times are comparable.
- Replay days we have data for: NQ Nov. 27, Dec. 3, Dec. 8; Dow Dec. 8 (screenshots 08, 09 / 16,
  12, 13, 17). Gold screenshots have no data (no gold in the cache).
- Rules validated on those days (CATALOGUE.md, "Replay"): sessions Asia 18:00-02:30, London
  02:30-07:00, NY AM 07:00-11:30 (NY PM 11:30-16:00 assumed); 90m cycles from 02:30; PD = the
  previous 18:00-17:00 trading day, PPD the one before, PW the previous week; a level is taken by
  the first bar after its window that trades beyond it; label times are bar closes; "High / Low
  in A / M / D" = the 30-minute phase inside the 90m cycle where the extreme printed; "macro" =
  the extreme inside xx:45-xx:15; P&R T1 = the nearest untaken liquidity in the trade's direction;
  Sweep Reversal can sweep any recent untaken level; entries are limits at the reclaim gap;
  invalidation = the extreme plus a small buffer; MSS = a close beyond the last swing (n = 1
  fits best) or, for some setups, a close back inside the purged level.
- Repo style: lines <= 100, AAA tests with sentence names, frozen dataclasses, Pine line refs in
  docstrings; commits carry only the git user (no Claude attribution); finished work is pushed.

## Approaches

- **A. Python first, then Pine (picked by the user).** Build each piece in po3bt, prove it
  against the replay days and the data, backtest it, then port what passes. Slower to see on a
  chart; every rule is checked.
- B. Pine first: fastest to look at, nothing tested, and TradingView's calculation limits again.
- C. Only extend the three existing indicators: no new scripts, but heavier per-script budgets and
  the setup engine does not fit any of them.

## Phase 1 design

### 1. Liquidity Sweeper model: `po3bt.indicator.sweeper` (new)

Levels, each with a name ("Asia H", "PD L", "LO M H", "30m 05:00 H", "Swing 15 L"), side, price,
the bar that printed it and the time its window ended:

- Sessions: Asia, London, NY AM, NY PM with the times above (parameters).
- Trading days: PD, PPD, PW (18:00 NY day boundary; Sunday 18:00 starts the week).
- Today's finished 90m cycles: LO A / M / D, AM A / M / D, PM A / M / D.
- The last N finished 30m candles of the session (N = 6 by default).
- 15m swing highs / lows (n = 1) of the session.

Per level and bar: taken (time of the first bar beyond after the window ended) and a state:

- Untapped: nothing has traded beyond it.
- Just Swept: traded beyond, but no 15m candle has closed beyond it.
- Purged: a 15m candle closed beyond it.

(My defaults; the user will check them by eye on the Pine version.) A level stays in the book
until purged or until it is older than its type's lifetime (a session's levels for the day, PD /
PPD for the day, PW for the week). "Nearest only": for PD, PPD and PW the nearest untapped high
above and low below are the ones shown and used as targets.

Correlated-market check: the same levels on each correlate (same windows). For a level pair,
the chart swept it and a correlate did not -> a possible SMT; only the correlate swept it ->
the reverse case (the spec's "only Ticker 2 sweeps a level"). Inverted correlates read the
opposite side, as in the SMT engine.

Outputs: a per-bar liquidity table (the Po43 LIQUIDITY rows: high / low with taken times), the
levels with their states, and events (formed, just swept, purged, SMT) for the setup engine and
later for alerts.

### 2. Setup engine v2: `po3bt.cfd.matrix` (rework)

- **Purge & Revert**: unchanged trigger (a London / NY AM / NY PM 90m cycle takes the previous
  cycle's high or low). Confirmation before the cycle ends: the first of an MSS (a close beyond
  the last swing before the purge, swing n = 1) and a close back inside the purged level. Options:
  n, MSS only, reclaim only, the protocol's CSD (a close through the open of the candle run into
  the extreme).
- **Sweep Reversal**: any level of the Sweeper book, or a failed level (below), is swept (traded
  beyond by >= 1 tick; the depth in ticks is recorded, "+5"). The sweep then stays **armed** until
  a 1m close comes back inside (the setup: "reclaimed"), the level is purged, or the session ends
  (the screenshots keep sweeps armed 30+ minutes: "needs close > 26544.25").
- **Repeats**: one setup per level and side per arming; after a setup is invalidated the level can
  be armed again by a new sweep (the screenshots show two Sweep Reversals on AM A L, +9 and +5).
- **Failed levels**: the extreme of the move that invalidated a setup becomes a sweep level of the
  engine ("Failed high / low"): the Dow's "BSL Failed high 50604.70" is the high that stopped the
  09:30 short (our 09:33 high 50604.45 after the offset), the "Failed low" the low that stopped the
  08:52 long. Kept inside the engine, so the Sweeper stays independent of it.
- Both: SMT at the sweep (within 10 bars; groups "any", "30m+", "none"), the 30m-phase tag (fix
  of the current 90m-phase tag), the macro tag, the 90m order-flow tag.
- Targets: T1 = the nearest untaken **session, 90m-cycle, PD, PPD or PW** level beyond the entry
  in the trade's direction, T2 = the next one. 30m candles, 15m swings and failed levels trigger
  sweeps but are never targets: every T1 / T2 / "Next liquidity" in the screenshots is a session,
  cycle or PD / PW level, and a 30m low often sits between the entry and their T1.
- Entry: a limit at the gap the reclaim / confirmation leaves (the FVG formed from the sweep to
  the decision plus 2 bars): its near edge or its middle (option; default near edge). Not filled
  within the entry window (default 30 minutes) or T1 reached first -> missed ("run away").
  Market entry stays as an option.
- Stop: the extreme plus a buffer of f x ATR(14) on 1m (f fitted on the replay setups; the
  screenshots show 1.5 to 7 points).
- Management: the indicator's plan (half at T1, the stop of the rest to the entry, the rest at T2)
  and a fixed 2R, as today.

### 3. Replay tests

`tests/replay/`: the replay days as fixtures (slices of `data/vantage/` copied into
`tests/fixtures/replay/`, a few hundred KB) and the Po43 values as expectations:

- Liquidity tables: every value of the screenshots' tables equals ours plus the day's offset
  within a tolerance (offset fitted per day from the median difference; tolerance 4 points NQ,
  2 points Dow after the offset), taken times within 1 minute.
- Setups: NQ Nov. 27 SELL P&R LO M (purge 04:07, MSS 04:20, T1 LO A L); NQ Dec. 3 SHORT SR LO D
  05:31; NQ Dec. 8 LONG ~07:10 (T1 LO M H), SHORT SR LO D 06:19, LONG SR AM M 09:16, LONG P&R AM M
  09:34 (missed), SHORT P&R AM M ~09:56, LONG ~11:09; Dow Dec. 8 LONG P&R 08:52, LONG SR 09:01,
  SHORT P&R 09:30: found within 2 minutes, same direction, extreme and T1 source.
- Extra setups: the engine's setups on the replay days that the screenshots do not show are
  listed in the test report, with a bound per session, so an engine that fires on every wick
  fails; they are not asserted one by one (the screenshots do not show every setup).
- Entries / stops where the screenshot gives them: within the offset plus 1 tick (entries on
  their 30s / 5s charts may differ; those are reported, not asserted).

### 4. Backtest

`python -m po3bt.cfd.matrix_report` rerun with engine v2. The replay days (inside the current 4-week
holdout) are used to fit rules, and that holdout has already been scored by earlier runs, so it is
no longer a clean test: the new holdout must be data no rule has seen (see the open question to the
user; until then the result is labelled exploratory). The grid is written into the report before the
run: setup (P&R, SR) x SMT (any, 30m+, none) x confirmation (first-of, MSS, reclaim) for P&R x phase
filter (any, A / M) x order flow (off, on) x entry (gap edge, market) x management (plan, 2R). Costs
1x and 2x. Pooled over the three indices; per-setup-type picks exploratory. The research notes
record the result whatever it is.

## Phase 2 (own design later): HTF order flow and HTF gaps

- HTF IOF state per timeframe from (a) the PO3 range steps ("RH > RL": the range high becomes
  the next range's low and holds), (b) PD-array flow (premium arrays closed through and held,
  discount arrays created and held: the FVG port's events), (c) PXH / PXL displacement and hold.
- HTF FVG / iFVG / BPR (90m, 4h, D, W, M) on the 1m / 5m bars; the CE-respect rule ("rejects
  from a daily gap without closing above 50 %").
- Used as bias filters for the setups and backtested; needs longer history (an MT5 export of
  D1 / H4 / H1 / M5).

## Phase 3 (own design later): Pine

- A new "Liquidity Sweeper" indicator and a new setup-engine indicator (each its own TradingView
  calculation budget), mirroring the tested Python modules.
- ICT PO3: HTF FVG / BPR; the "SMR" feature renamed "BPR" with an "only at PO3 levels" option.

## Decided in the conversation

Python first, then Pine. Skip the circles, the 20s / 1m / 6m / 60m SMT cycles and the news /
market-state panels. A BPR is two overlapping opposing gaps (our PO3 "SMR" is one at a PO3
level); SMR = smart money reversal (the reversal event), which a BPR can confirm.

## My calls (the user can correct them)

Sweep-state definitions and lifetimes; "nearest only" = one high and one low per PD / PPD / PW; NY
PM 11:30-16:00; the 30m candle count N = 6; 15m swings n = 1; the first-of confirmation; default
entry at the gap's near edge and a 30-minute entry window; the stop buffer as an ATR fraction fitted
on the replays; targets only from sessions / cycles / PD / PPD / PW; sweeps armed until reclaimed,
purged or the session ends; failed levels as sweep levels.

## Open question to the user

Data for a clean test: an MT5 export with "Max. bars in chart" set to Unlimited (1m as far back
as Vantage has it, and Dec. 9 onward). Older, unseen months become the locked holdout; the
Dec. 14-17 screenshots become extra replay days. Without it, the backtest is exploratory and the
only clean test is forward (days after the approval, scored once).

## Left to the builder

Module boundaries inside po3bt, performance, fixture extraction, how the replay tolerances and
offsets are computed, test layout.
