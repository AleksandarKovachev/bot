# PO3 Polymarket Backtester — Plan 2 (SMT engine + TradingView parity + signals B and C)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** port the indicator's SMT cycle engine (both states: forming and on chart), prove the port matches
TradingView bar for bar, and add signal B (SMT) and signal C (confluence of A and B) to the after-close
backtest and the UI.

**Architecture:** a stateful `SmtEngine` replays one indicator timeframe bar by bar, exactly like the Pine
`f_smt_cycles()` on historical bars. It also has a non-mutating `peek` for a still-forming bar, which Plan 3
uses for intrabar mode. `smt_series` runs the engine over closed bars once per timeframe. `smt_signal_series`
turns its per-cycle flags into the same `close_ts`/`dir` frame that signal A produces, so the existing
`decide_arrays` combines timeframes unchanged. A hidden "parity export" in the Pine indicator, plus a parity
CLI, compares the port with TradingView's exported chart data.

**Tech Stack:** as Plan 1 (Python 3.12 via `uv`; pandas, numpy, pyarrow, requests, scipy, streamlit, plotly,
tzdata; pytest). No new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-21-polymarket-candle-backtest-design.md`, §6.0, §6.2, §6.3, §7 B/C,
§9 and §11 phase 3. Plan 1's ledger, `docs/superpowers/plans/2026-10-21-po3-backtest-plan-1-mvp-ledger.md`,
records the rulings the existing code follows.

## Global Constraints

- Python **3.12**, managed by `uv`. From a fresh clone: `uv sync`, then `uv run pytest`, then
  `uv run streamlit run app/streamlit_app.py`.
- **No git commits, branches, worktrees, stashes or pushes by tooling.** The owner commits manually.
  Every "Checkpoint" step only lists the changed files.
- All session, hour, weekday and cycle logic is in **`America/New_York`** via `zoneinfo`, DST-correct.
- Only public, unauthenticated APIs. No new dependencies.
- Labels come only from Polymarket `outcomePrices`. Entry and fee rules are unchanged from Plan 1.
- The indicator source of truth is `reference/ICT PO3.txt`. SMT follows its `f_smt_cycles()`, L2790–3009,
  and setup L2665–2785 (v27.11 line numbers), **literally**. When the port and TradingView disagree, fix the port, not the fixture.
- **This plan runs in parallel with Plan 3** (`2026-10-22-po3-backtest-plan-3-intrabar.md`) in the same
  working tree.
  - A task edits only the files its **Files** block lists.
  - **Plan 3 owns:** `src/po3bt/signals/combine.py`, `src/po3bt/sim/fees.py`, `src/po3bt/sim/forming.py`,
    `src/po3bt/sim/intrabar.py`, `src/po3bt/signals/intrabar.py` and their tests.
  - **Shared files:** `src/po3bt/settings.py`, `src/po3bt/sim/backtest.py`, `src/po3bt/stats/metrics.py`,
    `src/po3bt/ui_model.py`, `app/streamlit_app.py`, `README.md`, `tests/fixtures/synthetic_cache.py`,
    `tests/sim/test_backtest.py`, `tests/test_ui_model.py`, `tests/test_app.py`, `tests/test_settings.py`,
    `tests/stats/test_metrics.py`. Only the tasks marked **[shared]** edit them, and the controller never
    runs two [shared] tasks at once.
  - **Cross-plan order:**
    - Task 6 starts only after Plan 3 Task 3 is complete.
    - Task 7 starts only after Plan 3 Task 4 is complete.
    - Plan 3 Task 5 starts only after Task 7 is complete.
- Tests always run in the **foreground** (never in the background). Leave no processes running.
  - A full-suite failure confined to Plan 3's files is reported, not fixed.
  - Use `export PATH="/c/Users/aleksandarnikolaev/AppData/Roaming/Python/Python39/Scripts:$PATH"` before `uv`.
- Pine cannot be compiled here. Pine edits are reviewed statically, and the owner compiles them in TradingView.

## Review Focus

1. **Correlate candles missing at a chart bar** (gaps, or a symbol listed later). Pine's `request.security` keeps the last value (gaps off). Before a correlate's first candle its value is na and it never diverges. → Task 2.
2. **DST days** (2026-03-08, 2026-11-01). Cycle windows key on minutes from 19:00 NY, so every cycle boundary must move with the NY clock. → Task 1.
3. **A cycle selected that does not run on the chosen timeframe** (3M on 5m, 90M on 1h). It must never fire, and the UI must say which selected cycles run. → Tasks 4, 7.
4. **One on-chart SMT firing on many consecutive windows.** Those bets are correlated. Each is flagged `overlap` and the UI counts them next to the p-value. → Task 6.
5. **`peek` must not change the engine's state.** Plan 3 calls it every minute between closed bars. → Task 2.

---

### Task 1: NY cycle clock

**Files:**
- Create: `src/po3bt/indicator/cycles.py`
- Test: `tests/indicator/test_cycles.py`

**Interfaces:**
- Consumes: `po3bt.timeutil.NY`.
- Produces:
  - `CYCLES: tuple[str, ...] = ("3M", "10M", "30M", "90M", "AM/PM", "SESS", "D", "W", "M", "Q", "Y")`. The index is Pine's `ci`.
  - `NC = 11`.
  - `MIN_OK_MINUTES = (2, 5, 15, 30, 60, 60, 1440, 10080, 43200, 131040, 525600)`.
  - `DEFAULT_CYCLES = frozenset({"3M", "10M", "30M", "90M", "AM/PM", "SESS", "D", "W"})`. These are the Pine input defaults.
  - `CYCLE_SPAN_S = {"3M": 180, "10M": 600, "30M": 1800, "90M": 5400, "AM/PM": 86400, "SESS": 86400, "D": 86400, "W": 604800, "M": 2678400, "Q": 7948800, "Y": 31622400}`. This is the longest window of each cycle, used for warm-up.
  - `runs_on(cycle: str, tf_secs: int) -> bool`.
  - `cycle_ids(ts: int) -> tuple[int, ...]`.
  - `cycle_id_matrix(ts: np.ndarray) -> np.ndarray` of shape (n, NC), int64.

- [ ] **Step 1: Write the failing tests.** Build each timestamp with `int(datetime(..., tzinfo=NY).timestamp())`, where `ts` is a bar's OPEN time.
  - `test_mfo_is_0_at_19_ny_and_300_at_midnight_ny`: check through the 10M id, `cycle_ids(ts)[1] % 200 == mfo // 10`.
  - `test_session_day_rolls_at_19_ny`: the D id (`ci 6`) at 18:59 NY differs by exactly 1 from the one at 19:00 NY on the same date. At 00:00 NY the next date it equals the 19:00 value.
  - `test_ids_change_exactly_at_window_boundaries`: 3M changes between 19:02 and 19:03, 10M between 19:09 and 19:10, 90M between 20:29 and 20:30.
  - `test_am_pm_and_session_ids`:
    - AM/PM (`ci 4`) is `0` at 07:00 NY and `1` at 11:30 NY. At 16:00 NY it is `-1`, taken modulo `sess_day*10 + yr*4000`.
    - SESS (`ci 5`): Asia (0) at 19:00, London (1) at 02:30, NY (2) at 07:00, and −1 at 16:00.
  - `test_clock_follows_dst`: 19:00 NY on 2026-03-07, 2026-03-08, 2026-10-31 and 2026-11-01 all give mfo 0 and the same id pattern, although their UTC hours differ (00:00 vs 23:00 UTC).
  - `test_week_id_rolls_at_monday_00_ny`: the W id (`ci 7`) changes between Sun 23:59 NY and Mon 00:00 NY.
  - `test_runs_on`:
    - 3M runs on 1m but not on 3m.
    - 10M runs on 5m.
    - 90M runs on 15m but not on 1h.
    - AM/PM and SESS run on 1h.
  - `test_cycle_id_matrix_matches_cycle_ids`: 500 random minute timestamps in 2026.
- [ ] **Step 2: Run them and see them fail.**
  Run: `uv run pytest tests/indicator/test_cycles.py -q`. Expected: ImportError.
- [ ] **Step 3: Implement**, with the formulas from Pine L1117–1127 and L2679–2696, all from the bar's OPEN time in NY:
  - `ny_mins = h*60 + m`.
  - `mfo = ny_mins - 1140 if ny_mins >= 1140 else ny_mins + 300`.
  - `day_key` = days from 1970-01-01 to the NY calendar date. This equals Pine's `floor(timestamp(NY, y, m, d) / 86400000)`.
  - `sess_day = day_key + 1 if ny_mins >= 1140 else day_key`.
  - `yr` is the NY calendar year and `mo` the NY month.
  - `wk = date.isocalendar().week`. Ruling: Pine `weekofyear` is taken as the ISO week. Parity (Task 3) confirms it.
  - The ids are `cid_arr` verbatim, including `math.ceil(mo / 3.0)` for Q.
  - `cycle_id_matrix` may group by unique minute-of-day per date for speed. It must equal `cycle_ids` exactly.
- [ ] **Step 4: Run the tests and see them pass.**
- [ ] **Step 5: Checkpoint.** List the files.

---

### Task 2: SMT engine

**Files:**
- Create: `src/po3bt/indicator/smt.py`
- Test: `tests/indicator/test_smt.py`

**Interfaces:**
- Consumes: Task 1 (`CYCLES`, `NC`, `DEFAULT_CYCLES`, `runs_on`, `cycle_ids`, `cycle_id_matrix`); `po3bt.data.bars.BAR_COLUMNS`.
- Produces:
  - `CORRELATES = {"btc": ("ETHUSDT", "SOLUSDT", "ADAUSDT"), "eth": ("BTCUSDT", "SOLUSDT"), "sol": ("BTCUSDT", "ETHUSDT")}`. This is the slot order of Pine's crypto map. SOL is the spec's call.
  - `@dataclass(frozen=True) class SmtLine`: `id_ts: int` (the open ts of the bar that created the line), `x1_ts: int`, `y1: float`, `x2_ts: int`, `y2: float`.
  - `@dataclass(frozen=True) class SmtStep`. Every field is a tuple of length NC:
    - `forming_bear`, `forming_bull`: bool. Pine `cyc_bear` / `cyc_bull`.
    - `chart_bear`, `chart_bull`: bool. A line is on the chart: `brf` or a not-na `prot_bh`; for bull, `blf` or `prot_bl`.
    - `new_bear`, `new_bull`: bool. A line was created on this step.
    - `n_bear`, `n_bull`: int. Correlates diverging in the forming SMT.
    - `chart_n_bear`, `chart_n_bull`: int. The count at the line's last update, frozen while protected; 0 with no line.
    - `line_bear`, `line_bull`: `SmtLine | None`.
  - `class SmtEngine`:
    - `__init__(self, tf_secs: int, n_corr: int, cycles: frozenset[str] = DEFAULT_CYCLES, tol_pct: float = 0.0)`.
    - `step(self, ts: int, high: float, low: float, close: float, corr_high: Sequence[float], corr_low: Sequence[float]) -> SmtStep`. This is a CLOSED bar (`barstate.isconfirmed`), and it mutates the state.
    - `peek(self, ts, high, low, close, corr_high, corr_low) -> SmtStep`. The same bar while still FORMING (not confirmed). It never mutates the state.
  - `@dataclass(frozen=True) class SmtSeries`:
    - `ts`, `close_ts`: int64 arrays of shape (n,).
    - `forming_bear`, `forming_bull`, `chart_bear`, `chart_bull`, `new_bear`, `new_bull`: bool, shape (n, NC).
    - `n_bear`, `n_bull`, `chart_n_bear`, `chart_n_bull`: int8, shape (n, NC).
    - `line_bear_id`, `line_bull_id`: int64, shape (n, NC), −1 when there is no line.
    - `line_bear`, `line_bull`: float, shape (n, NC, 4), holding `(x1_ts, y1, x2_ts, y2)`, NaN when there is no line.
  - `align_correlates(chart: pd.DataFrame, corr: Sequence[pd.DataFrame]) -> tuple[np.ndarray, np.ndarray]`. Returns highs and lows of shape (n, n_corr) on the chart's `ts`, forward-filled, NaN before a correlate's first bar.
  - `smt_series(chart: pd.DataFrame, corr: Sequence[pd.DataFrame], tf_secs: int, cycles: frozenset[str] = DEFAULT_CYCLES, tol_pct: float = 0.0) -> SmtSeries`.

What to port, literally, per cycle `ci` on every step (Pine L2790–3009; read them, they are the requirements):
- A cycle that is not in `cycles`, or does not run on `tf_secs` (`runs_on`), resets every flag, protection and line, and gives all False (L2795–2809).
- When the cycle id changes (rollover, L2810–2869):
  1. If `brf`: protect the window's high (`prot_bh = c_hi`) and record per slot whether the correlate confirmed (L2817–2823).
  2. Otherwise, with no protection, drop the old line. Mirror this for bull.
  3. Shift `c_*` into `p_*`, including Option A for SESS at the London→NY rollover (`ci == 5 and 720 <= mfo < 1260`, L2839–2858).
  4. Start the new window from this bar.
  5. Reset `brf` and `blf`.
- Otherwise feed the window: the chart high with strict `>`, the chart low with strict `<`, and correlate max/min with `nz` (L2870–2878).
- Invalidate a protected line on a close at or beyond the protected level, only on a confirmed (closed) bar, or on correlate catch-up (L2882–2899). Catch-up (fixed in v27.11): at least one slot has a protected level (a diverging correlate) and every slot that has one has taken it. A confirming or absent slot has no level and is ignored.
- Detect divergences (L2900–2956). Bear is chart higher-high with a correlate lower-high (`f_lt`), or chart lower-high with a correlate higher-high (`f_gt`). Bull is the mirror on lows. The tolerance is `tol_pct / 100` of |b|. A correlate with a na previous extreme never diverges. `n_*` counts the diverging slots.
- Lines (L2960–3008):
  - A new SMT deletes a protected line in that cycle and then creates a line (`new_*`).
  - While the SMT stands, the line is updated to the current extreme, with the count refreshed.
  - When `b_ok` turns false within the window, the line is deleted.
  - Line endpoints use bar open `ts` where Pine uses `bar_index`.
- The merge pass in `f_smt_post` only changes labels. It is not ported.
- Crypto correlates are never inverted and never in the chart's group, so the inverted and same-group branches are `False` constants.
- With `n_corr == 2` the third slot is absent (`use3 = false`).

- [ ] **Step 1: Write the failing tests.** Unless a test says otherwise, use a 1m TF with `cycles={"3M"}` and `n_corr=2`. A 3M window covers 3 one-minute bars starting at an epoch multiple of 180.
  - `test_bear_smt_forms_on_higher_high_without_correlate`. Window A: chart high 100, corr1 high 50. Window B, bar 1: chart high 101, corr1 high 49. Expect forming_bear, chart_bear and new_bear for 3M, `n_bear == 1`, and `line_bear == SmtLine(B1.ts, A_high_bar.ts, 100, B1.ts, 101)`.
  - `test_reverse_divergence_is_bear_too`: chart lower high, corr higher high.
  - `test_bull_smt_mirrors_bear`.
  - `test_forming_smt_vanishes_when_divergence_ends_in_window`: on B2, corr1 high 51. Forming and chart are False and the line is None.
  - `test_divergence_carried_over_rollover_is_protected`: on C1 there is no new SMT. chart_bear is True and forming_bear False, with the same `line.id_ts`.
  - `test_protected_line_dies_on_closed_bar_beyond_high_not_on_peek`. `peek` with close ≥ the protected high keeps chart_bear. `step` with the same bar drops it.
  - `test_catch_up_kills_line_when_the_only_diverging_correlate_takes_its_level` (`n_corr=3`, only slot 1 diverged).
  - `test_catch_up_waits_for_every_diverging_correlate` (two diverged, one takes its level → the line stays).
  - `test_catch_up_works_with_two_correlates`.
  - `test_new_smt_replaces_protected_line`: a new `id_ts` and `new_bear`.
  - `test_tolerance_hides_small_divergence`: `tol_pct=0.5` against a correlate that is 0.1% lower.
  - `test_sess_option_a_uses_higher_of_asia_and_london_high`: 15m TF, `cycles={"SESS"}`, with an Asia high above the London high.
  - `test_cycle_not_running_on_tf_is_always_false`: 3M on a 5m TF.
  - `test_peek_does_not_change_state`. The steps after a `peek` equal the steps without it, over a 50-bar random walk.
  - `test_peek_equals_step_without_close_break`.
  - `test_nan_correlate_never_diverges`.
  - `test_align_correlates_forward_fills_gaps_and_leaves_leading_nan`.
  - `test_smt_series_equals_stepping_engine`: over a 2-day random walk with default cycles on a 5m TF, every array equals the step-by-step results.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
  - Keep per-cycle state in plain Python lists. `peek` copies them, so it never mutates the engine.
  - `smt_series` writes into preallocated arrays, uses `cycle_id_matrix` once, and only visits running, enabled cycles.
- [ ] **Step 4: Run the tests and see them pass.** Then measure `smt_series` on 180 days of synthetic 5m bars with 3 correlates and default cycles. Budget: under 20 s. Also record the time for 30 days of 1m bars in the report.
- [ ] **Step 5: Checkpoint.** List the files and the timings.

---

### Task 3: Parity export (Pine) and parity tool

**Files:**
- Modify:
  - `reference/ICT PO3.txt`.
  - `C:\Users\aleksandarnikolaev\IdeaProjects\paysafe-psp-card-core-authorizations\ICT PO3.txt`, the owner's working copy. Keep it byte-identical to the reference after the edit.
- Create:
  - `src/po3bt/parity.py`.
  - `docs/parity.md`, the owner's export instructions.
  - `tests/parity/__init__.py`, `tests/parity/test_parity_tool.py`, `tests/parity/test_tradingview.py`.
  - `tests/parity/fixtures/.gitkeep`.

**Interfaces:**
- Consumes:
  - Task 2 `smt_series`, `CORRELATES`.
  - `po3bt.indicator.po3` (`po3_series`, `auto_mult`, `dr_low_for`).
  - `po3bt.data.binance.load_1m`, `po3bt.data.bars.resample`, `TF_SECONDS`.
- Produces:
  - `PX_COLUMNS = ("PX po3", "PX dr_low", "PX dr_range", "PX smt_form_bear", "PX smt_form_bull", "PX smt_chart_bear", "PX smt_chart_bull")`.
  - `read_tv_export(path: Path) -> pd.DataFrame`, with columns `ts` (int seconds, the bar open), `open`, `high`, `low` and `close`, plus the PX columns renamed to `po3`, `dr_low`, `dr_range`, `form_bear`, `form_bull`, `chart_bear` and `chart_bull`.
  - `port_frame_from_candles(chart_1m: pd.DataFrame, corr_1m: Sequence[pd.DataFrame], tf: str) -> pd.DataFrame`. It is pure, and returns the same columns computed by the port.
  - `port_frame(asset: str, tf: str, start_ts: int, end_ts: int, cache_dir: Path) -> pd.DataFrame`. It loads the chart and `CORRELATES[asset]` 1m candles with `load_1m`, then calls `port_frame_from_candles`.
  - `compare(tv: pd.DataFrame, port: pd.DataFrame, tick: float) -> ParityReport`.
  - `@dataclass class ParityReport`: `n: int`, `ohlc_mismatch: int`, `mismatches: dict[str, int]`, `first: pd.DataFrame`, where `first` holds up to 20 rows per column.
  - CLI: `python -m po3bt.parity FILE --asset btc --tf 5m [--tick 0.01] [--cache-dir DIR]`. It exits 0 iff every column matches.

- [ ] **Step 1: Pine.**
  - The file is already `v27.11` (the controller fixed the catch-up). Add a bullet to the v27.11 header entry: "Parity export: hidden data-window plots for the Python port (off by default)".
  - Add `i_parity = input.bool(false, "Parity export (data window)", group=<a new group "🧪 Parity">, tooltip="Adds hidden plots for the backtester's parity test. Leave off for trading.")` in the inputs section.
  - After `[any_cyc_bear, any_cyc_bull] = f_smt_post()`, add two pack helpers:
    - `f_bits(bool[] a)`: the sum of `math.pow(2, i)` over the set flags.
    - `f_chart_bits(bool[] f, float[] prot)`: a bit is set when `array.get(f, i) or not na(array.get(prot, i))`.
  - Add seven plots, each `plot(i_parity ? <value> : na, "<title>", display=display.data_window, editable=false)`, with titles exactly as in `PX_COLUMNS`. The values are, in order:
    - `po3_num`;
    - `dr_low`;
    - `dr_range`;
    - `f_bits(cyc_bear)`;
    - `f_bits(cyc_bull)`;
    - `f_chart_bits(brf, prot_bh)`;
    - `f_chart_bits(blf, prot_bl)`.
  - Then copy the file over the owner's working copy.
- [ ] **Step 2: Write the failing tests** in `test_parity_tool.py`:
  - `test_read_tv_export_accepts_unix_and_iso_time`, using 3-row CSV strings with the PX titles.
  - `test_compare_round_trip_is_clean`: `port_frame_from_candles` on an in-test 3-day random walk (chart plus 3 correlates) compared with itself gives every count 0. Do not use the shared synthetic cache, which has no correlates until Task 6.
  - `test_compare_flags_one_flipped_bit_and_one_tick_off_level`: dr_low off by 1 tick passes, and off by 2 ticks fails.
  - `test_cli_exit_codes`, for 0 and 1.

  `test_tradingview.py` is parametrized over `tests/parity/fixtures/*.csv`. Each file is named `<asset>_<tf>_<anything>.csv`. When there is none, it skips with "no TradingView exports yet — see docs/parity.md".
- [ ] **Step 3: Implement.**
  - `port_frame` loads 1m from `start_ts`, the first exported bar, so the ATR seeds and cycle windows start where TradingView's loaded history starts.
  - It resamples the chart and the `CORRELATES[asset]` symbols to `tf`, and computes `po3_series`.
  - `dr_low` is `dr_low_for(close, po3, auto_mult(close))` and `dr_range` is `po3 / auto_mult(close)`.
  - It runs `smt_series` with `DEFAULT_CYCLES` and tol 0, packing bits as in the Pine.
  - Compare:
    - OHLC exactly. Reported separately, because a different feed explains everything else.
    - po3 exactly.
    - dr_low and dr_range within `tick`.
    - SMT bits exactly, but only after each cycle's second rollover since the first bar. Before that the state depends on history the export does not hold. Mask per cycle bit.
- [ ] **Step 4: Write `docs/parity.md`.**
  - Chart: `BINANCE:BTCUSDT`, one chart per TF (1m, 3m, 5m, 15m, 1h).
  - Turn on "Parity export", scroll back to load at least 2 weeks, then use Export chart data with UNIX time.
  - Save the file as `tests/parity/fixtures/btc_5m_<date>.csv`, then run `uv run pytest tests/parity -q` or the CLI.
  - Re-run 5m/15m after 2026-11-01, and keep one 1h export spanning 2026-03-08.
  - If the PX columns are missing from the export, temporarily change `display.data_window` to `display.all`.
- [ ] **Step 5: Run the tests and see them pass. Checkpoint.** List the files and note that the owner must compile v27.11 in TradingView.

---

### Task 4: Signal B — SMT

**Files:**
- Create: `src/po3bt/signals/smt_signal.py`
- Test: `tests/signals/test_smt_signal.py`

**Interfaces:**
- Consumes: Task 1 `CYCLES`, `runs_on`, `DEFAULT_CYCLES`; Task 2 `SmtSeries`, `SmtStep`.
- Produces:
  - `SMT_STATES = ("new", "forming", "on_chart", "forming_or_on_chart")`.
  - `@dataclass(frozen=True) class SmtCfg`:
    - `cycles: frozenset[str] = DEFAULT_CYCLES`;
    - `state: str = "forming"`;
    - `min_corr: int = 1`;
    - `tol_pct: float = 0.0`.
    - It validates every field in `__post_init__` (unknown cycle or state, `min_corr` < 1, `tol_pct` < 0).
  - `smt_dir(step: SmtStep, tf_secs: int, cfg: SmtCfg) -> tuple[int, tuple[str, ...], SmtLine | None, str]`, returning `(dir, cycles_fired, line, reason)`.
  - `smt_signal_series(series: SmtSeries, tf_secs: int, cfg: SmtCfg) -> pd.DataFrame`. Columns: `close_ts` int64, `dir` int64, `cycles` str ("+"-joined, in cycle order, "" when none), `reason` str, `line_id` int64 (−1 when none), `x1`, `y1`, `x2`, `y2` float.

Rules:
- Only the cycles in `cfg.cycles` that `runs_on(tf_secs)` count.
- How each state chooses the flag and the count:

  | state | flag | count |
  |---|---|---|
  | `new` | `new_*` | `n_*` |
  | `forming` | `forming_*` | `n_*` |
  | `on_chart` | `chart_*` | `chart_n_*` |
  | `forming_or_on_chart` | forming, else chart | the count of whichever flag matched |

- A cycle fires when its flag is set and its count ≥ `min_corr`.
- Bull fired → +1 (Up). Bear fired → −1 (Down). Both → `(0, (), None, "conflict")`. Neither → `"none"`.
- `line` is the line of the longest fired cycle (highest index), and `line_id` is that line's `id_ts`.
- `tol_pct` is not applied here. It is passed to `smt_series` / `SmtEngine` by the caller.

- [ ] **Step 1: Write the failing tests.** Build `SmtStep` and `SmtSeries` by hand.
  - `test_each_state_reads_its_flag_and_count` (parametrized).
  - `test_min_corr_filters_cycles`.
  - `test_cycles_not_running_on_tf_never_fire`.
  - `test_bull_and_bear_together_is_conflict`.
  - `test_longest_fired_cycle_gives_the_line`.
  - `test_series_rows_equal_smt_dir_per_bar`.
  - `test_cfg_rejects_bad_values`.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them and see them pass.**
- [ ] **Step 5: Checkpoint.**

---

### Task 5: Signal C — confluence

**Files:**
- Create: `src/po3bt/signals/confluence.py`
- Test: `tests/signals/test_confluence.py`

**Interfaces:**
- Consumes: `po3bt.signals.combine.decide_arrays` and `TfArrays`. Their public signatures are stable, and Plan 3 may refactor their internals.
- Produces: `confluence_decide(a: TfArrays, b: TfArrays, t0: int, window_secs: int, a_rule: str, a_n: int, b_rule: str, b_n: int, k: int) -> tuple[int, list[str], list[str], str]`, returning `(dir, a_fired, b_fired, reason)`.

Rules:
- **A.** A is decided at t0 by `decide_arrays(a, t0, window_secs, a_rule, a_n)`. If it is not a signal, return `(0, [], [], A's reason)`.
- **B.** B is decided at `t0 - j*window_secs` for `j = 0..k`, newest first, each by `decide_arrays(b, ..., b_rule, b_n)`. The first j whose B signal agrees with A wins, giving `(dir, a_fired, b_fired_at_j, "signal")`.
- **Nothing agreed.** If none agrees but some j had an opposite B signal, the reason is `"conflict"`. Otherwise it is `"none"`.
- **What K means.** Ruling: "B within the last K candles of A" (spec §7 C) is K market windows. One decision per window keeps it independent of either signal's timeframes.

- [ ] **Step 1: Write the failing tests.**
  - `test_a_and_b_agree_same_window`.
  - `test_b_from_k_windows_back_counts`.
  - `test_b_from_k_plus_1_back_does_not`.
  - `test_opposite_b_is_conflict`.
  - `test_a_reason_passes_through`.
  - `test_newest_agreeing_b_is_reported`.
- [ ] **Steps 2–5:** run them and see them fail, implement, run them and see them pass, Checkpoint.

---

### Task 6 [shared]: Signals B and C in the backtest

Starts only after Plan 3 Task 3 is complete. The `mode`/`max_minute` settings and the bet columns `minute` and `entry_age_s` already exist then.

**Files:**
- Modify:
  - `src/po3bt/settings.py`;
  - `src/po3bt/sim/backtest.py`;
  - `src/po3bt/stats/metrics.py`;
  - `tests/fixtures/synthetic_cache.py`, to add correlate 1m candles for the fixture asset;
  - `tests/sim/test_backtest.py`;
  - `tests/stats/test_metrics.py`;
  - `tests/test_settings.py`.

**Interfaces:**
- Consumes: Tasks 2, 4, 5; Plan 1's `run_backtest` structure; Plan 3 Task 3's mode dispatch.
- Produces:
  - **New `BacktestSettings` fields:**
    - `signal: str = "mid"`, one of `("mid", "smt", "confluence")`;
    - `smt: SmtCfg = SmtCfg()`;
    - `smt_tfs: tuple[str, ...] = ("5m",)`;
    - `smt_rule: str = "any"`;
    - `smt_rule_n: int = 1`;
    - `confluence_k: int = 0`.
  - **New bet columns:**
    - `signal` (object);
    - `cycles` (object, "" for mid bets);
    - `overlap` (bool);
    - `smt_x1`, `smt_y1`, `smt_x2`, `smt_y2` (float64, NaN when not SMT).
  - `BREAKDOWN_BY` gains `"signal"` and `"cycles"`.

Rules:
- **Signal choice.** `signal == "mid"` behaves exactly as now. `"smt"` uses B frames from `smt_signal_series` per `smt_tfs`, decided by `decide_arrays(..., smt_rule, smt_rule_n)`. `"confluence"` uses `confluence_decide` with A's tfs/rule and B's.
- **B frames.**
  - One `smt_series` per smt TF, on the chart and `CORRELATES[asset]` candles.
  - They are loaded with a warm-up of `max(WARMUP_BARS * max TF secs, 2 * max CYCLE_SPAN_S of the enabled cycles + 86400)` seconds.
  - `tol_pct` comes from `s.smt.tol_pct`, and the cycles from `s.smt.cycles`.
- **Bet details.**
  - `kind`/`mid` come from A's largest fired TF (None/NaN for SMT bets).
  - `cycles` and `smt_*` come from B's largest fired TF.
  - `tfs` is the "+"-join of the TFs that fired. For confluence it is `"A:<tfs>|B:<tfs>"`.
- **Overlap.**
  - A bet is `overlap` when the triggering line, `(tf, cycle with the highest index, line_id)`, already triggered an earlier bet in this run.
  - It can only happen for states `on_chart` and `forming_or_on_chart`. It is always False for mid bets.
  - `counts` gains `overlap`, the number of such bets.
- **Not yet supported.** `mode == "intrabar"` with `signal != "mid"` raises `ValueError("intrabar mode supports the mid signal only until Plan 3 Task 5")`.
- **Validation.** `_check_supported` also validates `smt_tfs` like `tfs`.

- [ ] **Step 1: Write the failing tests**, on the synthetic cache extended with correlate candles shaped to produce a known bear SMT on one window:
  - `test_smt_signal_bets_down_on_bear_smt`.
  - `test_confluence_needs_both`.
  - `test_overlap_flags_repeat_bets_from_one_line`, with state `on_chart` over consecutive windows.
  - `test_mid_signal_results_unchanged`. A Plan 1 golden run stays identical, column for column, apart from the new columns.
  - `test_smt_lookahead_prefix_invariance`. Truncating all 1m data, chart and correlates, after a bet's t0 leaves every earlier decision unchanged.
  - `test_settings_validate_signal_and_smt_fields`.
  - `test_breakdown_by_signal_and_cycles`.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them and the full suite, and see them pass.**
- [ ] **Step 5: Checkpoint.**

---

### Task 7 [shared]: UI for signals B and C

Starts only after Plan 3 Task 4 is complete.

**Files:**
- Modify: `src/po3bt/ui_model.py`, `app/streamlit_app.py`, `README.md`, `tests/test_ui_model.py`, `tests/test_app.py`.

**Interfaces:**
- Consumes: Task 6 settings and bet columns.
- Produces:
  - Form keys: `signal`, `smt_tfs`, `smt_rule`, `smt_rule_n`, `smt_cycles`, `smt_state`, `smt_min_corr`, `smt_tol_pct`, `confluence_k`.
  - `smt_cycles_note(cycles: frozenset[str], tfs: tuple[str, ...]) -> str | None`: names the selected cycles that run on none of the selected TFs.

- [ ] **Step 1: Write the failing tests.**
  - `test_settings_from_form_maps_smt_fields`, which normalises `smt_rule_n` like `rule_n`.
  - `test_default_form_is_mid_signal`.
  - `test_smt_cycles_note`.
  - `test_describe_settings_mentions_signal`.
  - App tests:
    - The signal radio shows the SMT and confluence sections.
    - An SMT run renders its tiles.
    - An overlap count above 0 shows the warning "N bets come from an SMT that already triggered a bet; they are not independent, so the p-value overstates certainty".
    - The drill-down draws the SMT line from `smt_x1..y2`.
    - Mode 2 shows a caption that it supports the mid signal only, and disables Run when another signal is chosen.
    - The breakdown tabs "Signal" and "SMT cycle" are present.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
  - The sidebar gets a "Signal" radio (Mid reaction / SMT / Confluence). It shows the existing mid section, an "SMT" expander (TFs, rule, N, cycles, state, minimum correlates, tolerance %), and the confluence K as relevant.
  - README: a "Signals" section, and a link to `docs/parity.md`.
- [ ] **Step 4: Run the tests and the full suite, and see them pass.** Run the app once headless (`uv run streamlit run app/streamlit_app.py --server.headless true`, stopped after it serves) to check that it starts. Leave no process running.
- [ ] **Step 5: Checkpoint.** List the files.
