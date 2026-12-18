# ICT PO3: the Liquidity Sweeper inside Projected Liquidity

Status: approved by the user (2026-12-18), with "try to optimize at all".

## Intent and why

The user wants the Liquidity Sweeper (Matrix Escape's bundle indicator; the Po43 liquidity
table), validated in Python in `po3bt.indicator.sweeper`, as options in the indicator they
already run, ICT PO3 Streamlined (v28.2), instead of a new script. PO3 already has the base:
Projected Liquidity (session and previous Day / Week / Month highs and lows, kept until a wick
takes them, hidden when "respected" by the PO3 band grid, merged when two sources print the
same price) and Engineered Liquidity (1H / 4H / 1D swings). What it lacks is what the Sweeper
adds: the sweep states, NY AM / NY PM, the 90m-cycle and 30m sources, "nearest only" for the
daily and weekly levels, and the liquidity table.

## Goals

1. PO3 v28.3: the options below, each off or at a safe default, at about v28.2's calculation
   cost when the new sources are off.
2. The same behavior first in the Python port (`po3bt.indicator.liquidity`, a bar-by-bar port of
   PO3's liquidity), with tests, and its table checked against the Po43 tables (`tests/replay`).
3. A parity check: hidden PX plots in PO3 and a po3bt command that compares a TradingView
   export with the port run on the export's own bars.

## Non-goals

The Ticker 2 / correlated-market mark (the user: skip it); the Purge & Revert / Sweep Reversal
setups; HTF FVG / BPR and the SMR rename; changes to TMU or ICT SMT Cycles; Engineered
Liquidity's sources.

## Anti-goals

- A slower PO3 for users who leave the new options off (the web app already hits TradingView's
  time limit).
- Respected levels coming back (the user: hidden, deleted, not needed).
- Pine changes the port does not have (then parity cannot check them).

## Constraints

- No local Pine compiler: every Pine edit is unverified until the user compiles it. Keep edits
  syntax-conservative (patterns already in the file), back up first (`C:\tmp\ICT PO3 v28.2
  backup.txt`), keep the header changelog style, add `reference/ICT PO3 v28.3.txt` in the bot
  repo (a new versioned file; older ones stay for the port's line references).
- One PO3 budget for everything: 500 lines, 500 labels, 500 boxes, 9 data requests in use
  (metals reference, spot, EL 1H / 4H / 1D, W / M / Y opens, the session OH/OL lower-TF
  request); no new `request.*` call (every new source comes from chart bars).
- Bot repo: commits carry only the git user; finished work is pushed (branch + main).

## Approaches (decided in the conversation)

- A. Upgrade TMU's session / day levels and put Ticker 2 into ICT SMT Cycles: cheapest, no
  duplicates.
- B. Everything into PO3, Ticker 2 included.
- C. **PO3 only, no Ticker 2 (picked by the user)**: builds on PO3's own liquidity code; the
  correlated mark is dropped.

## Design

### Sources (group "Projected Liquidity")

- Asia: default 18:00 -> 02:30 NY (was 19:00; the replays put Asia's low at 18:57 on Dec. 3).
- London: 02:30 -> 07:00 (unchanged).
- NY AM: the old "NY" row renamed, default 07:00 -> 11:30 (was 07:00 -> 16:00).
- NY PM: new row, default 11:30 -> 16:00.
- Prev. Day / Week / Month: unchanged sources (the exchange's periods).
- 90m cycles (new, off by default): LO A, LO M, LO D, AM A, AM M, AM D, PM A, PM M, PM D from
  02:30 NY, each offered at its end like a session ("LO A High").
- 30m candles (new, off by default): each finished 30m candle's high and low, offered at its
  close; it leaves when 3 newer candles have finished or its session (above) ends, swept or not
  (a new end reason, "expired"), and never takes one of the swept slots below.
- Every new source goes through the existing add path: respected -> dropped, same price ->
  tagged, cap per source.

### Sweep states (new option "Sweep states", default on; off = v28.2 behavior)

- Untapped: as now (solid = outside every band, dashed = in a band short of its mid).
- Just Swept: the first wick beyond moves the level from its store to a "swept" store of its
  side; the line turns dotted and the label gets " · Just Swept". The existing "Liquidity Taken
  (High / Low)" alerts fire here, as they do now.
- Purged: a close beyond on the purge timeframe (15m: the close of the last chart bar of each
  15-minute bucket; on charts of 15m and above, the chart bar's close) deletes it; new alerts
  "Liquidity Purged (High / Low)".
- Swept levels leave at the end of the trading day they were swept on (the New York trading
  day, 18:00 -> 17:00, on every symbol), and each swept store keeps the newest few per side
  (input, default 6).
- Engineered levels get the same states, in their own swept stores (their own cap), so they
  never push a Projected level out.

### Nearest only (new option, default on)

For the Day, Week and Month sources: of the untapped levels whose first source is that period,
only the nearest high above price and the nearest low below are drawn; the others stay stored
(drawn again when the nearer one is swept). Session, cycle and 30m levels are unaffected.

### Liquidity table (new option, default off; position input)

Po43's LIQUIDITY rows for the current New York trading day (18:00 -> 17:00 on every symbol):
PD, PPD, PW, Asia, London, NY AM, NY PM, and the 90m cycles when that source is on; columns High
and Low, each with "✓ hh:mm" (NY) once a wick took it. The table keeps its own rows (its own
day / week accumulators on that clock, and each row's first trade beyond from the day's open),
so it shows PPD L and PW L "taken 18:00" like Po43 and does not depend on the line stores.
Updated on the last bar only. (PO3's Prev. Day / Week / Month line sources stay on the
exchange's periods; on the user's CFD and futures charts the two days are the same.)

### Cost

- The per-bar check stays `array.min` / `array.max` of the untapped stores only (swept levels
  sit in their own stores, so they do not trigger the loop every bar).
- Purge checks run only on purge-timeframe closes, over the small swept stores.
- New accumulators (NY PM, cycles, 30m) only when their option is on; the table on the last bar
  only; no new data requests.

### Optimization (added at approval: "try to optimize at all")

The new code as above, plus three cuts in existing PO3 code, each keeping its output:

1. The three Engineered Liquidity requests run inside `if` blocks of their enabled TFs (Pine v6
   dynamic requests, the pattern ICT SMT Cycles v29.3 already uses), so a disabled TF or a
   disabled feature loads no HTF series.
2. W.O. / M.O. / Y.O.: when the opens come from the chart's own symbol (not the metals
   reference), they are the open of the first chart bar of the week / month / year
   (`timeframe.change`, the anchors v28.2 already uses), with no request; the three requests stay
   only for the reference symbol.
3. Session OH/OL: the lower-timeframe request runs only on charts whose timeframe does not
   divide 30 minutes; on the others the chart's own bars already give the exact session opens.

The user runs the Pine Profiler on v28.2 and v28.3 (the same chart, the same bars) to confirm.

### Python port first (`po3bt.indicator.liquidity`)

- `LiquidityCfg` gains the inputs above at their Pine defaults (sessions, `states`,
  `purge_tf_s = 900`, `cycles`, `candles_30m` (0 = off, 3 when on), `nearest_only`,
  `swept_cap`); new events `swept`, `purged`, `expired`.
- A per-bar frame for parity: the nearest untapped projected high and low, the number of swept
  levels per side, purges on the bar.
- A table function like the Sweeper's `liquidity_table`, checked in `tests/replay` against the
  Po43 tables (the same expectations and tolerances as the Sweeper).

### Parity

PX plots in PO3 v28.3 (hidden, behind the existing "Parity export" input), Projected
Liquidity only: `PX liq_hi`, `PX liq_lo` (the nearest untapped projected high / low),
`PX liq_swept_hi`, `PX liq_swept_lo` (the projected swept counts). A po3bt command reads a
TradingView "Export chart data" CSV and runs the port on the export's own OHLC bars, with the
dealing range from the export's `PX dr_low` / `PX dr_range` (no other data needed), then counts
the bars that differ. The user exports a 1m chart of a Vantage index CFD with Engineered
Liquidity off (its 1D swings come from history beyond the export, which the port cannot see);
the first bars (warm-up) are skipped. The port gets its own session constant (the backtester's
`DEFAULT_SESSIONS` stays as it is).

## Decided in the conversation

PO3, not TMU / SMT; no Ticker 2; respected levels stay hidden; Python first, then Pine; options.

## My calls (the user can correct them)

New defaults Asia 18:00 and NY AM 07:00 -> 11:30 (changes the chart for unedited settings);
cycles, 30m candles and the table off by default; states and nearest only on; swept levels
dropped at their day's end and capped at 6 per side; the table lists every row (respected or
not), since it is the day's map rather than a magnet list; Engineered levels share the states
in their own swept stores; swept 30m levels still expire at their 30m lifetime; the table and
the swept day end use the New York trading day on every symbol; parity covers Projected
Liquidity only, exported with Engineered off.

## Left to the builder

Input layout inside the group, label wording beyond " · Just Swept", the PX encoding details,
how the port mirrors Pine's line order, test layout.
