# PO3 Polymarket Backtester — Plan 6 (diagnostics, health checks, reports, profiles, gates)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** every run explains itself, and the finder can search interpretable improvements:

- whether the signal knows the direction, and whether it knows more than the market;
- under which conditions it does;
- whether the run is trustworthy;
- a Markdown report;
- finder profiles (conservative, balanced, aggressive);
- four signal gates (trend, volatility, strength, first touch).

**Architecture:**

- **Causal per-bet features** live in `stats/features.py`. The backtest gates use them, and so
  do the diagnostics, so the two agree.
- **New modules:** `stats/diagnostics.py`, `stats/health.py` and `stats/run_report.py`.
- **Profiles** change the finder's score and filter set, and never its verdict.

**Tech Stack:** as Plans 1-5. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-28-diagnostics-and-profiles-design.md` §A-§F.

**Depends on:**
- Plan 4: fills, `p_boot`, `edge_at`, coverage, the lookahead guard.
- Plan 5: `FinderSpec`, `space`, `evaluate`, `report`, `run_finder`, the finder page.

## Global Constraints

- **All Plan 4 and Plan 5 Global Constraints apply:**
  - uv and PATH;
  - no git by tooling;
  - no new dependencies;
  - foreground tests;
  - no leftover processes;
  - the fill rule;
  - atomic writes.
- **Features are causal.** A feature at `decision_ts` reads only 1m candles with
  `ts < decision_ts`. The lookahead guard covers every gate.
- **Constants:**
  - `VOL_LOOKBACK = 2016`, `VOL_MIN_HISTORY = 504`, `ATR_LENGTH = 14`;
  - `TREND_BARS = 12` (1h bars), `TOUCH_WINDOWS = 3`;
  - `FLAG_Q = 0.10`, `FLAG_MIN_N = 100`.
- **Profiles:** conservative uses z = 2.326, caps {0.55, 0.52} and ×2 minimum bets.
  Balanced uses z = 1.645, caps {0.99, 0.60, 0.55, 0.52} and ×1. Aggressive takes the training
  PnL among candidates with a Wilson lower bound at z = 1.0 above break-even, caps
  {0.99, 0.60} and ×1. **The verdict is identical for every profile.**

## Review Focus

1. **A run too short for `VOL_MIN_HISTORY`.**
   - `vol_bucket` is `"unknown"`, and `vol_filter != "off"` gates those windows. It never
     treats them as `low`.
   - → Tasks 1, 2.
2. **A diagnostics group with n = 0, or a condition with a single group.**
   - p is NaN, it is excluded from the BH adjustment, and nothing crashes.
   - → Task 3.
3. **Strength on SMT-only or baseline bets.** NaN, its bucket is `"n/a"`, and the
   `min_strength` gate ignores those bets. → Tasks 1-3.
4. **The report written while the reports directory is missing, or in a path with spaces.** The directory is created and the path is returned. → Task 5.
5. **An aggressive candidate whose lower bound is below break-even on every fold.** It is
   never picked, and the result is `no_edge` instead of a pick at −inf. → Task 6.

---

### Task 1: Causal bet features and reaction strength

**Files:**
- Create: `src/po3bt/stats/features.py`
- Modify: `src/po3bt/signals/mid_reaction.py` and `src/po3bt/signals/intrabar.py` (the `strength`
  detail), `src/po3bt/sim/backtest.py` (`strength` and `first_touch` bet columns)
- Test: `tests/stats/test_features.py`, `tests/signals/test_mid_reaction.py`,
  `tests/sim/test_backtest.py`, `tests/sim/test_lookahead.py`

**Interfaces:**
- Produces:
  - **The `strength` column.** `mid_reaction_series` gains it (float64): NaN without a signal,
    else `abs(close - band.mid) / (band.hi - band.mid)`. The intrabar reading's `detail` gains
    `"strength"` with the same value.
  - **The `strength` bet column** (float64, after `mid`). It comes from A's largest fired
    timeframe, like `kind` and `mid`, and is NaN without A.
  - **The `first_touch` bet column** (bool, after `strength`). The backtest loop records the
    `decision_ts` of every window whose decision is a signal (before filters and pricing),
    keyed by `(mid, dir)`. A bet is a first touch when no earlier signal on its key fired in
    `(decision_ts − TOUCH_WINDOWS·window_s, decision_ts)`. A bet with NaN `mid` is True.
  - **`features.FeatureSource(candles_1m: pd.DataFrame, duration: str)`:**
    - `.vol_pct(decision_ts: int) -> float`: ATR(`ATR_LENGTH`) / close of the duration bars
      closed by `decision_ts`, as the percentile rank (share ≤ current) among the previous
      `VOL_LOOKBACK` such values. NaN with fewer than `VOL_MIN_HISTORY` previous values.
    - `.htf_trend(decision_ts: int) -> int`: sign(close of the last 1h bar closed by the
      decision − the close `TREND_BARS` bars before). 0 without history.

    It reuses `po3.atr_series` and `bars.resample`.
  - **`features.vol_bucket(p: float) -> str`:** `"unknown"` for NaN, `"low"` for < 1/3,
    `"mid"` for < 2/3, else `"high"`.
  - **`features.trend_rel(trend: int, direction: int) -> str`:** `"flat"` for 0, else
    `"with"` or `"against"`.
  - **`features.warmup_s(duration: str) -> int`:**
    `max((VOL_LOOKBACK + ATR_LENGTH + 1)·WINDOW_S[duration], (TREND_BARS + 1)·3600)`.
  - **`features.add_features(bets: pd.DataFrame, s: BacktestSettings, cache_dir: Path) -> pd.DataFrame`:**
    a copy plus `vol_pct`, `vol_bucket`, `htf_trend` and `trend_rel`. It loads chart candles from
    `min(decision_ts) − warmup_s` to `max(decision_ts)`. Empty bets return the empty frame with
    the four columns.

- [ ] **Step 1: Write the failing tests:**
  - strength on a crafted bar: close 4140 on a band with mid 4131 and hi 4144.5 → `9 / 13.5`;
  - the intrabar detail equals the series row at a closed minute;
  - `vol_pct`:
    - is NaN below 504 history values;
    - is 1.0 for a new maximum ATR and 0.0 for a new minimum, on crafted candles;
  - `htf_trend` with crafted 1h closes;
  - both functions ignore a candle at `ts == decision_ts` with an extreme value;
  - `vol_bucket` edges at exactly 1/3 and 2/3;
  - `first_touch`: on the synthetic cache, a second signal on the same level within 3 windows
    is False;
  - `add_features` on empty and non-empty bets;
  - `test_lookahead`: the `strength` and `first_touch` columns are added to the compared fields.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

### Task 2: Signal gates

**Files:**
- Modify: `src/po3bt/settings.py`, `src/po3bt/sim/backtest.py`, `src/po3bt/presets.py` (if
  `settings_from_dict` needs the new fields; it should not), `tests/fixtures/synthetic_cache.py`
  (only if a gate test needs candles; prefer crafted frames)
- Test: `tests/test_settings.py`, `tests/sim/test_backtest.py`, `tests/sim/test_lookahead.py`

**Interfaces:**
- Produces:
  - **Settings:**
    - constants `TREND_FILTERS = ("off", "with", "against")` and
      `VOL_FILTERS = ("off", "low", "mid", "high")`;
    - fields `trend_filter: str = "off"`, `vol_filter: str = "off"`, `min_strength: float = 0.0`
      and `first_touch_only: bool = False`, appended last;
    - `ValueError` for unknown values and for `min_strength < 0`.
  - **Counts:** `COUNT_KEYS` gains `gated` after `filtered`. The invariant becomes
    `signals == bets + filtered + gated + no_price + no_fill + no_trades + above_cap`.
  - **Gate order:** after `_allowed` and before pricing.
    - `trend_filter` (via `FeatureSource.htf_trend` and `trend_rel`): a `flat` trend is gated
      whenever the filter is on.
    - `vol_filter`: `unknown` is gated whenever the filter is on.
    - `min_strength`: applies only when the bet's `strength` is not NaN.
    - `first_touch_only`: applies only when `mid` is not NaN.
  - **Warm-up:** with a trend or volatility gate on, the candle load extends the warm-up to
    `max(current, features.warmup_s(duration))`. Otherwise it is unchanged.

- [ ] **Step 1: Write the failing tests:**
  - settings validation and the hash;
  - each gate on the synthetic cache:
    - `min_strength` above the WIN bar's strength gates it (`gated == 1`);
    - `first_touch_only` gates a repeat;
    - `vol_filter="low"` on the short fixture gates every signal as unknown;
  - the invariant per gate;
  - warm-up extension only with trend or volatility on (spy on `load_1m`);
  - `test_lookahead`: one parametrisation with all four gates on (`vol_filter="high"`,
    `trend_filter="with"`, `min_strength=0.1`, `first_touch_only=True`) on a crafted long
    cache from `tests/fixtures/finder_cache.py` (Plan 5).
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

### Task 3: Signal diagnostics

**Files:**
- Create: `src/po3bt/stats/diagnostics.py`
- Test: `tests/stats/test_diagnostics.py`

**Interfaces:**
- Consumes: `metrics.day_block_bootstrap`; the bet columns `won`, `entry`, `fee_ps`,
  `start_ts`, `dir`, `strength`, `first_touch`, `session`, `hour`, `weekday`, `kind`, `tfs`
  and `regime`; `add_features` columns `vol_bucket` and `trend_rel`.
- Produces:
  - **`CONDITIONS`:**

    ```python
    CONDITIONS = (
        "vol_bucket", "trend_rel", "strength_bucket", "first_touch",
        "session", "hour", "weekday", "kind", "tfs", "regime",
    )
    ```

    `FLAG_Q = 0.10` and `FLAG_MIN_N = 100`.
  - **`diagnostics.accuracy(bets: pd.DataFrame) -> dict`** with keys `n`, `hit_rate`,
    `p_vs_half` (two-sided binomial), `excess` (hit − mean entry), and `excess_ci_low` /
    `excess_ci_high`. The CI comes from `day_block_bootstrap` on a copy with `fee_ps = 0`.
  - **`diagnostics.strength_bucket(strength: pd.Series) -> pd.Series`:** `"n/a"` for NaN.
    Otherwise `"low"`, `"mid"` or `"high"` by terciles of the non-NaN values (`pd.qcut`,
    duplicates dropped). Fewer than 3 distinct values give `"all"`.
  - **`diagnostics.bh(pvalues: Sequence[float]) -> list[float]`:** Benjamini-Hochberg, monotone,
    capped at 1. NaN stays NaN and is excluded from the count.
  - **`diagnostics.condition_table(bets: pd.DataFrame) -> pd.DataFrame`**, with columns
    `condition`, `group`, `n`, `hit_rate`, `excess`, `p_vs_rest`, `q` and `flagged`:
    - It covers every condition present in the frame.
    - `p_vs_rest` is the two-sided binomial p of the group's hits against the hit rate of the
      other groups of the same condition. A single group, or n = 0, gives NaN.
    - `q` = `bh` over all rows.
    - `flagged` = `q < FLAG_Q and n >= FLAG_MIN_N`.
  - **`diagnostics.horizon_table(bets: pd.DataFrame, markets: pd.DataFrame, window_s: int) -> pd.DataFrame`**,
    with columns `k`, `n` and `hit_rate`, for k = 1, 2, 3. A bet scores whether its `dir`
    matches the resolved outcome of the market opening at `start_ts + (k − 1)·window_s`
    (Up = +1). Missing or unresolved markets are skipped.

- [ ] **Step 1: Write the failing tests** with hand-made frames:
  - accuracy numbers (60 of 100 at entry 0.5 → excess 0.10, and `p_vs_half` equals the binomial
    computed in the test);
  - a planted group (n = 200, hit 0.70 against 0.50 for the rest) is flagged, and a noise
    group is not;
  - `bh([0.01, 0.04, 0.03])` == `approx([0.03, 0.04, 0.04])`;
  - NaN handling;
  - single-group and empty conditions;
  - strength buckets;
  - the horizon: k = 2 reads the next window's market, and missing ones are skipped.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

### Task 4: Health checks

**Files:**
- Create: `src/po3bt/stats/health.py`
- Test: `tests/stats/test_health.py`

**Interfaces:**
- Produces:
  - **`health.Check`:** frozen, with `level: str` (`"error"`, `"warning"`, `"info"`),
    `code: str` and `message: str`.
  - **`health.health_checks(bets: pd.DataFrame, counts: dict[str, int], s: BacktestSettings, coverage: pd.DataFrame, split: dict, flagged_groups: int = 0) -> list[Check]`.**
    Ordered error, warning, info, then by the order below. The `code`s and exact messages
    (`{}` are values; percentages via `ui_model.fmt_pct`):

    | Code | Level | Message |
    |---|---|---|
    | `coverage` | error | `"Only {pct} of the range's windows are synced (minimum 95%)."` |
    | `coverage_month` | warning | `"{month}: only {pct} of its windows are synced."` (one per month < 80%) |
    | `last_quote` | error | `"Prices come from quotes before the decision (last_quote): not tradable in TWAP regimes or intrabar."` |
    | `fill_delay` | warning | `"{pct} of bets were filled more than 60 s after the decision."` (> 20%) |
    | `lost_signals` | warning | `"{pct} of signals got no price or fill."` (> 10%) |
    | `few_big_wins` | warning | `"Without its 10 best bets the run loses money."` |
    | `clustered` | info | `"{pct} of bets repeat a level and side within 3 windows."` (> 20%) |
    | `cluster_flip` | warning | `"The first bet per level has the opposite edge to all bets."` |
    | `mixed_regimes` | warning | `"The run mixes resolution rules: {regimes}."` |
    | `few_bets` | warning | `"Only {n} bets: too few to judge (200+)."` |
    | `clustered_significance` | warning | `"Significant per bet (p {p}) but not per day (p_boot {pb}): bets cluster."` |
    | `small_holdout` | warning | `"The holdout has only {n} bets."` (< 50) |
    | `fee_unknown` | warning | `"{n} windows have fees without a usable schedule and were skipped."` |
    | `unresolved` | info | `"{n} windows are not resolved yet."` |
    | `worth_a_gate` | info | `"{n} condition groups stand out in Diagnostics."` |

    - `clustered` and `cluster_flip` read `first_touch`. `few_big_wins` applies only when the
      total PnL > 0.
    - `clustered_significance` uses `split["all"]["p_value"]` and `p_boot`.
    - `small_holdout` uses `split["holdout"]["n"]`.

- [ ] **Step 1: Write the failing tests:** one test per code (triggered, and not triggered at
  the threshold edge), plus the ordering and the empty-bets case (`few_bets` with n = 0 and
  no crash).
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

### Task 5: Run reports (backtest and finder)

**Files:**
- Create: `src/po3bt/stats/run_report.py`
- Modify: `src/po3bt/stats/runlog.py` (an optional `report_path` in `append`),
  `src/po3bt/search/job.py` and `src/po3bt/search/report.py` (write `report.md`)
- Test: `tests/stats/test_run_report.py`, `tests/stats/test_runlog.py`,
  `tests/search/test_finder_report.py`

**Interfaces:**
- Produces:
  - **`run_report.REPORTS_ENV = "PO3BT_REPORTS"`;** `run_report.default_reports_dir() -> Path`
    (env, else `<repo>/runs/reports`).
  - **`run_report.write_run_report(reports_dir: Path, s: BacktestSettings, result: BacktestResult, split: dict, checks: list[Check], accuracy: dict | None, conditions: pd.DataFrame | None, horizon: pd.DataFrame | None, coverage: pd.DataFrame) -> Path`.**
    - File: `f"{UTC %Y%m%d-%H%M%S}-{asset}-{duration}-{settings_hash[:8]}.md"`, created with its
      directory and written atomically.
    - Sections, in order, with `##` headings: `Settings` (`describe_settings` and the UTC
      range), `Summary` (all, in-sample, holdout table), `Health`, `Accuracy`,
      `Conditions that stand out` (flagged rows; "none" if empty), `Horizon`, `Breakdowns`
      (session, kind, month), `Coverage`.
  - **`runlog.append(path, settings, split, report_path: str | None = None)`** stores
    `"report"` when given.
  - **`report.write_finder_markdown(run_dir: Path, report: dict) -> Path`:** `run_dir/report.md`
    with `Verdict`, `Profile`, `Walk-forward`, `Picks`, `Leaderboard` (top 25), `Baselines`
    and `Holdout`.
    - `run_finder` calls it after `report.json`, and `reveal_holdout` after rewriting it.

- [ ] **Step 1: Write the failing tests:**
  - the file name pattern and the section headings in order;
  - "none" when nothing is flagged;
  - a directory with spaces is created;
  - the runlog line holds `report`;
  - the finder markdown has the verdict text from `view.verdict_banner`, and is rewritten on
    reveal.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

### Task 6: Finder profiles and gates in the search space

**Files:**
- Modify: `src/po3bt/search/spec.py`, `src/po3bt/search/space.py`, `src/po3bt/search/evaluate.py`,
  `src/po3bt/search/report.py`, `src/po3bt/search/job.py`
- Test: `tests/search/test_finder_spec.py`, `tests/search/test_finder_space.py`,
  `tests/search/test_finder_evaluate.py`, `tests/search/test_finder_cli.py`

**Interfaces:**
- Produces:
  - **`spec.PROFILES = ("conservative", "balanced", "aggressive")`.** `FinderSpec.profile: str = "balanced"`
    is appended last and validated.
  - **`space.filters_for(profile: str) -> tuple[Filter, ...]`:** the five session options times
    the profile's caps. `FILTERS` stays the balanced set.
  - **`evaluate.score(bets, profile: str = "balanced") -> float`:**
    - conservative: Wilson z = 2.326 minus break-even;
    - balanced: z = 1.645 minus break-even (unchanged);
    - aggressive: the bets' PnL when Wilson(z = 1.0) − break-even > 0, else −inf.
  - **`evaluate.min_bets_factor(profile) -> int`:** 2 for conservative, else 1.
  - **Profile threading:** `walk_forward`, `recommend` and `candidates` take
    `profile: str = "balanced"`. A candidate scoring −inf is never eligible.
  - **The sampled gates:**
    - `trend_filter` uniform over `TREND_FILTERS`;
    - `vol_filter` uniform over `VOL_FILTERS`;
    - `min_strength` from (0.0, 0.25, 0.5, 1.0), only for families that read A (mid,
      confluence), else 0.0;
    - `first_touch_only` with p = 0.5 for A families, else False.

    Fixed and baseline configurations keep every gate off.
  - **The report** gains `"profile"`.

- [ ] **Step 1: Write the failing tests:**
  - spec validation;
  - `filters_for` sizes 10, 20 and 10;
  - the three scores on hand-made bets;
  - aggressive with every candidate below the bound → no pick and `no_edge`;
  - conservative doubles the minimum bets;
  - the sampled gates only on A families;
  - `run_finder` on the momentum fixture with each profile still recommends momentum n = 1.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

### Task 7: UI and README

**Files:**
- Modify: `src/po3bt/ui_model.py`, `app/backtest_page.py`, `app/finder_page.py`, `README.md`
- Test: `tests/test_ui_model.py`, `tests/test_app.py`, `tests/search/test_finder_page.py`

**Interfaces:**
- Produces:
  - **Backtest results:**
    - a **Health** panel first, with each `Check` as `st.error`, `st.warning` or `st.info`;
    - a **Diagnostics** tab with the accuracy tiles, the conditions table (flagged rows first,
      with a "Stands out" column) and the horizon table;
    - a caption with the report path, and `st.download_button("Download report", …)`.
  - **Every Run** calls `add_features`, then the diagnostics, `health_checks` and
    `write_run_report`, and then `runlog.append(..., report_path=…)`.
  - **The sidebar** gets a "Gates" subheader: trend, volatility, min strength (A signals only)
    and first touch only (A signals only). The gates join `default_form`, `settings_from_form`
    and `form_from_settings`.
  - **The finder page** gets a Profile select (default Balanced), and a link and download for
    `report.md`.
  - **README:** diagnostics and how to read them, the health checks, reports, profiles and
    gates.

- [ ] **Step 1: Write the failing tests:**
  - the form round-trip with gates;
  - a run on the synthetic cache (partial data allowed) shows the Health panel with the
    `coverage` error first, plus the Diagnostics tab, and writes a report into a tmp
    `PO3BT_REPORTS`;
  - the finder Start passes the profile in the spec file.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement**, and update the README.
- [ ] **Step 4: Run the full suite** and expect PASS. Then start the app headless and confirm
  both pages serve.
  - Suite: `uv run pytest -q`
  - App: `uv run streamlit run app/streamlit_app.py --server.headless true` (stop it afterwards).
  - Expected: no errors.
- [ ] **Step 5: Checkpoint.**
