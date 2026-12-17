# Liquidity Sweeper and setup engine v2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Liquidity Sweeper model and a reworked Matrix setup engine in po3bt that reproduce
the Po43 screenshots on our Vantage data (asserted by replay tests), then an honest backtest.

**Architecture:** `po3bt.indicator.sweeper` builds every liquidity level of the 1m bars (sessions,
PD / PPD / PW, 90m cycles, 30m candles, 15m swings) with its sweep and purge times.
`po3bt.cfd.matrix` v2 runs one bar loop over that book: Purge & Revert per 90m cycle, Sweep
Reversal per level, failed levels from invalidated setups, targets, gap entries and tags.
`tests/replay` checks both against the values read off the screenshots; `matrix_report` reruns
the backtest on the v2 setups.

**Tech Stack:** Python 3.12, numpy, pandas, pytest (WSL venv); existing po3bt modules.

**Spec:** `docs/superpowers/specs/2026-12-17-liquidity-sweeper-and-setups-design.md`

## Global Constraints

- Times: bars are UTC seconds (`ts` = bar open); windows are New York local (`po3bt.timeutil.NY`).
- Trading day: 18:00 NY (previous calendar day) to 17:00 NY, named by the day it ends on.
- Sessions: Asia 18:00-02:30, London 02:30-07:00, NY AM 07:00-11:30, NY PM 11:30-16:00.
- 90m cycles from 02:30 to 16:00: LO A, LO M, LO D, AM A, AM M, AM D, PM A, PM M, PM D.
- Label / decision times are bar closes (`ts + 60`).
- Lines <= 100; AAA tests with sentence names; frozen dataclasses; Pine refs not needed (no Pine).
- Bot repo commits carry only the git user (no Co-Authored-By); push to `ict-engine-merge` and
  fast-forward `main` after each task.
- Tests run in WSL: `wsl.exe -d Ubuntu-24.04 -- bash -lc 'export PATH="$HOME/.local/bin:/usr/bin:/bin"
  UV_PROJECT_ENVIRONMENT="$HOME/.venvs/po3bt"; cd /mnt/c/Users/aleksandarnikolaev/IdeaProjects/bot
  && uv run pytest -q -p no:cacheprovider <paths>' 2>&1 | tr -d '\0'` (written `pytest <paths>`
  below).
- No Pine work in this plan.

## Review Focus

1. The DST switch (Nov. 1, 2026): session and cycle windows follow NY local time on both sides.
   Test in Task 1.
2. Missing bars (Thanksgiving Nov. 26, the Nov. 27 half day, a window with no bars): no level,
   no crash. Test in Task 1.
3. The first trading day of the data starts mid-window: no partial levels. Test in Task 1.
4. Equal prices on two levels (London L = LO D L): one setup with merged names, the T1 name
   matching either. Test in Task 5.
5. The week boundary: PW on the Monday trading day comes from the week before, PPD skips the
   weekend. Test in Task 1.

---

### Task 1: Sweeper levels, states and the liquidity table

**Files:**
- Create: `src/po3bt/indicator/sweeper.py`
- Test: `tests/indicator/test_sweeper.py`

**Interfaces:**
- Produces:
  - `SweeperCfg(sessions: tuple[tuple[str, int, int], ...] = SESSIONS, candles_30m: int = 6,
    swing_n: int = 1)`; `SESSIONS = (("Asia", 1080, 150), ("London", 150, 420), ("NY AM", 420,
    690), ("NY PM", 690, 960))` in NY minutes; a start above the end starts the evening before.
  - `Level(name: str, kind: str, side: int, price: float, price_ts: int, ready_ts: int,
    expires_ts: int, swept_ts: int, purged_ts: int, day: int)`: kind in `session | cycle | day |
    30m | swing | failed`; side +1 high, -1 low; `swept_ts` = open ts of the first 1m bar in
    `[ready_ts, expires_ts)` beyond the price, -1 none; `purged_ts` = close ts of the first 15m
    candle (aligned :00 / :15 / :30 / :45, opening at or after `ready_ts`) closing beyond it, -1
    none; `day` = the trading day's ordinal.
  - `TARGET_KINDS = frozenset({"session", "cycle", "day"})`;
    `ROWS = ("PD", "PPD", "PW", "Asia", "LO A", "LO M", "London", "LO D", "AM A", "AM M", "AM D",
    "NY AM", "PM A", "PM M", "PM D", "NY PM")`.
  - `sweeper_levels(bars: pd.DataFrame, cfg: SweeperCfg = SweeperCfg()) -> list[Level]`, sorted
    by `ready_ts`. Names: `"<row> H"` / `"<row> L"` (rows above, sessions named `Asia`, `London`,
    `NY AM`, `NY PM`), `"30m HH:MM H"`, `"Swing 15 HH:MM L"` (HH:MM = the candle's NY open).
  - `level_state(level: Level, ts: int) -> str`: after the bar opening at ts closes: `""` (not
    ready or expired), `"untapped"`, `"just swept"` (swept, not purged), `"purged"`
    (`purged_ts <= ts + 60`).
  - `untaken(levels: Sequence[Level], ts: int, side: int, kinds: frozenset[str] = TARGET_KINDS)
    -> list[Level]`: of that side, ready, not expired and not swept by the bar at ts, sorted by
    price (ascending for highs, descending for lows).
  - `liquidity_table(levels: Sequence[Level], as_of: int) -> pd.DataFrame`: one row per ROWS name
    present on the trading day of `as_of` (ready by `as_of`), columns `row, high, high_taken_ts,
    low, low_taken_ts`; taken = `swept_ts` when `swept_ts < as_of`, else -1.
  - `cycle_frame(bars: pd.DataFrame) -> pd.DataFrame`, per bar: `cycle_ts` (the 90m cycle's
    start, -1 outside 02:30-16:00), `label`, `pch`, `pcl` (the previous cycle's high / low on the
    same trading day, NaN for LO A).

Level rules (spec, "Phase 1 design" 1, and the replay facts):
- Sessions: H / L of the window's bars; ready at the window end; expire at the day end (17:00).
- Cycles: the nine 90m cycles; ready at the cycle end; expire at the day end.
- Day levels, issued fresh every trading day (ready at its 18:00 start, expire at its 17:00 end):
  PD = the previous trading day, PPD = the one before, PW = the previous week's trading days
  (Sunday 18:00 to Friday 17:00). The Po43 tables show PPD L and PW L "taken 18:00": the check
  restarts every day.
- 30m: every 30m candle of the day (aligned :00 / :30); ready at its close; expire
  `candles_30m * 30` minutes later or at the day end, whichever is first.
- Swings: 15m candles of the day; candle j is a swing high when `high[j] > high[j-1]` and
  `high[j] >= high[j+1]` (n = 1; mirror for lows); ready at the close of j + n; expire at the day
  end.
- A window is skipped when it has no bars or when the data starts after the window opened.

- [ ] **Step 1: Write the failing tests** (bars built by a helper `bars_at(rows)` from
  `("YYYY-MM-DD HH:MM", high, low, close)` NY rows, open = previous close):
  - `test_asia_runs_from_18_00_to_02_30_and_is_ready_at_its_end`: a 18:05 low below the 19:00
    low is the Asia L; `ready_ts` = 02:30 NY.
  - `test_a_level_is_swept_by_the_first_bar_beyond_after_its_window`: a bar beyond inside the
    window does not count; the first bar beyond after the end sets `swept_ts`.
  - `test_a_15m_close_beyond_purges_and_a_wick_only_sweeps`: `level_state` goes `untapped` ->
    `just swept` -> `purged` at the 15m candle's close.
  - `test_the_previous_day_and_week_are_issued_fresh_each_day`: on a Monday trading day PW comes
    from the previous week and PPD from the Thursday-Friday day; a PD L already beyond at 18:00
    is taken at 18:00.
  - `test_30m_candles_expire_after_six_newer_candles`; `test_15m_swings_need_one_candle_each_side`.
  - `test_cycles_follow_new_york_time_across_the_dst_switch`: LO A starts 02:30 NY on Oct. 30
    and on Nov. 2, 2026 (06:30Z and 07:30Z).
  - `test_a_window_without_bars_or_started_before_the_data_has_no_level`.
  - `test_the_liquidity_table_shows_the_taken_times_before_as_of`.
  - `test_cycle_frame_gives_the_previous_cycles_high_and_low`.
- [ ] **Step 2:** `pytest tests/indicator/test_sweeper.py`; expected: fails (no module).
- [ ] **Step 3: Implement** `sweeper.py` with the interfaces above. NY local time via
  `pd.to_datetime(ts, unit="s", utc=True).tz_convert(NY)`; trading day = the NY date of
  `local + 6 h`; windows as NY wall-clock bounds converted per day (DST-safe). Sweep / purge
  times by numpy search over the level's `[ready_ts, expires_ts)` slice.
- [ ] **Step 4:** `pytest tests/indicator/test_sweeper.py`; expected: all pass.
- [ ] **Step 5: Commit** `git add src/po3bt/indicator/sweeper.py tests/indicator/test_sweeper.py`;
  `git commit -m "Liquidity Sweeper levels: sessions, PD / PPD / PW, cycles, 30m, swings"`; push.

### Task 2: Correlated-market sweeps (Ticker 2)

**Files:**
- Modify: `src/po3bt/indicator/sweeper.py`
- Test: `tests/indicator/test_sweeper.py`

**Interfaces:**
- Consumes: `Level`, `sweeper_levels` (Task 1).
- Produces:
  - `correlate_sweeps(chart: Sequence[Level], correlates: Sequence[Sequence[Level]],
    inverted: Sequence[bool] = ()) -> list[tuple[int, ...]]`: per chart level, each correlate's
    `swept_ts` of its level with the same kind, row and `ready_ts` (the opposite side when that
    correlate is inverted); -1 when it has none or it was not swept. Swings and failed levels
    get -1 (no counterpart).
  - `smt_mark(level: Level, corr_swept: tuple[int, ...], ts: int) -> str`: after the bar at ts:
    `"chart"` when the chart swept it and a correlate has not, `"correlate"` when a correlate
    swept it and the chart has not, else `""`.

- [ ] **Step 1: Write the failing tests**: `test_only_the_chart_sweeping_marks_a_possible_smt`,
  `test_only_the_correlate_sweeping_marks_the_reverse_case`,
  `test_an_inverted_correlate_answers_with_the_opposite_side`,
  `test_swings_have_no_counterpart`.
- [ ] **Step 2:** `pytest tests/indicator/test_sweeper.py`; expected: the four fail.
- [ ] **Step 3: Implement** both functions (match on `(kind, name[:-2], ready_ts)`).
- [ ] **Step 4:** `pytest tests/indicator/test_sweeper.py`; expected: all pass.
- [ ] **Step 5: Commit** `"Liquidity Sweeper: the correlated market's sweeps"`; push.

### Task 3: Replay test of the liquidity tables

**Files:**
- Create: `tests/replay/__init__.py`, `tests/replay/conftest.py`, `tests/replay/expected.py`,
  `tests/replay/test_liquidity_tables.py`

**Interfaces:**
- Consumes: `sweeper_levels`, `liquidity_table` (Task 1); `load_cached_1m(Path("data"),
  "vantage", symbol)` (`po3bt.cfd.patterns`, the data is tracked in git).
- Produces (for Task 6):
  - `conftest.py`: session fixtures `nq_1m`, `dow_1m`, `spx_1m` = the cached 1m bars from
    2026-11-15 18:00 NY to 2026-12-08 17:00 NY; the module skips when `data/vantage` is missing.
  - `expected.py`: `TABLES: dict[tuple[str, str], Table]`, `TOLERANCE = {"NAS100ft": 4.0,
    "DJ30ft": 2.0}`, `OFFSET_RANGE = {"NAS100ft": (-0.5, 4.0), "DJ30ft": (-52.0, -44.0)}` (their
    price minus ours), `KNOWN_DIFFS: dict[tuple[str, str, str], str]` ((symbol, day, cell) ->
    reason; starts empty), helper `ny_ts(day: str, hhmm: str) -> int` (an hour >= 18 is the
    evening before).
  - `Table(as_of: str, cells: dict[str, tuple[float, str | None]])`: cell names `"PD H"` etc.;
    the second value is the taken time, `"-"` for untaken by `as_of`, `None` for not shown.

The values (prices as printed: MNQ for NAS100ft, IC Markets Dow for DJ30ft):

| symbol, day, as_of | cells (price, taken) |
|---|---|
| NAS100ft 2026-11-27, 06:45 | LO M H 26864.50 None; LO M L 26695.75 None; LO A L 26645.25 06:44 |
| NAS100ft 2026-12-03, 07:10 | PD H 27553.75 22:47; PD L 27236.50 18:52; Asia H 27608.50 -; Asia L 27191.50 05:00; LO A H 27530.00 -; LO A L 27341.25 04:00; LO M H 27444.50 -; LO M L 27176.25 06:32; London H 27530.00 -; London L 27087.75 07:09; LO D H 27329.25 -; LO D L 27087.75 07:09 |
| NAS100ft 2026-12-08, 13:00 | PD H 27120.00 -; PD L 26374.75 -; Asia H 26724.75 04:01; Asia L 26411.50 -; LO A H 26711.50 04:01; LO A L 26638.50 04:54; LO M H 26743.50 09:46; LO M L 26595.50 05:42; London H 26743.50 09:46; London L 26586.50 08:33; LO D H 26694.75 07:00; LO D L 26586.50 08:33; AM A H 26720.25 09:43; AM A L 26630.75 08:30; AM M H 26820.50 -; AM M L 26544.25 10:41; NY AM H 26820.50 -; NY AM L 26482.00 -; AM D H 26670.50 12:41; AM D L 26482.00 -; PM A H 26723.75 -; PM A L 26495.75 - |
| DJ30ft 2026-12-08, 09:33 | PD H 50933.20 -; PD L 50327.40 19:00; PPD H 51411.40 -; PPD L 50636.20 18:00; PW H 51436.50 -; PW L 50616.40 18:00; Asia H 50554.50 03:55; Asia L 50319.50 -; LO A H 50562.00 04:00; LO A L 50463.00 05:34; LO M H 50578.50 09:32; LO M L 50479.50 05:32; London H 50578.50 09:32; London L 50420.00 -; LO D H 50544.00 07:00; LO D L 50420.00 -; AM A H 50544.50 09:27; AM A L 50472.00 08:49 |

- [ ] **Step 1: Write the tests** (parametrized over `TABLES`):
  - `test_the_day_offset_is_in_the_expected_range`: offset = median(their price - ours) over the
    table's cells, inside `OFFSET_RANGE[symbol]`.
  - `test_every_level_matches_the_screenshot_after_the_offset`: `abs(theirs - offset - ours) <=
    TOLERANCE[symbol]` for every cell not in `KNOWN_DIFFS`.
  - `test_every_taken_time_matches_within_a_minute`: shown times: `abs(ours - ny_ts(...)) <= 60`;
    `"-"`: ours is -1 or `>= ny_ts(as_of) - 60`.
  - `test_known_differences_still_differ`: each `KNOWN_DIFFS` cell still fails its check (so a
    fixed rule removes the exception).
- [ ] **Step 2:** `pytest tests/replay/test_liquidity_tables.py`. A failing cell: print the
  bars around it (`/c/tmp/pine_tools/peek_bars.py`). A rule error is fixed in Task 1's code
  with a unit test; a data difference (their feed printed a price ours does not have) goes into
  `KNOWN_DIFFS` with both values in the reason. Expected at the end: all pass.
- [ ] **Step 3: Commit** `"Replay the Po43 liquidity tables on the Vantage bars"`; push.

### Task 4: Engine v2 inputs and Purge & Revert

**Files:**
- Modify (rewrite): `src/po3bt/cfd/matrix.py`
- Test (rewrite): `tests/cfd/test_matrix.py`

**Interfaces:**
- Consumes: `sweeper_levels`, `untaken`, `cycle_frame`, `correlate_sweeps`, `smt_mark`
  (Tasks 1-2); `last_swings`, `order_flow` (`po3bt.cfd.setup`); `smt_series`,
  `smt_signal_series`, `SMT_GROUPS` as today.
- Produces:
  - `MatrixCfg(confirm: str = "first", swing_n: int = 1, stop_atr: float = 0.15,
    smt_lookback: int = 10, gap_bars: int = 2, sessions: tuple[str, ...] = ("LO", "AM", "PM"))`;
    confirm in `first | mss | reclaim | cisd`; `key() -> str` (e.g. `"first"`).
  - `MatrixInputs(bars: pd.DataFrame, levels: list[Level], cycles: pd.DataFrame,
    flow: np.ndarray, macro: np.ndarray, atr: np.ndarray, smt: dict[str, np.ndarray],
    corr_swept: list[tuple[int, ...]])`.
  - `build_matrix_inputs(chart_1m: pd.DataFrame, corr_1m: Sequence[pd.DataFrame] = (),
    inverted: Sequence[bool] = (), kind: str = "index") -> MatrixInputs`: with no correlates
    the SMT arrays are zeros. `macro` = NY minute of the hour in [45, 60) or [0, 15) inside
    02:30-16:00; `atr` = the rolling mean of the 1m true range over 14 bars (min_periods 1).
  - `SETUP_COLUMNS = ("decision_ts", "dir", "setup", "label", "level", "depth", "sweep_ts",
    "extreme", "extreme_ts", "stop", "invalid_ts", "gap_ts", "limit_edge", "limit_ce", "t1",
    "t1_name", "t2", "t2_name", "phase", "macro", "flow", "smt", "level_smt")`; `setup` in
    `purge | sweep`.
  - `find_matrix_setups(m: MatrixInputs, cfg: MatrixCfg = MatrixCfg()) -> pd.DataFrame`, both
    setup types, by `decision_ts`.
  - `select(setups: pd.DataFrame, setup: str, smt: str, phase: str, order_flow: bool)
    -> pd.DataFrame`: smt `"30m+"` keeps `smt == "30m+"`, `"any"` keeps `smt != ""`, `"none"`
    keeps all; phase `"AM"` keeps `phase in ("A", "M")`; order_flow keeps `flow == dir`.

Purge & Revert rules (spec 2 plus the replays):
- For each 90m cycle C in `cfg.sessions` with a previous cycle P on the same trading day: the
  first bar of C beyond P's high (short) or low (long) is the purge (`sweep_ts`, `level` = P's
  level name, e.g. `"AM A H"`). From it to C's last bar, track the extreme and confirm at a 1m
  close: `mss` = beyond the last swing (`last_swings(high, low, swing_n)` at the bar before the
  purge); `reclaim` = back inside P's level; `cisd` = beyond the open of the first bar of the
  run of consecutive closes against the trade (close > open for a short) that ends at or before
  the extreme bar; `first` = the earlier of mss and reclaim.
- On confirmation at bar j: `decision_ts = ts[j] + 60`; `stop = extreme + d_away * stop_atr *
  atr[j]` (above for a short); `invalid_ts` = the first later bar of C beyond the stop, -1 none.
  After an invalidation the side re-arms: the extreme continues from that bar, the swing is the
  last one before it, and the next confirmation emits another setup.
- Targets: `untaken(levels, ts[j], side)` (TARGET_KINDS) beyond `close[j]` in the trade's
  direction; T1 the nearest, T2 the next; equal prices merge into one target whose name joins
  the names with `" · "` in ROWS order.
- Entry gap: the newest 3-bar FVG of the trade's side whose third bar k is in
  `[sweep + 2, j + gap_bars]`: long when `low[k] > high[k-2]` (edge = `low[k]`), short when
  `high[k] < low[k-2]` (edge = `high[k]`); `limit_ce` = the gap's middle; `gap_ts = ts[k] + 60`;
  none: NaN limits, `gap_ts = -1`.
- Tags: `label` = C's label; `phase` = the 30m third of C holding the extreme bar (A / M / D);
  `macro = macro[extreme bar]`; `flow = flow[sweep]`; `smt` = `"30m+"` when the 30m+ group has
  the trade's SMT within `[sweep - smt_lookback, min(j, sweep + smt_lookback)]`, else `"any"` for
  the any group, else `""`; `level_smt` = `smt_mark(P's level, ...) == "chart"` at the purge.
  `depth` = `abs(extreme - P's price)`.

- [ ] **Step 1: Write the failing tests** (synthetic 1m bars on one NY day built with the Task 1
  helper; no correlates):
  - `test_purge_and_revert_confirms_at_the_first_of_mss_and_reclaim`: the reclaim comes first;
    decision at its close, extreme = the purge leg's high, T1 = the previous cycle's low.
  - `test_mss_only_waits_for_the_close_below_the_swing`.
  - `test_cisd_is_a_close_through_the_open_of_the_run_into_the_high`.
  - `test_no_confirmation_before_the_cycle_ends_is_no_setup`.
  - `test_an_invalidated_purge_re_arms_and_fires_again`.
  - `test_the_stop_is_the_extreme_plus_the_atr_buffer`.
  - `test_targets_skip_30m_and_swing_levels`: a 30m low between the entry and the cycle low is
    not T1.
  - `test_the_entry_limit_is_the_reclaim_gaps_near_edge_or_middle`; `..._none_without_a_gap`.
  - `test_the_phase_is_the_30m_third_of_the_cycle_holding_the_extreme`.
  - `test_select_filters_smt_phase_and_order_flow`.
- [ ] **Step 2:** `pytest tests/cfd/test_matrix.py`; expected: fail (old API).
- [ ] **Step 3: Implement** inputs, the P&R part of the bar loop, targets, entries, tags,
  `select`. Keep the module docstring's setup descriptions, updated to v2.
- [ ] **Step 4:** `pytest tests/cfd/test_matrix.py`; expected: pass.
- [ ] **Step 5: Commit** `"Matrix engine v2: inputs from the Sweeper, Purge & Revert"`; push.

### Task 5: Sweep Reversal and failed levels

**Files:**
- Modify: `src/po3bt/cfd/matrix.py`
- Test: `tests/cfd/test_matrix.py`

**Interfaces:**
- Consumes: Task 4's loop, columns and helpers.
- Produces: `setup == "sweep"` rows in `find_matrix_setups`.

Rules (spec 2):
- Every level of the book (all kinds, plus failed levels) has a state: untapped -> armed when a
  bar trades beyond it inside a cycle of `cfg.sessions` (a sweep outside them kills the level)
  -> a 1m close back inside emits the setup (`sweep_ts` = the arming bar, `level` = the name,
  `depth` = `abs(extreme - price)`) and the level is live -> a later bar beyond the setup's stop
  invalidates it and re-arms the level with that bar's extreme. A 15m close beyond
  (`purged_ts`) kills the level; the end of the session block holding the sweep (LO 07:00,
  AM 11:30, PM 16:00) kills armed and live levels.
- Levels of one side at the same price swept by the same bar make one setup (merged names).
- Failed levels: every invalidation of any setup (purge or sweep) at bar k adds
  `Level("Failed H" | "Failed L", "failed", side, high[k] | low[k], ts[k], ts[k] + 60,
  session block end, -1, -1, day)`, tracked by the loop like any level; never a target.
- Stop, targets, entry gap, tags as in Task 4 (`label` = the cycle of the decision bar;
  `level_smt` = `smt_mark(level, ...) == "chart"` at the sweep; False for failed levels).

- [ ] **Step 1: Write the failing tests**:
  - `test_a_swept_level_stays_armed_until_a_close_back_inside`: reclaimed 12 bars later.
  - `test_a_15m_close_beyond_kills_the_armed_level`.
  - `test_the_session_end_disarms_a_sweep`.
  - `test_a_level_fires_again_only_after_its_setup_is_invalidated`.
  - `test_an_invalidated_setup_leaves_a_failed_level_that_can_be_swept`: the Dow Dec. 8 shape
    (long invalidated at bar k, bar k + 3 trades below `low[k]` and closes above it -> a long
    `"Failed L"` sweep at that close).
  - `test_equal_levels_make_one_setup_with_merged_names`.
- [ ] **Step 2:** `pytest tests/cfd/test_matrix.py`; expected: the new tests fail.
- [ ] **Step 3: Implement** the level states and failed levels in the bar loop.
- [ ] **Step 4:** `pytest tests/cfd/test_matrix.py tests/indicator/test_sweeper.py`; pass.
- [ ] **Step 5: Commit** `"Matrix engine v2: Sweep Reversal and failed levels"`; push.

### Task 6: Replay test of the setups and the fitted defaults

**Files:**
- Modify: `tests/replay/expected.py`, `src/po3bt/cfd/matrix.py` (defaults only)
- Create: `tests/replay/test_setups.py`
- Modify: `runs/vantage/research-notes.md` (the fit)

**Interfaces:**
- Consumes: Task 3's fixtures and helpers; `build_matrix_inputs`, `find_matrix_setups`.
- Produces: `SEEN: list[Seen]` in `expected.py`; `Seen(symbol, day, setup: str | None, dir,
  decision: tuple[str, str], label=None, level=None, t1=None, t1_name=None, t2=None,
  t2_name=None, phase=None, macro=None, extreme=None, entry=None, stop=None, smt=None,
  unasserted: tuple[tuple[str, str], ...] = ())` (field -> reason);
  `KNOWN_MISSES: dict[int, str]` (index into SEEN -> reason; starts empty); `EXTRA_BOUND = 8`.

SEEN (decision windows are label times, NY; prices as printed):

| # | symbol day | setup dir decision | fields |
|---|---|---|---|
| 0 | NAS 11-27 | purge -1 04:20 | label LO M, t1 26645.25 LO A L, extreme 26864.50, entry 26833.00, stop 26868.75, smt True |
| 1 | NAS 12-03 | sweep -1 05:31 | label LO D, level 30m 05:00 H, phase A, t1 27176.25 LO M L, entry 27315.50, smt True |
| 2 | NAS 12-08 | sweep -1 06:19 | label LO D, level 30m 05:00 H, phase M, t1 26411.50 Asia L, t2 26374.75 PD L, entry 26644.50, smt True |
| 3 | NAS 12-08 | None +1 07:08-07:12 | t1_name LO M H |
| 4 | NAS 12-08 | sweep +1 09:16 | label AM M, level AM A L, phase M, macro True, t1 26720.25 AM A H, t2 26743.50 LO M H, entry 26603.75, stop 26601.00, smt True |
| 5 | NAS 12-08 | purge +1 09:34 | label AM M, t1 26720.25 AM A H, t2 26743.50 LO M H, smt True |
| 6 | NAS 12-08 | purge -1 09:57 | label AM M, phase D, macro True, t1 26411.50 Asia L, t2 26374.75 PD L, entry 26710.50, smt False |
| 7 | NAS 12-08 | None +1 10:41-11:09 | phase D, macro True, t1 26820.50 AM M H, t2 27120.00 PD H, entry 26529.25, smt True |
| 8 | DJ30 12-08 | purge +1 08:52 | label AM M, phase A, macro True, t1 50544.50 AM A H, t2 50578.50 LO M H, entry 50478.00, stop 50461.92, smt True |
| 9 | DJ30 12-08 | sweep +1 09:01 | label AM M, level Failed L, phase M, macro True, t1 50544.50 AM A H, extreme 50442.50, entry 50462.00, stop 50440.49, smt True |
| 10 | DJ30 12-08 | purge -1 09:30 | label AM M, phase M, t1 50420.00 London L, t2 50319.50 Asia L, entry 50536.20, stop 50581.39, smt True |

A single time means +/- 2 minutes; offsets and tolerances from Task 3 (the day's fitted offset).

- [ ] **Step 1: Fit the stop buffer** with a script under `/c/tmp/pine_tools/`: for SEEN rows
  with a stop, buffer = `abs(their stop - their extreme)` where the extreme is theirs or ours
  plus the offset; f = median(buffer / atr at our decision). Set `MatrixCfg.stop_atr` to f
  rounded to 0.05; record the per-setup values and f in the research notes.
- [ ] **Step 2: Write the tests**:
  - `test_every_seen_setup_is_found` (parametrized over SEEN minus KNOWN_MISSES): one of ours
    with the same symbol, dir, setup (when given) and `decision_ts` in the window.
  - `test_the_found_setups_match_the_screenshot` (same params): every given field matches:
    names by membership in our `" · "`-joined name; prices within the tolerance after the
    offset; `entry` against `limit_edge` (or `limit_ce` when that is the closer: reported which);
    `smt` against `smt != ""`. A field may be listed in `Seen.unasserted` with a reason when
    the data cannot show it (e.g. their 30s entries).
  - `test_extra_setups_per_session_stay_bounded`: unmatched setups per (day, session block,
    setup type) on the replay days `<= EXTRA_BOUND`; the test prints them.
- [ ] **Step 3:** `pytest tests/replay/test_setups.py`. For each failure: inspect the bars; a
  rule error is fixed in Tasks 4-5 code with a unit test (and Task 3 kept green); a feed
  difference goes into `KNOWN_MISSES` / `unasserted` with the evidence. The confirm default
  stays `first` unless `mss` or `reclaim` finds more SEEN rows (record the counts per mode in
  the research notes either way). Expected at the end: all pass.
- [ ] **Step 4:** the full suite `pytest` with
  `--deselect tests/sim/test_backtest.py::test_coverage_counts_the_repeated_dst_hour_once
  --deselect tests/test_jobs.py::test_live_lock_raises_job_busy_and_stop_job_ends_it`; pass.
- [ ] **Step 5: Commit** `"Replay the Po43 setups; fit the stop buffer"`; push.

### Task 7: Backtest v2 and the write-up

**Files:**
- Modify: `src/po3bt/cfd/matrix_report.py`, `docs/cfd.md`, `runs/vantage/research-notes.md`
- Create: `tests/cfd/test_matrix_report.py`; outputs under `runs/vantage/matrix/cost1x|cost2x`

**Interfaces:**
- Consumes: `find_matrix_setups`, `select`, `MatrixCfg` (Tasks 4-6); `manage_trade`,
  `SetupCfg` (`po3bt.cfd.setup`); `evaluate_trades`, `summary`, `breakdown` as today.
- Produces:
  - `MatrixVariant(setup: str, confirm: str, smt: str, phase: str, order_flow: bool,
    entry: str)`, `key()`; `matrix_grid() -> list[MatrixVariant]`: purge = confirm (first, mss,
    reclaim) x smt (any, 30m+, none) x phase (any, AM) x flow (off, on) x entry (edge, market)
    = 72; sweep (confirm first) = 24.
  - `_trades(setups, entry: str, mode: str, candles, cost) -> pd.DataFrame` (start_ts, r, dir,
    exit_reason, tags): every trade through `manage_trade` with `SetupCfg(cost=cost,
    t1_share=0.5 (plan) | 1.0 (2R), entry_window_s=1800, max_hold_s=4 * 3600)`. Edge entries:
    `limit_edge` from `gap_ts` (no gap: missed); market: from `decision_ts`. 2R: T1 = the entry
    reference (the limit, or the open of the bar at `decision_ts`) + 2 x its distance to the
    stop, no T2.
  - `_baseline(setups, entry, mode, candles, cost, seed=0)`: seeded random directions, market
    entries at the variant's start time, the same stop and target distances.
- The report header says "exploratory: the holdout was seen by earlier runs" (spec 4) and lists
  the grid before the numbers.

- [ ] **Step 1: Write the failing tests**: `test_matrix_grid_has_96_variants`,
  `test_edge_entries_without_a_gap_are_missed`, `test_2r_targets_twice_the_risk_from_the_limit`,
  `test_the_baseline_keeps_the_distances_and_flips_some_directions`.
- [ ] **Step 2:** `pytest tests/cfd/test_matrix_report.py`; expected: fail.
- [ ] **Step 3: Implement** the variants, `_trades`, `_baseline` and the run loop (one
  `find_matrix_setups` per symbol and confirm mode, then `select` per variant).
- [ ] **Step 4:** `pytest tests/cfd/`; pass. Then run `python -m po3bt.cfd.matrix_report --out
  runs/vantage/matrix/cost1x` and `--cost-mult 2 --out runs/vantage/matrix/cost2x`.
- [ ] **Step 5: Write up**: `research-notes.md` (the replay match table, the fit, the backtest
  numbers against the baseline, whatever they are), `docs/cfd.md` (the Sweeper, engine v2, the
  replay tests, the report). Full suite as in Task 6 Step 4. Commit `"Backtest the Matrix
  setups v2 on the Vantage indices"`; push.
