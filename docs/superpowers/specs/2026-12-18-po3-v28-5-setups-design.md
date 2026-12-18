# ICT PO3 v28.5: the Purge & Revert / Sweep Reversal setups (design)

Status: approved by the user (2026-12-18), after the builder check and the user's answers.

## Intent and why

The user wants the two setups of the "Po43 · The Matrix Unlocked" indicator inside ICT PO3 as
options, with the rules validated in Python (`po3bt.cfd.matrix` v2). The replays
(`tests/replay`, Nov. 27 to Dec. 17) reproduce 10 of the 16 setups the screenshots draw on
replayable days at the same minute (one with another entry). Two misses are feed differences. In
three, Po43 decides 4-23 minutes after our first close back past the level, on the same sweep
and extreme, and one has its type hidden. No rule we tried explains the waits without losing
matched setups (research-notes, "The Dec. 11-17 replays"). The user: build with the current
rules. The six-year clean test found no edge, so the setups are drawn as information, not
signals.

## Goals

1. PO3 v28.5 draws the setups the Python engine finds, with the same rules, on every chart whose
   bar divides 30 minutes (the user: no timeframe limit; see Timeframes).
2. A parity check: hidden PX plots and a po3bt command that runs the Python engine on a
   TradingView export's own bars and compares the decisions and entries bar by bar.
3. The 5000-bar 1m chart keeps calculating on TradingView Basic (v28.4.7: ~0.17 ms / bar).

## Non-goals

Stop, T1 and T2 lines (the user: not needed); the SMT tag (PO3 has no correlated data, Ticker 2
was skipped); 15m swings as sweep levels (without them the replays still match 10 of 16, the
same ones, with 2291 setups instead of 2449); alerts beyond the setup events; Po43's later
confirmations (no rule found).

## Anti-goals

- Pine rules the Python engine lacks (then parity cannot check them).
- A slower PO3 when the setups are off.

## Constraints

- No local Pine compiler (edits blind; mechanical checks; the user compiles and profiles);
  back up v28.4.7; versioned reference copy `reference/ICT PO3 v28.5.txt`.
- Basic plan: 0.5 s budget class, 5000 bars, 500 labels / lines / boxes shared.
- Never a `request.*` with `ta.*` inside a conditional that runs on many bars (v28.4.1).
- Bot repo: commits carry only the git user; pushed (branch + main).

## Approaches (decided)

- **A (picked): port the validated engine as-is** with its own level book, reusing PO3's
  existing pieces; checked against Python via PX plots.
- B: reuse Projected Liquidity's store as the sweep book (cheaper; respected levels hidden and
  old levels kept, so not what was validated).
- C: Purge & Revert only.

## Design

### Timeframes

The rules run on the chart's own bars: a "1m close" becomes the chart bar's close, the swing
(n = 1), ATR(14) and the gap's +2 bars are in chart bars, and the decision time is the bar's
close. On 1m this is the validated engine; on other timeframes it is the same algorithm, checked
by parity but not against the screenshots (they are 1m / 30s charts).

The setups run where the bar length divides 30 minutes (seconds charts and 1, 2, 3, 5, 6, 10,
15, 30m): the 90m cycles (from 02:30) and the 30m candles then start and end on bar edges. On
45m, 1h and above they do not, so the setups are off there and the table says "Setups: charts up
to 30m". A 15m candle "closes beyond" on the close of the bar that ends at or after the candle's
end (2m, 6m and 10m bars do not end on every :15); on 15m and 30m every bar.

### Day levels per timeframe (PD / PPD / PW)

The level book's day levels come from the chart's own NY-day trackers (18:00 -> 17:00) when
its history can hold them, else from one daily and one weekly request (previous bars' high /
low, no `ta.*`, every bar while the setups are on). The cut: requests below 5m (a 5000-bar 1m
chart holds about 3.5 trading days; 3m about 10), trackers from 5m (about 17). In the replays PW
takes part in 6.5 % of the setups and PPD in 7.3 % (mostly as T2), so the 1m chart needs them.
The daily / weekly bars must close at 17:00 New York; the parity export shows the values used
(PX pd / ppd / pw high and low), and the Python check takes them from the export.

### Python side (the oracle)

- `SweeperCfg(swings: bool = True)`; `build_matrix_inputs(..., sweeper_cfg=SweeperCfg())`.
  The Pine engine corresponds to `swings=False`, SMT "none" (no correlates), default
  `MatrixCfg` (confirm first, swing n = 1, stop 0.2 ATR, gap +2 bars, 30-minute window).
- The sweeper and the engine take bars of any length that divides 30 minutes (today fixed to
  1m: `TF_S = 60` and the +60 of the decision, gap and failed-level times); the 15m purge close
  and the 30m candles follow the rule above. 1m results stay identical (the replays and the
  existing tests are the guard).
- Day levels can come from given values (the export's PX columns) instead of the trackers.
- `python -m po3bt.setup_parity FILE --tf <tf>`: runs `find_matrix_setups` on the export's bars
  and compares per bar the PX setup and entry columns; reports mismatches like
  liquidity_parity. It passes on zero mismatches but one documented class (below).

### The level book in Pine (the Sweeper's, without swings)

Per New York trading day (18:00 -> 17:00, PO3's existing roll `_sw_new_day`):
- Sessions Asia / London / NY AM / NY PM from Projected Liquidity's session windows (the same
  inputs), cycles LO A ... PM D, PD / PPD / PW (above), the last 3 finished 30m candles of the
  session (a candle that closes with its session is not offered), each with its ready time and
  lifetime as in `po3bt.indicator.sweeper`.
- Reuse: the session / cycle / 30m accumulators of Projected Liquidity and the table's day /
  week trackers run when either feature needs them; one extra store of the book's levels
  (price, side, kind, ready, expiry, swept bar, purged flag) feeds the engine.
- Sweep / purge per level as in the Sweeper (first bar beyond after ready; a 15m close beyond);
  checks run only when price passes the nearest untaken level (min / max triggers).

### The engine (po3bt.cfd.matrix v2 rules)

- Purge & Revert per 90m cycle (LO / AM / PM sessions) with a previous cycle on the same day:
  purge = first bar of the cycle beyond the previous cycle's high / low; confirmation before
  the cycle ends = the first of an MSS (a close beyond the last swing, n = 1, before the purge)
  and a reclaim (a close back inside after a close beyond); re-arms after a stop breach.
- Sweep Reversal per session block and side: one armed slot (the deepest level first-swept on
  the bar; failed levels and re-arms included), a close back inside emits; killed by a purge of
  the armed level or the block end; re-arms only after a filled setup is stopped.
- Lifecycle per setup: entry limit at the newest 3-bar gap of the side with its third bar in
  [sweep + 2, decision + 2], from max(gap time, decision); missed when no gap, the 30 minutes
  pass or T1 trades first; filled -> invalidated when the stop trades before T1 (stop = extreme
  +/- 0.2 x ATR(14)); a filled-and-stopped setup leaves a failed level (the stopping bar's
  extreme, until the block ends).
- The 2-bar look-ahead stays (without it the replays drop from 10 to 7 matches: Po43's entry
  gaps form after the decision). Pine therefore settles each setup 2 bars after its decision:
  the label and the "Setup" alert come at the decision, the entry and its status at the
  settling bar, which replays the 2 stored bars (fill, stop) as the engine does. One case
  cannot be on time: a fill and stop on decision + 1 that the final gap allows, re-arming a
  Sweep Reversal that decides again on decision + 1 or + 2; Pine emits that decision on the
  settling bar. setup_parity reports it as "late (settle)", not a mismatch.
- T1 internal only (the nearest untaken session / cycle / day level beyond the decision close,
  nearest day level only), for "missed: ran away".
- Tags: the cycle label, the 30m third holding the extreme ("High in A"), macro (the extreme in
  xx:45-xx:15 inside the cycles), the 90m order flow.

### Display

- A label at the extreme on each decision: "SHORT · Purge & Revert · AM M · 09:30", "High in A ·
  macro · flow ▼", "Entry ~ 26833.00" (from the settling bar), the status line ("waiting",
  "filled 09:32", "missed: no gap / ran away / no fill", "invalidated 09:40"); long green,
  short red; the newest N labels kept (input, default 10).
- The Liquidity Table gains Po43's setup rows on top when the setups are on: "Setup" (the last
  one), "Entry" (its status), "Prev cycle H / L", "Sweep (armed)" SSL and BSL ("SSL AM A L ·
  low 26482.00 · needs close > 26544.25" or "reclaimed").
- Inputs (group "🎯 Setups (Po43)"): Purge & Revert, Sweep Reversal (both off), max labels.
- Alerts: "Setup Long", "Setup Short" (any of the two, at the decision), "Setup Filled".

### Parity

PX plots behind "Parity export": `PX setup_pr` and `PX setup_sr` (+1 long / -1 short on the
decision bar, else 0: 7-8 % of decision bars carry both setups), `PX entry_pr` / `PX entry_sr`
(the limit on the decision bar, na when none), and the day levels used (`PX pd_h` ... `PX pw_l`).
The export for the check: both setups on, Engineered off, any timeframe that runs them.

## My calls (the user can correct them)

Both setups off by default; charts whose bar divides 30 minutes (off above, with a table note);
day levels by requests below 5m, trackers from 5m; the 2-bar look-ahead kept, Pine settling each
setup 2 bars after its decision (entry and "Filled" up to 2 bars after the label) with one
documented late case; two PX columns per setup type; labels at the extreme; the newest 10
labels; setup rows on top of the Liquidity Table (shown when the table is on); the Python engine
with swings off as the oracle.

## Left to the builder

Pine data structures, how the book shares the existing accumulators, label wording details,
the order of the per-bar steps (must follow `find_matrix_setups`), test layout for the Python
additions, how the Python engine takes the bar length (parameter or inferred).
