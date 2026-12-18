# ICT PO3 v28.3: Liquidity Sweeper in Projected Liquidity — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Sweeper's sources, sweep states, nearest-only and table as options of ICT PO3's
Projected Liquidity, first in the Python port, then in Pine v28.3, checked by a parity command,
plus three cost cuts in PO3.

**Architecture:** `po3bt.indicator.liquidity` (the bar-by-bar port of PO3's liquidity) gains
the new sources, the swept stores and a per-bar parity frame; a parity command compares a
TradingView export with it on the export's own bars. The Pine changes mirror the port line for
line; the table mirrors `po3bt.indicator.sweeper.liquidity_table` (already replayed against
Po43). The user compiles, profiles and exports; we compare.

**Tech Stack:** Python 3.12 / numpy / pandas / pytest (WSL venv); Pine Script v6.

**Spec:** `docs/superpowers/specs/2026-12-18-po3-liquidity-sweeper-design.md`

## Global Constraints

- Python first: no Pine behavior the port lacks (except drawing and the table, whose rules are
  `visible_levels` and `sweeper.liquidity_table`).
- New sources come from chart bars only: no new `request.*` call in PO3.
- Defaults: Asia 18:00 -> 02:30, London 02:30 -> 07:00, NY AM 07:00 -> 11:30, NY PM 11:30 ->
  16:00 (NY time); Sweep states on; Nearest only on; 90m cycles off; 30m candles off (3 when
  on); table off; swept cap 6 per side and kind; purge timeframe 15m.
- Respected levels (level_class 0) stay dropped everywhere except the table rows.
- Pine: back up `ICT PO3.txt` to `C:\tmp\ICT PO3 v28.2 backup.txt` before the first edit; title
  "ICT PO3 Streamlined v28.3"; changelog block in the header in the file's style; copy to the
  bot repo as `reference/ICT PO3 v28.3.txt` and list it in `reference/README.md`.
- Pine edits stay syntax-conservative: only constructs already used in the file (arrays of
  float / int / line / label / string, `timeframe.change`, `table.new`, `alertcondition`,
  `request.security` inside `if` as in ICT SMT Cycles v29.3).
- Python: lines <= 100, AAA tests with sentence names, frozen dataclasses; tests run in WSL:
  `bash /c/tmp/pine_tools/wt.sh <paths>` (written `pytest <paths>` below).
- Bot repo commits carry only the git user; push `ict-engine-merge` and fast-forward `main`.

## Review Focus

1. A level swept and purged by the same bar (the wick and the 15m close beyond on the bar that
   ends the bucket): "swept" then "purged" on that bar. Test in Task 2.
2. A session level tagged by a 30m candle at the same price keeps the session's lifetime (the
   first source decides). Test in Task 1.
3. Charts of 15m and above: every bar close is a purge check. Test in Task 2.
4. The weekend gap: swept levels of Friday leave at Friday's 17:00 end, not at Sunday's first
   bar after the gap's day change. Test in Task 2.
5. The DST switch: NY PM, cycles and 30m windows follow New York time. Test in Task 1.

---

### Task 1: Port — sessions, 90m cycles, 30m candles

**Files:**
- Modify: `src/po3bt/indicator/liquidity.py`
- Test: `tests/indicator/test_liquidity.py`

**Interfaces:**
- Produces:
  - `PO3_SESSIONS = (("Asia", 1080, 150), ("London", 150, 420), ("NY AM", 420, 690),
    ("NY PM", 690, 960))`; `LiquidityCfg.sessions` defaults to it (the backtester's
    `DEFAULT_SESSIONS` is untouched).
  - `LiquidityCfg` new fields: `cycles: bool = False`, `candles_30m: int = 0` (0 = off; the
    Pine input's "on" value is 3).
  - Cycle levels: source `"LO A"` ... `"PM D"` (the nine 90m windows from 02:30 NY), offered on
    the first bar after the window like a session; `Level.name` "LO A High".
  - 30m levels: source `"30m"`, `period_ts` = the candle's open; offered on the first bar after
    the candle; leave (new event `"expired"`, `end="expired"`) on the first bar at or after
    the close of the 3rd newer candle, or at the end of the session (PO3_SESSIONS) the candle
    belongs to, whichever is first, in any state.
  - `EVENTS` gains `"expired"` (and Task 2's `"swept"`, `"purged"`).
- Counting: `cycles` adds 1 to the projected cap's source count, `candles_30m > 0` adds 1.

- [ ] **Step 1: Write the failing tests** (helpers of the file: `frame`, `run`, `picked`):
  `test_the_default_sessions_are_asia_from_18_00_and_ny_am_and_pm` (an 18:10 high is Asia's;
  NY AM is offered on the 11:30 bar, NY PM on the 16:00 bar);
  `test_a_90m_cycle_is_offered_after_its_window` (LO M's high on the 05:30 bar, name
  "LO M High"); `test_cycles_and_30m_are_off_by_default`;
  `test_a_30m_candle_expires_after_three_newer_candles`;
  `test_a_30m_candle_expires_at_its_sessions_end` (06:30 candle -> expired on the 07:00 bar);
  `test_a_session_level_tagged_by_a_30m_candle_keeps_its_lifetime` (Review Focus 2);
  `test_cycle_windows_follow_new_york_time_across_the_dst_switch` (Review Focus 5).
- [ ] **Step 2:** `pytest tests/indicator/test_liquidity.py` -> the new tests fail.
- [ ] **Step 3: Implement** with the existing `_Session` for cycles (nine windows) and a
  `_Candles30` tracker (current candle extremes; a deque of live 30m level ids with their
  expiry ts). Update the module docstring to "v28.3".
- [ ] **Step 4:** `pytest tests/indicator/test_liquidity.py` -> all pass (the old tests that
  relied on the old Asia / NY defaults pass `sessions=` explicitly or are updated to the new
  windows; note each in the commit message).
- [ ] **Step 5: Commit** `"Port PO3 v28.3 liquidity sources: NY AM / PM, 90m cycles, 30m"`; push.

### Task 2: Port — sweep states, purge, day end, nearest only, parity frame

**Files:**
- Modify: `src/po3bt/indicator/liquidity.py`
- Test: `tests/indicator/test_liquidity.py`

**Interfaces:**
- Produces:
  - `LiquidityCfg`: `states: bool = True`, `purge_tf_s: int = 900`, `swept_cap: int = 6`,
    `nearest_only: bool = True`.
  - `Level.state: str = "untapped"` (`"swept"` in a swept store).
  - With `states`: the first wick beyond -> event `"swept"` (the level moves to the swept store
    of its kind and side, newest first; past `swept_cap` the oldest non-30m swept level leaves
    with `"capped"`; 30m levels never count toward the cap). A purge check runs on the close of
    every chart bar that ends a `purge_tf_s` bucket (`(ts + tf_secs) % purge_tf_s == 0`), or on
    every bar when `tf_secs >= purge_tf_s`: a swept high whose bar close is above it (a low:
    below) -> `"purged"` (`end="purged"`). A swept level leaves with `"expired"` on the first
    bar of a later New York trading day (`trading_date(ts, crypto=False)` changes; crypto
    too). Without `states`: the old `"taken"` behavior, unchanged.
  - `visible_levels(levels: Sequence[Level], close: float) -> list[Level]`: the untapped levels
    drawn by Pine: every level whose source is not D / W / M, plus, per period source, only the
    nearest high above `close` and the nearest low below it.
  - `parity_frame(bars: pd.DataFrame, tf_secs: int, kind: str, dr_low: Sequence[float],
    dr_range: Sequence[float], mintick: float = 0.01, cfg: LiquidityCfg = DEFAULT_CFG)
    -> pd.DataFrame` with columns `ts, liq_hi, liq_lo, liq_swept_hi, liq_swept_lo` per bar:
    the nearest untapped projected high above the close / low below it (NaN none) and the number
    of projected swept highs / lows, after the bar.

- [ ] **Step 1: Write the failing tests**: `test_a_wick_beyond_sweeps_and_a_15m_close_purges`,
  `test_a_close_beyond_mid_bucket_does_not_purge`,
  `test_a_level_swept_and_purged_by_the_same_bar_gets_both_events` (Review Focus 1),
  `test_on_charts_of_15m_and_above_every_close_is_a_purge_check` (Review Focus 3),
  `test_swept_levels_expire_at_the_trading_days_end` and
  `test_fridays_swept_levels_expire_before_sundays_first_bar` (Review Focus 4),
  `test_past_the_swept_cap_the_oldest_swept_level_leaves`,
  `test_states_off_keep_the_old_taken_behavior`,
  `test_nearest_only_draws_one_period_level_per_side`,
  `test_the_parity_frame_reports_the_nearest_untapped_levels_and_swept_counts`.
- [ ] **Step 2:** `pytest tests/indicator/test_liquidity.py` -> the new tests fail.
- [ ] **Step 3: Implement**: swept stores keyed like `_stores`; `_sweep` moves instead of
  deleting when `cfg.states`; `_purge(ts, close)` after `_sweep`; the day-end check at the top
  of `update` (the trading date changed since the previous bar). `update` gains `close`;
  `liquidity_events` passes it.
- [ ] **Step 4:** `pytest tests/indicator/test_liquidity.py tests/replay` -> pass.
- [ ] **Step 5: Commit** `"Port PO3 v28.3 sweep states, nearest only and the parity frame"`; push.

### Task 3: The liquidity parity command

**Files:**
- Modify: `src/po3bt/parity.py` (the reader takes the required PX columns)
- Create: `src/po3bt/liquidity_parity.py`, `tests/test_liquidity_parity.py`
- Modify: `docs/parity.md` (how to export: 1m Vantage index CFD, PO3 v28.3, Parity export on,
  Engineered Liquidity off)

**Interfaces:**
- Consumes: `parity_frame` (Task 2); `read_tv_export`.
- Produces:
  - `read_tv_export(path: Path, columns: Sequence[str] = PX_COLUMNS)`; the error hint names the
    missing columns only.
  - `LIQ_PX = ("PX dr_low", "PX dr_range", "PX liq_hi", "PX liq_lo", "PX liq_swept_hi",
    "PX liq_swept_lo")`.
  - `compare_liquidity(tv: pd.DataFrame, port: pd.DataFrame, tick: float, skip: int)
    -> dict` (bars compared, mismatches per column, the first 10 mismatching bars).
  - CLI `python -m po3bt.liquidity_parity FILE --tf 1m [--kind index] [--tick 0.01]
    [--skip 1440]`: runs the port on the export's bars with the export's dealing range, prints
    the report, exit 1 on any mismatch.

- [ ] **Step 1: Write the failing tests** with a synthetic export CSV written to `tmp_path`
  (the port's own frame turned into PX columns): `test_an_export_that_matches_the_port_has_no_mismatch`,
  `test_a_changed_level_is_reported_with_its_bar`, `test_the_warm_up_bars_are_skipped`,
  `test_an_export_without_the_liquidity_plots_is_rejected`,
  `test_the_smt_reader_still_requires_its_columns` (the old reader behavior).
- [ ] **Step 2:** `pytest tests/test_liquidity_parity.py tests/test_parity.py` -> new tests fail.
- [ ] **Step 3: Implement**; NaN equals NaN; prices equal within half a tick.
- [ ] **Step 4:** the same command -> pass.
- [ ] **Step 5: Commit** `"Compare PO3's liquidity plots with the port"`; push.

### Task 4: Pine v28.3 — sources, states, nearest only, alerts, PX plots

**Files:**
- Modify: `C:\Users\aleksandarnikolaev\IdeaProjects\paysafe-psp-card-core-authorizations\ICT PO3.txt`
  (untracked) after the backup; then `reference/ICT PO3 v28.3.txt`, `reference/README.md`.

**Interfaces:**
- Consumes: the port's rules (Tasks 1-2) as the source of truth.
- Produces (inputs, group "Projected Liquidity"): Asia default 18:00; the "NY" row titled
  "NY AM", default end 11:30; new "NY PM" row (11:30 -> 16:00, own color); "90m Cycles" bool
  (false); "30m Candles" bool (false); "Sweep States" bool (true); "Swept: keep per side" int
  (6, 1..20); "Nearest Only (D / W / M)" bool (true). Alerts: "Liquidity Taken (High / Low)"
  kept (now the sweep), new "Liquidity Purged (High)" / "(Low)". PX plots: `PX liq_hi`,
  `PX liq_lo`, `PX liq_swept_hi`, `PX liq_swept_lo` behind `i_parity`.

- [ ] **Step 1:** Back up; bump the title; add the v28.3 changelog block (what changed, the
  new defaults, the three optimizations of Task 6 once done).
- [ ] **Step 2: Sources**: NY PM accumulator like the existing three; a cycle accumulator
  keyed by `(ny_mins - 150) / 90` inside 02:30-16:00, offered at each change; a 30m
  accumulator keyed by `ny_mins / 30`, offered at each change, its levels tracked in a
  `var int[]` of expiry times parallel to the store (expire on the first bar at or after it).
  All through `f_pl_add` (source tags "LO A" ... "PM D", "30m").
- [ ] **Step 3: States**: per kind and side a swept store (price, line, label, text, and for
  Engineered tags / rank); `f_pl_maint` / `f_el_maint` move a wicked level there (line style
  dotted, label text + " · Just Swept") instead of deleting it when Sweep States is on; a
  purge pass over the swept stores only on purge closes (chart TF < 15m: the bar whose
  `time_close % 900000 == 0`; else every bar); the day-end pass when the New York trading day
  changes on every symbol (the day of `time + 7 h` in New York, i.e. 17:00 NY rolls, the port's
  `trading_date(ts, crypto=False)`); caps as in the port.
- [ ] **Step 4: Nearest only**: in the existing last-bar re-anchor loop, make D / W / M lines
  and labels transparent except the nearest above / below the close (`visible_levels`).
- [ ] **Step 5: Alerts and PX plots** as listed.
- [ ] **Step 6: Self-check without a compiler**: every new identifier declared before use,
  every `var` typed, no new language feature, brackets / indentation consistent (a script that
  diffs v28.2 and v28.3 and lists the changed blocks for the review); copy to
  `reference/ICT PO3 v28.3.txt`; commit `"ICT PO3 v28.3: the Liquidity Sweeper in Projected
  Liquidity"`; push.

### Task 5: Pine v28.3 — the liquidity table

**Files:** the same Pine file and reference copy.

**Interfaces:**
- Consumes: `sweeper.liquidity_table` semantics: the New York trading day (18:00 -> 17:00),
  rows PD, PPD, PW, Asia, London, NY AM, NY PM (+ LO A ... PM D when 90m Cycles is on), High /
  Low with "✓ hh:mm" (NY time of the first bar beyond, from the day's open for PD / PPD / PW,
  from the window's end for the others), respected levels included.
- Produces: inputs "Liquidity Table" bool (false) and "Table Position" (bottom_right default).

- [ ] **Step 1:** Own accumulators: the NY-day H / L (rolled at 18:00 NY: PD and PPD), the
  NY week (PW), each window's H / L and taken time (reset at the day's 18:00).
- [ ] **Step 2:** `table.new` once (`var`), cells written only on `barstate.islast`.
- [ ] **Step 3:** Copy to the reference, commit `"ICT PO3 v28.3: liquidity table"`; push.

### Task 6: Pine — the three cost cuts

**Files:** the same Pine file and reference copy.

- [ ] **Step 1: EL requests gated**: wrap each of the three `request.security` EL calls (L2131-2133
  in v28.2) in an `if` of its enabled flag, with `na` results otherwise (the SMT v29.3 dynamic
  request pattern); keep the `_new_*` logic unchanged.
- [ ] **Step 2: Opens**: when `_open_sym == syminfo.tickerid` (no metals reference), W.O. / M.O.
  / Y.O. = the open of the chart bar where `timeframe.change("W" / "M" / "12M")` is true
  (held in `var float`), with `met_spread` applied as today; the three requests (L2187-2189)
  only run otherwise. Before the first change on the chart: `na` (as the request gives no
  value before the chart's first period either).
- [ ] **Step 3: Session OH/OL**: run `request.security_lower_tf` (L2374) only when
  `30 % chart_minutes != 0`; otherwise use the chart bar's own time / OHLC.
- [ ] **Step 4:** Changelog lines, copy to the reference, commit `"ICT PO3 v28.3: three cost
  cuts"`; push.

### Task 7: Hand-over and the user's checks

**Files:** `docs/cfd.md` (PO3 v28.3 liquidity options), `runs/vantage/research-notes.md` (one
line: the Sweeper lives in PO3 v28.3 as chart context; it is not a signal).

- [ ] **Step 1:** Write the hand-over for the user: paste v28.3, compile (report any error line
  verbatim), run the Pine Profiler on the same chart with v28.2 and v28.3 (Editor -> More ->
  Profiler mode), and export a 1m Vantage NAS100 chart with Parity export on and Engineered
  Liquidity off.
- [ ] **Step 2:** On the export: `python -m po3bt.liquidity_parity FILE --tf 1m`; every mismatch
  is a Pine or port bug fixed with a failing test first (port) or a Pine fix (v28.4).
- [ ] **Step 3:** Commit the docs; push.
