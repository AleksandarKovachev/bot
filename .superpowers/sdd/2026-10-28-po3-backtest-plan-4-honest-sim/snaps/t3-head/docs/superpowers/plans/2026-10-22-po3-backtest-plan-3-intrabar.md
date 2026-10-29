# PO3 Polymarket Backtester — Plan 3 (mode 2: intrabar replay)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a second decision mode that replays each market window minute by minute and bets on **this**
window at the first minute k ≤ N where the signal fires on the still-forming candle. It is priced from the quote
at that minute and reported with how fresh that quote was.

**Architecture:**
- `forming_bar` builds a timeframe's partial bar from the 1m candles before the decision time.
- An `IntrabarSource` per indicator timeframe reads one signal at a decision time from the closed bars plus that
  forming bar:
  - signal A here;
  - SMT in Task 5, through Plan 2's non-mutating `SmtEngine.peek`.
- `first_signal` walks minutes 1..N and combines the timeframes with the same any/all/at-least rule as mode 1.
  The rule is shared through `combine_dirs`.
- Mode 1 is unchanged. Its vectorised closed-bar path and mode 2's forming-bar path are tied together by tests:
  at a minute where a timeframe bar has just closed, both give the same reading. This replaces the spec's "one
  event-driven code path" with an equivalence test. Ruling: same results, mode 1 keeps its speed.

**Tech Stack:** as Plan 1. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-21-polymarket-candle-backtest-design.md` §6.0, §8 (mode 2), §9 and
§11 phase 4. Plan 1's ledger is at `docs/superpowers/plans/2026-10-21-po3-backtest-plan-1-mvp-ledger.md`.

## Global Constraints

- Python **3.12**, managed by `uv`. From a fresh clone: `uv sync`, then `uv run pytest`, then
  `uv run streamlit run app/streamlit_app.py`.
- **No git commits, branches, worktrees, stashes or pushes by tooling.** The owner commits manually.
  Every "Checkpoint" step only lists the changed files.
- All session, hour and weekday logic is in **`America/New_York`** via `zoneinfo`, DST-correct.
- Only public, unauthenticated APIs. No new dependencies.
- Labels come only from Polymarket `outcomePrices`. Fees come from the market's schedule (Plan 1).
- **Entry rule (spec §8):**
  - The last prices-history point at or before the end of minute k, for the chosen outcome (Down = 1 − Up), + premium, capped at 0.99.
  - Skip if there is no point within 120 s or the price is above the cap.
- At most one bet per window, held to resolution. Fixed stake.
- **No lookahead:** a decision at `t0 + 60k` uses only 1m candles with `ts < t0 + 60k`.
- **This plan runs in parallel with Plan 2** (`2026-10-22-po3-backtest-plan-2-smt.md`) in the same working tree.
  - A task edits only the files its **Files** block lists.
  - **Plan 2 owns:**
    - `src/po3bt/indicator/cycles.py`, `src/po3bt/indicator/smt.py`, `src/po3bt/signals/smt_signal.py`, `src/po3bt/signals/confluence.py`, `src/po3bt/parity.py`;
    - `docs/parity.md` and both copies of `ICT PO3.txt`;
    - their tests: `tests/indicator/test_cycles.py`, `tests/indicator/test_smt.py`, `tests/signals/test_smt_signal.py`, `tests/signals/test_confluence.py`, `tests/parity/`.
  - **Shared files:** `src/po3bt/settings.py`, `src/po3bt/sim/backtest.py`, `src/po3bt/stats/metrics.py`,
    `src/po3bt/ui_model.py`, `app/streamlit_app.py`, `README.md`, `tests/fixtures/synthetic_cache.py`,
    `tests/sim/test_backtest.py`, `tests/test_ui_model.py`, `tests/test_app.py`, `tests/test_settings.py`,
    `tests/stats/test_metrics.py`. Only the tasks marked **[shared]** edit them, and the controller never
    runs two [shared] tasks at once.
  - **Cross-plan order:**
    - Plan 2 Task 6 starts only after Task 3 here.
    - Plan 2 Task 7 starts only after Task 4 here.
    - Task 5 here starts only after Plan 2 Task 7.
- Tests always run in the **foreground** (never in the background). Leave no processes running.
  - A full-suite failure confined to Plan 2's files is reported, not fixed.
  - Use `export PATH="/c/Users/aleksandarnikolaev/AppData/Roaming/Python/Python39/Scripts:$PATH"` before `uv`.

## Review Focus

1. **Missing 1m candles inside a window** (exchange gaps).
   - A forming bar is built from the minutes present.
   - A timeframe with no minute yet in its forming bar is missing at that minute.
   - A window where every minute had every timeframe missing is `no_data`.
   - → Tasks 1, 3.
2. **`max_minute` outside 1..window−1** (for example 5 on a 5m market).
   - A betting minute must leave part of the window, so the setting is clamped to `window_minutes − 1` and rejected below 1.
   - → Task 3.
3. **Sparse quotes inside the window.**
   - No point within 120 s of minute k is `no_price`.
   - A quote older than 60 s is still used, but it is reported as the bet's `entry_age_s`, and the UI calls the result approximate when such bets are common.
   - → Tasks 3, 4.
4. **Lookahead through the forming bar.** A candle at or after `t0 + 60k`, chart or correlate, must not change a bet decided at minute k. → Tasks 3, 5.
5. **A timeframe bar that closes exactly at the decision time** (always on 1m, and a 5m bar at minute 5 of a 15m window). Its reading must equal mode 1's closed-bar series. → Tasks 2, 5.

---

### Task 1: Forming bar and a shared combine rule

**Files:**
- Create: `src/po3bt/sim/forming.py`
- Modify: `src/po3bt/signals/combine.py`
- Test: `tests/sim/test_forming.py`, `tests/signals/test_combine.py`

**Interfaces:**
- Consumes: `po3bt.data.bars.resample`, `TF_SECONDS`.
- Produces:
  - `@dataclass(frozen=True) class MinuteArrays`: `ts`, `open`, `high`, `low`, `close` (numpy arrays). Built by `MinuteArrays.from_frame(df_1m: pd.DataFrame) -> MinuteArrays`.
  - `@dataclass(frozen=True) class PartialBar`: `ts: int` (bar open), `open`, `high`, `low`, `close: float`, `n_minutes: int`, `closed: bool`.
  - `forming_bar(m: MinuteArrays, tf_secs: int, decision_ts: int) -> PartialBar | None`.
    - The bar is the one with `ts = (decision_ts - 60) // tf_secs * tf_secs`, aggregated over the minutes with `bar ts <= minute ts < decision_ts`.
    - It returns None when no minute is in range.
    - `closed` is `ts + tf_secs == decision_ts`.
    - A `decision_ts` that is not a multiple of 60 raises ValueError.
  - `combine_dirs(dirs: Mapping[str, int | None], rule: str, n: int) -> tuple[int, list[str], str]`.
    - None means missing; every timeframe missing gives `"no_data"`.
    - Otherwise it applies exactly `decide_arrays`' conflict/any/all/atleast rules, with `fired` ordered by timeframe length.
    - `decide_arrays` now calls it. Its signature and behaviour are unchanged; Plan 2's confluence depends on them.

- [ ] **Step 1: Write the failing tests.**
  - `test_partial_bar_equals_resample_of_truncated_minutes` (parametrized over 1m/3m/5m/15m/1h and several decision minutes).
  - `test_closed_flag_only_at_bar_end`.
  - `test_gap_minutes_are_skipped_and_none_when_empty`.
  - `test_decision_ts_must_be_a_minute`.
  - `test_combine_dirs_matches_decide_arrays`: every combination of 3 TFs in {missing, 0, +1, −1} × the three rules.
  - All existing `test_combine.py` tests still pass.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.** `forming_bar` uses `searchsorted` on `m.ts`; there is no per-call DataFrame.
- [ ] **Step 4: Run them and see them pass.**
- [ ] **Step 5: Checkpoint.**

---

### Task 2: Intrabar source for signal A

**Files:**
- Create: `src/po3bt/signals/intrabar.py`
- Test: `tests/signals/test_intrabar.py`

**Interfaces:**
- Consumes:
  - Task 1 (`MinuteArrays`, `PartialBar`, `forming_bar`).
  - `po3bt.signals.mid_reaction` (`MidReactionCfg`, `mid_reaction`, `mid_reaction_series`).
  - `po3bt.indicator.po3` (`po3_series`, `auto_mult`, `dr_low_for`, `bands_in`).
- Produces:
  - `@dataclass(frozen=True) class TfReading`: `dir: int`, `detail: dict[str, object]`.
    - Mid: `{"kind": str | None, "mid": float}`.
    - SMT (Task 5): `{"cycles": str, "line": SmtLine | None}`.
  - `class IntrabarSource(Protocol)`: attribute `tf: str`, and `at(self, decision_ts: int) -> TfReading | None`.
    - None means no data at that minute.
    - Callers pass non-decreasing `decision_ts`. Task 5's SMT source relies on it, and both sources raise ValueError if it goes backwards.
  - `class MidReactionIntrabar` implements `IntrabarSource`, with `__init__(self, tf: str, bars: pd.DataFrame, minutes: MinuteArrays, cfg: MidReactionCfg, po3: str | int = "Auto", dr_width: str = "Auto")`. Here `bars` are the closed TF bars of the whole loaded range.

Rules:
- **Data.** `at` builds `forming_bar`. When there is none, it returns None.
- **Grid.** The grid comes from the last closed bar with `ts < partial.ts`, using its close and its `po3_series` value. That is the same "grid of the previous bar" rule as `mid_reaction_series`.
- **Reaction.** `mid_reaction` runs on the partial bar's open/high/low/close.
- **No previous bar** gives `TfReading(0, {"kind": None, "mid": nan})`.
- `po3_series` is computed once in `__init__` over `bars`. That is safe because a bar's PO3 depends only on that bar and the bars before it.

- [ ] **Step 1: Write the failing tests.**
  - `test_closed_partial_equals_mid_reaction_series`. At every decision ts that closes a bar, `at(...)` equals that bar's row in `mid_reaction_series` (dir, kind, mid). Run it over a 2-day random walk for 1m/5m/15m.
  - `test_forming_reaction_fires_before_close`. The bar touches the mid at minute 2 and is back above at minute 3. It fires at minute 3 even though the closed bar would close below.
  - `test_missing_minutes_give_none`.
  - `test_going_backwards_raises`.
- [ ] **Steps 2–5:** run them and see them fail, implement, run them and see them pass, Checkpoint.

---

### Task 3 [shared]: Mode 2 in the backtest

**Files:**
- Create: `src/po3bt/sim/intrabar.py`
- Modify:
  - `src/po3bt/settings.py`;
  - `src/po3bt/sim/backtest.py`;
  - `src/po3bt/sim/fees.py`;
  - `tests/sim/test_backtest.py`;
  - `tests/sim/test_fees.py`;
  - `tests/test_settings.py`;
  - `tests/fixtures/synthetic_cache.py`, only if intrabar quotes are needed.
- Test: `tests/sim/test_intrabar.py`

**Interfaces:**
- Consumes: Tasks 1–2; Plan 1's `run_backtest`, `entry_price` and `_points_by_slug`.
- Produces:
  - **New `BacktestSettings` fields:** `mode: str = "after_close"` (one of `("after_close", "intrabar")`) and `max_minute: int | None = None`. Add a `__post_init__` that rejects an unknown mode and `max_minute < 1`.
  - `max_minute_for(s: BacktestSettings) -> int`, in `sim/intrabar.py`. The default is `window_minutes // 2`: 5m → 2, 15m → 7, 1h → 30. Ruling: the spec leaves N to the builder, and half the window leaves time for the move. The value is always clamped to `window_minutes − 1`.
  - `@dataclass(frozen=True) class IntrabarDecision`: `minute: int` (0 when there is no signal), `dir: int`, `fired: list[str]`, `readings: dict[str, TfReading]`, `reason: str`.
  - `first_signal(sources: Sequence[IntrabarSource], t0: int, max_minute: int, rule: str, n: int) -> IntrabarDecision`.
    - For `k = 1..max_minute`, read every source at `t0 + 60k`, then `combine_dirs`. The first `"signal"` wins.
    - Otherwise the reason is `"conflict"` if any minute conflicted, else `"no_data"` if every minute was no_data, else `"none"`.
  - `entry_quote(points, decision_ts, direction, premium, cap=0.99, max_age=120) -> tuple[float, int] | None`, in `fees.py`. It returns `(price, age_s)`, and `entry_price` becomes a wrapper with unchanged behaviour.
  - **New bet columns, in both modes:** `decision_ts` (int64; t0 in mode 1), `minute` (int64; 0 in mode 1) and `entry_age_s` (int64).

Rules for `mode == "intrabar"`:
- Sources: one `MidReactionIntrabar` per `s.tfs`, built from the same warm-up-loaded candles as mode 1.
- Per window, in order:
  1. unresolved;
  2. fee_unknown;
  3. `first_signal`, whose non-signal reasons are counted as in mode 1;
  4. filters on t0;
  5. `entry_quote` at `t0 + 60 * minute`;
  6. the cap;
  7. the bet.
- `kind`/`mid` come from the largest fired TF's reading. Holdout is still by t0.
- Mode 1 output is identical to today's, apart from the three new columns.

- [ ] **Step 1: Write the failing tests.**
  - `test_first_signal_takes_first_minute`.
  - `test_first_signal_reason_aggregation`.
  - `test_max_minute_default_and_clamp`.
  - `test_settings_reject_bad_mode_and_minute`.
  - `test_entry_quote_returns_age` and `test_entry_price_unchanged`.
  - `test_intrabar_bets_this_window_at_minute_k`, on the synthetic cache. Add intrabar price points if the fixture lacks them.
  - `test_intrabar_lookahead`. Perturbing every 1m candle with `ts >= decision_ts` of a chosen bet, and every quote after it, leaves that bet (dir, minute, entry) unchanged.
  - `test_intrabar_prefix_invariance`. Truncating after a bet's decision_ts leaves every earlier decision unchanged.
  - `test_one_minute_tf_matches_mode_1_reading_on_closed_bars`.
  - `test_mode_1_unchanged`. The Plan 1 golden run stays identical apart from the new columns.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them and the full suite, and see them pass.** Then measure mode 2 on 180 days of synthetic 5m markets with tfs 1m+5m and the default N, and record the time (budget: under 120 s).
- [ ] **Step 5: Checkpoint.**

---

### Task 4 [shared]: UI for mode 2

**Files:**
- Modify: `src/po3bt/ui_model.py`, `app/streamlit_app.py`, `README.md`, `tests/test_ui_model.py`, `tests/test_app.py`.

**Interfaces:**
- Consumes: Task 3 settings and bet columns.
- Produces:
  - Form keys `mode` and `max_minute`.
  - `stale_quote_share(bets: pd.DataFrame) -> float`: the share of bets with `entry_age_s > 60`.
  - `APPROX_WARN_ABOVE = 0.2`.

- [ ] **Step 1: Write the failing tests.**
  - `test_settings_from_form_maps_mode`: `max_minute` is passed only in intrabar mode and defaults per duration.
  - `test_describe_settings_mentions_mode`.
  - `test_stale_quote_share`.
  - App tests:
    - The "Decision mode" radio shows the minute input only for Intrabar, bounded to 1..window_minutes−1.
    - The trades table shows "Minute" and "Quote age (s)".
    - The drill-down draws a vertical line at the decision minute.
    - With more than 20% stale quotes it shows the info "Entry prices are approximate: X% of bets use a quote older than 60 s".
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.** README: a "Decision modes" section covering after close versus intrabar, what N means, and the quote-age caveat.
- [ ] **Step 4: Run the tests and the full suite, and see them pass.** Run the app once headless to check that it starts. Leave no process running.
- [ ] **Step 5: Checkpoint.**

---

### Task 5 [shared]: SMT and confluence in intrabar mode

Starts only after Plan 2 Task 7 is complete. Plan 2 provides:
- `SmtEngine.step`/`peek`, `SmtStep` and `SmtLine` in `po3bt.indicator.smt`;
- `align_correlates`, `smt_series` and `CORRELATES`;
- `SmtCfg`, `smt_dir` and `smt_signal_series` in `po3bt.signals.smt_signal`;
- settings `signal`, `smt`, `smt_tfs`, `smt_rule`, `smt_rule_n` and `confluence_k`;
- bet columns `signal`, `cycles`, `overlap` and `smt_x1..y2`;
- a `ValueError` for intrabar mode with a non-mid signal, and the UI caption and Run block for it.

**Files:**
- Modify:
  - `src/po3bt/signals/intrabar.py`;
  - `src/po3bt/sim/intrabar.py`;
  - `src/po3bt/sim/backtest.py`;
  - `src/po3bt/ui_model.py`;
  - `app/streamlit_app.py`;
  - `tests/signals/test_intrabar.py`;
  - `tests/sim/test_intrabar.py`;
  - `tests/sim/test_backtest.py`;
  - `tests/test_app.py`;
  - `tests/test_ui_model.py`.

**Interfaces:**
- Produces:
  - `class SmtIntrabar` implements `IntrabarSource`, with `__init__(self, tf: str, chart_bars: pd.DataFrame, corr_bars: Sequence[pd.DataFrame], minutes: MinuteArrays, corr_minutes: Sequence[MinuteArrays], cfg: SmtCfg)`.
  - `first_confluence(a_sources, b_sources, t0, max_minute, a_rule, a_n, b_rule, b_n) -> IntrabarDecision`.

Rules for `SmtIntrabar.at(decision_ts)`:
1. Build the chart's partial bar. With none, return None.
2. `step` the engine through every closed chart bar with `ts < partial.ts` not yet stepped. Use correlate values from `align_correlates(chart_bars, corr_bars)`, computed once.
3. If `partial.closed`, `step` that bar too and read that step.
4. Otherwise build each correlate's partial bar, falling back to its last aligned value when it has no minute yet (Pine keeps the last value), then `peek`.
5. The reading is `smt_dir(step, tf_secs, cfg)`, i.e. `TfReading(dir, {"cycles": "+".join(cycles), "line": line})`.

`first_confluence`:
- A minute is a signal when A's and B's combined readings at that minute are both signals in the same direction. Opposite directions are a conflict at that minute.
- Ruling: `confluence_k` applies to mode 1 only. In intrabar mode A and B must agree at the same minute, and the UI hides K in this mode.

Remove Plan 2's intrabar ValueError and the UI block.

- [ ] **Step 1: Write the failing tests.**
  - `test_smt_intrabar_closed_minutes_equal_smt_signal_series`.
  - `test_smt_fires_intrabar_before_close`. In a constructed scenario the peek fires at minute 2 and the divergence is gone by the close.
  - `test_smt_intrabar_lookahead`. Perturbing chart and correlate candles at or after decision_ts leaves the bet unchanged.
  - `test_smt_intrabar_backwards_raises`.
  - `test_correlate_without_minute_uses_last_value`.
  - `test_first_confluence_same_minute_agreement`.
  - `test_overlap_in_intrabar_mode`.
  - App: Intrabar is selectable for SMT and Confluence, and K is hidden in intrabar mode.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them and the full suite, and see them pass.** Measure mode 2 SMT on 30 days of synthetic 5m markets with smt_tfs 1m+5m and record the time.
- [ ] **Step 5: Checkpoint.**
