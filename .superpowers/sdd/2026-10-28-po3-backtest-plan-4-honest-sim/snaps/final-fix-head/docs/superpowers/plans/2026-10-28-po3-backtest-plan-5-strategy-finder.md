# PO3 Polymarket Backtester — Plan 5 (strategy finder)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a "Strategy finder" that samples hundreds of strategy configurations, backtests them
with honest fills, picks by walk-forward on data each pick has not seen, compares the pick with
baselines, keeps a holdout locked, and gives a verdict. "No proven edge" is a normal outcome.

**Architecture:**

- `po3bt/search/` holds:
  - `spec.py`: the finder input;
  - `space.py`: sampling configurations and filters;
  - `runner.py`: parallel, resumable backtests with memoised series;
  - `evaluate.py`: filters, score, folds, walk-forward;
  - `report.py`: report, verdict, holdout reveal;
  - `__main__.py`: the CLI job;
  - `view.py`: Streamlit-free view helpers.
- The app becomes multipage: Backtest and Strategy finder. The finder runs as a Plan 4 job.

**Tech Stack:** as Plans 1-4. No new dependencies. `concurrent.futures.ProcessPoolExecutor` for
the workers.

**Spec:** `docs/superpowers/specs/2026-10-28-honest-sim-and-strategy-finder-design.md` §7 and §8.

**Depends on Plan 4, all tasks:**
- the fill models;
- `baseline`;
- `p_boot` and `edge_at`;
- jobs;
- presets and `settings_from_dict`;
- coverage.

## Global Constraints

- All Plan 4 Global Constraints apply: uv and PATH, no git by tooling, no new dependencies,
  foreground tests, no leftover processes.
- **The finder never uses `fill = "last_quote"`.** `FinderSpec` rejects it.
- **The holdout is never read before a reveal.**
  - Selection, walk-forward and the leaderboard read only bets with `start_ts < holdout_start`.
  - Only `reveal_holdout` reads the rest, and only for the recommendation.
- **Score:** the Wilson lower bound with `z = 1.6448536269514722`, minus the mean
  `entry + fee_ps`.
- **Verdict thresholds (spec §7):**
  - at least 200 OOS bets;
  - `p_boot < 0.05`;
  - edge at +1¢ > 0;
  - positive in ≥ 60% of folds;
  - holdout edge > 0.
- **Workers must survive Windows `spawn`.** Worker functions are module-level, and their
  arguments are JSON strings and paths.
- **Writes are atomic** for bets, counts and reports: temp file + `os.replace`.

## Review Focus

1. **A range too short for 3 folds before the holdout.**
   - The finder refuses before any backtest, with `FinderError("need at least 3 folds before the holdout, got N")`.
   - → Tasks 3, 5.
2. **No candidate with enough bets.**
   - The verdict is `no_edge` with `"no candidate had enough bets"`.
   - The leaderboard is empty, and nothing crashes.
   - → Tasks 3, 4.
3. **A finder killed mid-run and started again.**
   - Unreadable or half-written bets files are recomputed, and readable ones are reused.
   - → Task 2.
4. **Regime `current` on a range that ends before the latest cutover.** `ValueError("the range has no data in the current regime")`. → Task 1.
5. **Opening a leaderboard row the sidebar cannot represent.**
   - `form_from_settings` raises, and the page shows `st.error` instead of crashing.
   - → Task 6.

---

### Task 1: Finder spec and the search space

**Files:**
- Create: `src/po3bt/search/__init__.py`, `src/po3bt/search/spec.py`, `src/po3bt/search/space.py`
- Test: `tests/search/test_finder_spec.py`, `tests/search/test_finder_space.py`

**Interfaces:**
- Consumes: `BacktestSettings`, `SIGNALS`, `MODES`, `BASELINES` and `FILLS` (Plan 4);
  `ui_model.available_tfs`, `window_minutes` and `describe_settings`; `cycles.runs_on`, `DEFAULT_CYCLES`;
  `mid_reaction.BAND_KINDS`, `TOUCHES`, `CLOSE_RULES` and `DIRECTIONS`; `po3.DR_WIDTH`;
  `smt_signal.SMT_STATES`; `smt.CORRELATES`; `timeutil.REGIME_CUTOVER_1` and `_2`.
- Produces:
  - **`spec.FinderError(Exception)`.**
  - **`spec.FinderSpec`:** frozen dataclass. Fields, in order:
    - `asset: str`, `duration: str`, `start_ts: int`, `end_ts: int`;
    - `regime: str = "current"` (`current` or `all`);
    - `holdout_frac: float = 0.2`;
    - `families: tuple[str, ...] = ("mid", "smt", "confluence", "baseline")`;
    - `modes: tuple[str, ...] = ("after_close",)`;
    - `budget: int = 300`;
    - `fill: str = "next_quote"`, `premium: float = 0.01`, `latency_s: int = 2`;
    - `seed: int = 0`, `min_bets_per_fold: int = 20`, `stake: float = 10.0`.

    `ValueError` for:
    - a `fill` of `last_quote` or one not in `FILLS`;
    - families not in `SIGNALS`, or empty;
    - modes not in `MODES`, or empty;
    - `budget < 1`;
    - `holdout_frac` not in (0, 1);
    - `end_ts <= start_ts`.

    Plus `to_json() -> str` and `FinderSpec.from_json(text: str) -> FinderSpec`.
  - **`spec.effective_start(spec) -> int`:**
    - For `regime == "current"`:
      - 5m: `max(start_ts, REGIME_CUTOVER_2)`;
      - 15m: `max(start_ts, REGIME_CUTOVER_1)`;
      - 1h: `start_ts`.
    - `ValueError("the range has no data in the current regime")` when the result is ≥ `end_ts`.
  - **`spec.holdout_start(spec) -> int`:**
    `math.ceil(effective_start + (1 − holdout_frac)·(end_ts − effective_start))`. This is the same
    boundary as `run_backtest`'s `holdout` flag for settings with that range and fraction.
  - **`space.Filter`:** frozen, with `id: str`, `sessions: frozenset[str] | None` and
    `price_cap: float`.
  - **`space.FILTERS`:** sessions in this order, None, `{"Asia"}`, `{"London"}`, `{"NY"}`,
    `{"Asia","London","NY"}`, times caps `(0.99, 0.60, 0.55, 0.52)`. That is 20 filters, with
    ids `"all|0.99"`, `"Asia|0.60"`, …, `"no-none|0.52"`.
  - **`space.fixed_configs(spec) -> list[BacktestSettings]`:**
    - each non-baseline family in `spec.families` at its `BacktestSettings` defaults;
    - always (spec §7, ruling 2026-10-28), whatever the families: `up`, `down`, `drift`, and `momentum` and
      `mean_reversion` with `n` in 1, 2, 3, i.e. 9 configurations.
  - **`space.sample_configs(spec) -> list[BacktestSettings]`:**
    - It returns `fixed_configs` plus random draws (`random.Random(spec.seed)`) until
      `max(spec.budget, len(fixed))` distinct `settings_hash` values, or until `50·budget`
      attempts.
    - Every configuration has the spec's asset and duration, `start_ts = effective_start`,
      `end_ts`, `holdout_frac`, `fill`, `premium`, `latency_s` and `stake`, with
      `price_cap = 0.99` and no session, hour or weekday filters.
    - **The draws:**
      - **Family:** uniform over the non-baseline families. **Mode:** uniform over
        `spec.modes`.
      - **Timeframes** (`tfs` and `smt_tfs`): a uniform size 1-3 (capped by the available
        timeframes), then a uniform subset of `available_tfs(duration)`.
      - **Rule:** `"any"` for one timeframe, else uniform over `any`, `all` and `atleast`, with
        `rule_n` uniform in 2..size.
      - **Mid reaction:** kinds a non-empty uniform subset of `BAND_KINDS`; touch, close_rule
        and direction uniform.
      - **PO3:** `po3 = "Auto"` and `dr_width` uniform over `DR_WIDTH`.
      - **SMT:**
        - cycles: a uniform subset of size 1-3 of the `DEFAULT_CYCLES` that run on at least one
          drawn `smt_tfs` (redraw the timeframes if there are none);
        - state uniform over `SMT_STATES`;
        - `min_corr` uniform in 1..`len(CORRELATES[asset])`;
        - `tol_pct` from (0.0, 0.01, 0.05).
      - **Confluence:** `confluence_k` from (0, 1, 2) after close, else 0.
      - **Intrabar:** `max_minute` uniform in 1..`window_minutes(duration) − 1`.

- [ ] **Step 1: Write the failing tests:**
  - `FinderSpec` JSON round-trip;
  - every `ValueError` case;
  - `effective_start` for 5m, 15m and 1h, and the no-data error;
  - `holdout_start` equals the first ts that `run_backtest` flags `holdout` on the Plan 4
    synthetic cache settings with the same range and fraction;
  - `FILTERS` has 20 unique ids;
  - `fixed_configs` with all families gives 3 + 9;
  - `sample_configs` with `budget=40`:
    - is deterministic per seed;
    - every configuration constructs, with distinct hashes;
    - the range and fill come from the spec;
    - nothing intrabar is drawn unless `modes` has it;
    - SMT cycles always run on a drawn timeframe.
- [ ] **Step 2: Run them** and expect FAIL.
  - Run: `uv run pytest tests/search -q`
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

### Task 2: Memoised series and the parallel, resumable runner

**Files:**
- Create: `src/po3bt/sim/memo.py`, `src/po3bt/search/runner.py`
- Modify: `src/po3bt/sim/backtest.py` (an optional memo), `src/po3bt/data/store.py`
  (`data_stamp`, moved from the app), `app/streamlit_app.py` (import it)
- Test: `tests/sim/test_memo.py`, `tests/search/test_finder_runner.py`

**Interfaces:**
- Produces:
  - **`memo.SeriesMemo(max_entries: int = 64)`:**
    - `.get(key: tuple, compute: Callable[[], T]) -> T` is an LRU on `OrderedDict`.
    - Callers must not mutate what they get back.
  - **`run_backtest(s, cache_dir, memo: SeriesMemo | None = None)`.** With a memo it caches:
    - `("candles", symbol, start, end)` → `load_1m`;
    - `("bars", symbol, tf, start, end)` → `resample`;
    - `("mid", symbol, tf, start, end, s.mid, s.po3, s.dr_width)` → `mid_reaction_series`;
    - `("smt", tf, start, end, s.smt.cycles, s.smt.tol_pct)` → `smt_series`.

    Results are identical with and without a memo.
  - **`store.data_stamp(cache_dir, asset, duration) -> tuple[int, int, int, int]`:** the
    mtime_ns of markets, prices, trades and trades_synced, or 0 for a missing file.
  - **`runner.bets_cache_dir(runs_root: Path, asset: str, duration: str, stamp: tuple) -> Path`:**
    `runs_root / "search" / "cache" / f"{asset}_{duration}_{sha1(repr(stamp))[:12]}"`.
  - **`runner.group_key(s) -> tuple`:**
    `(s.signal, s.mode, s.tfs, s.smt_tfs, tuple(sorted(s.smt.cycles)), s.smt.tol_pct, s.dr_width)`.
  - **`runner.run_configs(configs: Sequence[BacktestSettings], cache_dir: Path, bets_dir: Path, workers: int = 1, progress: Callable[[int, int], None] | None = None) -> dict[str, Path]`:**
    - It maps each `settings_hash` to `bets_dir / f"{hash}.parquet"`, next to
      `f"{hash}.counts.json"`.
    - A configuration whose two files exist and read back is skipped.
    - The rest are sorted by `group_key` and split into chunks of
      `max(1, ceil(n / (workers·4)))` consecutive configurations.
    - With `workers == 1` the chunks run in-process. Otherwise a `ProcessPoolExecutor` runs the
      module-level `_run_chunk(settings_json: list[str], cache_dir: str, bets_dir: str) -> list[str]`,
      which holds one `SeriesMemo` per chunk.
    - `progress(done_configs, total)` follows each finished chunk.

- [ ] **Step 1: Write the failing tests:**
  - memo LRU eviction at `max_entries`;
  - on the Plan 4 synthetic cache, `run_backtest` with and without a memo gives equal bets and
    counts for mid, smt and confluence;
  - a spy shows `smt_series` computed once for two SMT configurations that share
    (tf, cycles, tol) but differ in state;
  - `run_configs` writes the files;
  - a second call computes nothing (spy);
  - a truncated parquet is recomputed;
  - `workers=2` gives the same files as `workers=1`;
  - `data_stamp` changes when a trades file is written.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

### Task 3: Filters, score, folds and walk-forward

**Files:**
- Create: `src/po3bt/search/evaluate.py`
- Test: `tests/search/test_finder_evaluate.py`

**Interfaces:**
- Consumes: `space.Filter`, `FILTERS`; `metrics.summary`.
- Produces:
  - **`evaluate.Z_ONE_SIDED_95 = 1.6448536269514722`.**
  - **`evaluate.apply_filter(bets: pd.DataFrame, f: Filter) -> pd.DataFrame`:** keeps the
    sessions in `f.sessions` (None keeps all) and `entry <= f.price_cap`.
  - **`evaluate.candidates(bets_by_hash: Mapping[str, pd.DataFrame], holdout_start: int, filters=FILTERS) -> dict[str, pd.DataFrame]`:**
    keys are `f"{hash}|{filter.id}"`, and values are the pre-holdout bets
    (`start_ts < holdout_start`) after the filter.
  - **`evaluate.score(bets: pd.DataFrame) -> float`:** `-inf` for no bets, else
    Wilson-lower(wins, n, z) − mean(entry + fee_ps).
  - **`evaluate.make_folds(start_ts: int, stop_ts: int) -> list[tuple[int, int]]`:**
    - UTC calendar months when `stop − start ≥ 183·86400`, else ISO weeks starting Monday
      00:00 UTC.
    - The first and last folds are clipped to the range, and empty folds are dropped.
  - **`evaluate.WalkForward`:** frozen, with:
    - `picks: list[tuple[int, int, str | None]]`, i.e. (lo, hi, key) per test fold;
    - `oos_bets: pd.DataFrame`.
  - **`evaluate.walk_forward(cands: Mapping[str, pd.DataFrame], folds: list[tuple[int, int]], min_bets_per_fold: int) -> WalkForward`:**
    - The test folds are indices ≥ 2. For fold i, training is `start_ts < folds[i][0]`.
    - A candidate is eligible with ≥ `min_bets_per_fold · i` training bets.
    - The pick is the maximum score. Ties go to the higher training PnL, then the smaller key.
    - The OOS bets are the pick's bets in [lo, hi). No eligible candidate → key None and no
      bets.
    - `ValueError("need at least 3 folds before the holdout, got N")` for fewer than 3 folds.
  - **`evaluate.recommend(cands, n_folds: int, min_bets_per_fold: int) -> str | None`:** the
    maximum score among candidates with ≥ `min_bets_per_fold · n_folds` bets, with the same
    tie-break.
  - **`evaluate.fold_pnls(bets, folds) -> list[float]`:** the PnL per fold, 0.0 when empty.
  - **`evaluate.holm(pvalues: Sequence[float]) -> list[float]`:** Holm step-down, monotone,
    capped at 1, NaN kept as NaN, in input order.

- [ ] **Step 1: Write the failing tests:**
  - `apply_filter` sessions and cap;
  - the `score` value on 60 wins of 100 at break-even 0.5 equals the Wilson formula computed in
    the test;
  - `make_folds`:
    - weeks for 30 days and months for 200 days;
    - clipping;
    - a Monday boundary;
  - `walk_forward` with three hand-made candidates over 5 weekly folds:
    - candidate A is best on training folds 0-1 and B best on 0-2, so the picks are A, then B,
      then B;
    - the OOS bets are exactly the picked candidates' bets in their test folds;
    - a candidate below the minimum bets is never picked;
    - all candidates ineligible gives picks with None and empty OOS;
    - 2 folds → `ValueError`;
  - `holm([0.01, 0.04, 0.03]) == approx([0.03, 0.06, 0.06])`.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

### Task 4: Report, verdict and holdout reveal

**Files:**
- Create: `src/po3bt/search/report.py`
- Test: `tests/search/test_finder_report.py`

**Interfaces:**
- Consumes: Task 3; `metrics.summary`, `edge_at` and `day_block_bootstrap`; `settings_from_dict`;
  `ui_model.describe_settings`; `stats.runlog._json_safe` (import it).
- Produces:
  - **`report.LEADERBOARD_SIZE = 25`.** `report.REVEALS_ENV = "PO3BT_REVEALS"`, and
    `report.default_reveals_path() -> Path` (env, else `<repo>/runs/reveals.jsonl`).
  - **`report.build_report(spec: FinderSpec, settings_by_hash: Mapping[str, BacktestSettings], cands: Mapping[str, pd.DataFrame], folds, wf: WalkForward, recommendation: str | None) -> dict`.**
    The result is JSON-safe, with these keys:
    - **`spec`** (dict) and **`folds`** (list of [lo, hi]).
    - **`leaderboard`:** up to 25 rows, ordered by score, with keys:
      - `key`, `settings` (dict), `filter`, `description` (`describe_settings` + `" · " + filter id`);
      - `n`, `win_rate`, `break_even`, `edge`, `pnl`, `roi`, `score`;
      - `p_value`, `p_boot`;
      - `p_holm`: Holm over every candidate's `p_value`;
      - `folds_positive`, `folds_total`, `edge_plus_1c`.
    - **`walk_forward`:**
      - `summary`: `summary(oos_bets)`;
      - `picks`: [lo, hi, key, description];
      - `stability`: the share of test folds whose pick has the recommendation's hash;
      - `equity`: [[start_ts, cumulative pnl], …].
    - **`baselines`:** one row per baseline candidate with filter `all|0.99`, with keys `key`,
      `description`, `pre` (summary) and `oos` (summary of its bets in the test folds that have a pick, each fold under that fold's picked filter — like-for-like with the walk-forward; ruling 2026-10-28).
    - **`recommendation`:** key or None.
    - **`holdout`:** None.
    - **`verdict`:** `verdict(report_without_verdict, None)`.
  - **`report.verdict(report: dict, holdout: dict | None) -> dict`** returns
    `{"status": "tradeable" | "pre_holdout_pass" | "no_edge", "failed": [str, ...]}`.
    The checks and their exact messages:
    - no recommendation → `"no candidate had enough bets"`;
    - OOS edge ≤ 0 → `"walk-forward OOS edge ≤ 0"`;
    - `p_boot ≥ 0.05` → `"walk-forward p_boot ≥ 0.05"`;
    - OOS n < 200 → `"fewer than 200 walk-forward bets"`;
    - a baseline whose settings hash no walk-forward pick has, with OOS PnL ≥ the walk-forward's →
      `f"a baseline beat the walk-forward: {description}"`;
    - the recommendation's `edge_plus_1c` ≤ 0 → `"edge at +1¢ ≤ 0"`;
    - `folds_positive / folds_total < 0.6` → `"positive in fewer than 60% of folds"`;
    - with a holdout, its edge ≤ 0 → `"holdout edge ≤ 0"`.

    Any failure gives `no_edge`. Otherwise a holdout gives `tradeable`, and no holdout gives
    `pre_holdout_pass`.
  - **`report.reveal_holdout(run_dir: Path, bets_dir: Path, reveals_path: Path) -> dict`:**
    - It reads `run_dir/report.json`.
    - It loads the recommendation's bets parquet and applies its filter to the bets with
      `start_ts >= holdout_start`.
    - It sets `report["holdout"] = summary` (plus `edge`), recomputes the verdict and rewrites
      `report.json` atomically.
    - It appends
      `{"kind": "holdout_reveal", "asset", "duration", "start_ts", "end_ts", "key", "timestamp"}`
      to `reveals_path`.
    - It returns `{"summary": …, "reveals": count_reveals(...)}`.
    - No recommendation → `FinderError("nothing to reveal: no recommendation")`.
  - **`report.count_reveals(path: Path, asset: str, duration: str, start_ts: int, end_ts: int) -> int`.**

- [ ] **Step 1: Write the failing tests** with hand-made candidate frames:
  - every verdict branch, each with its exact message;
  - a picked baseline is not a "beating baseline";
  - `build_report` is `json.dumps`-able, with at most 25 rows ordered by score, and `p_holm` ≥
    `p_value`;
  - the stability value;
  - `reveal_holdout` reads only bets with `start_ts ≥ holdout_start` (a pre-holdout bet with
    an extreme pnl does not change it);
  - it bumps the reveal count to 1 and then 2;
  - the verdict becomes `tradeable` or `no_edge` by the holdout edge;
  - nothing to reveal raises.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

### Task 5: The finder job (CLI) and an end-to-end fixture

**Files:**
- Create: `src/po3bt/search/__main__.py`, `src/po3bt/search/job.py`, `tests/fixtures/finder_cache.py`
- Test: `tests/search/test_finder_cli.py`

**Interfaces:**
- Consumes: Tasks 1-4; `coverage.coverage_by_month`, `range_share` and `COVERAGE_MIN`;
  `jobs.JobReporter`.
- Produces:
  - **`job.run_finder(spec: FinderSpec, cache_dir: Path, run_dir: Path, runs_root: Path, workers: int = 1, reporter: JobReporter | None = None) -> dict`.**
    In order:
    1. **Coverage** over [effective_start, end_ts). Below `COVERAGE_MIN` →
       `FinderError(f"Only {pct} of the range is synced; sync it first.")`.
    2. **Folds** = `make_folds(effective_start, holdout_start)`. Fewer than 3 →
       `FinderError("need at least 3 folds before the holdout, got N")`.
    3. **`sample_configs`.**
    4. **`run_configs`** into `bets_cache_dir(runs_root, …, data_stamp(...))`, with reporter
       messages `"backtests <d>/<t>"`.
    5. **Read the bets**, then `candidates`, `walk_forward`, `recommend` and `build_report`.
    6. **Write** `run_dir/spec.json` and `run_dir/report.json` atomically, and set
       `report["bets_dir"]` to the path string.

    It returns the report. The reporter steps are `"coverage"`, `"sampling"`,
    `"backtests d/t"`, `"walk-forward"` and `"report"`, then `finish`.
  - **CLI:** `python -m po3bt.search --spec PATH --run-dir DIR [--cache-dir DIR] [--workers N] [--job-file PATH]`.
    - The default `--workers` is `max(1, os.cpu_count() − 1)`.
    - Exit 0 on success. Exit 1 on a `FinderError`, with the message printed and sent to
      `reporter.fail`. Exit 2 on anything else.
  - **`finder_cache.build_finder_cache(cache_dir: Path, edge: str | None = None, seed: int = 0) -> FinderSpec`:**
    - **Range and candles.** BTC 5m from Monday 2025-01-06 00:00Z for 28 days. 1m candles start
      26 h earlier and form a seeded random walk, written to the monthly parquets
      `2025-01` and `2025-02`.
    - **Markets.** Every window is a market: fees 0.07^1 and outcome = (window close ≥ window
      open) on those candles.
    - **Prices.** `p_up = 0.5` at t0 − 30 and at t0 + 30.
    - **`edge="momentum"`** builds the walk so that each window moves the same way as the
      previous window with probability 0.7.
    - **It returns** `FinderSpec(asset="btc", duration="5m", start_ts, end_ts, regime="all", families=("mid", "baseline"), budget=12, seed=0, min_bets_per_fold=20)`.

- [ ] **Step 1: Write the failing tests** (workers=1):
  - **Random walk:**
    - `run_finder` writes the report;
    - there are 4 folds (weekly), with picks on folds 2 and 3;
    - the 9 baselines are present;
    - verdict `no_edge`.
  - **`edge="momentum"`:**
    - the recommendation's settings are `baseline` / `momentum` with `baseline_n == 1`;
    - verdict `pre_holdout_pass`;
    - then `reveal_holdout` → `tradeable`.
  - **Coverage:** markets removed for half the windows → `FinderError` mentioning "sync it first".
  - **Short range:** a 10-day range → the "need at least 3 folds" error.
  - **Rerun:** the same spec computes no new backtests (spy on `_run_chunk`).
  - **CLI:** `python -m po3bt.search` in a subprocess with `--job-file` ends `done` (exit 0).
- [ ] **Step 2: Run them** and expect FAIL.
  - Run: `uv run pytest tests/search/test_finder_cli.py -q`
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

### Task 6: Multipage app and the Strategy finder page

**Files:**
- Create: `app/backtest_page.py` (the current page body, moved), `app/finder_page.py`,
  `src/po3bt/search/view.py`
- Modify: `app/streamlit_app.py`, which becomes
  `st.navigation([st.Page("backtest_page.py", title="Backtest", default=True), st.Page("finder_page.py", title="Strategy finder")]).run()`
  after `set_page_config`.
- Test: `tests/test_app.py` (should still pass through the entry file), `tests/search/test_finder_view.py`,
  `tests/search/test_finder_page.py`

**Interfaces:**
- Produces:
  - **`view.leaderboard_frame(report: dict) -> pd.DataFrame`:** columns `Strategy`, `Bets`,
    `Win rate`, `Break-even`, `Edge (pp)`, `PnL`, `ROI`, `p (boot)`, `p (Holm)`, `Folds +`,
    `Edge +1¢ (pp)`, plus a hidden `key`.
  - **`view.baselines_frame(report) -> pd.DataFrame`**, with pre and OOS columns.
  - **`view.picks_frame(report) -> pd.DataFrame`.**
  - **`view.verdict_banner(verdict: dict) -> tuple[str, str]`:**
    - `("success", "Tradeable candidate: passed walk-forward, baselines, +1¢, fold and holdout checks.")`;
    - `("warning", "Passed pre-holdout checks — reveal the holdout to confirm.")`;
    - `("error", "No proven edge: " + "; ".join(failed))`.
  - **`view.walk_forward_figure(report) -> go.Figure`:** the OOS equity, in the app palette.
  - **`view.list_runs(runs_root: Path) -> list[Path]`:** the run directories under
    `runs_root/"search"` other than `cache`, newest first.
  - **The finder page:**
    - **Inputs:**
      - asset, duration, start and end dates, regime, holdout % (default 20);
      - families and modes (multiselects);
      - budget (default 300), fill (Next quote / Real trades), premium, latency, seed, min
        bets per fold.
    - **Start** writes `runs/search/<job id>/spec.json` and calls
      `start_job("finder", ["-m","po3bt.search","--spec",<spec>,"--run-dir",<dir>,"--cache-dir",<cache>], jobs_dir, lock=f"finder-{asset}-{duration}")`.
      `JobBusy` shows `st.warning`.
    - **A run picker** (`list_runs`). A run without `report.json` shows its job progress.
    - **Results:**
      - the verdict banner (`st.success`, `st.warning` or `st.error`);
      - the walk-forward tiles and figure;
      - the picks;
      - the leaderboard with single-row selection;
      - the baselines.
    - **Actions:**
      - **"Open in backtester":** `st.session_state["pending_settings"] = row settings`, then
        `st.switch_page("backtest_page.py")`. The backtest page applies it on load with
        `form_from_settings`. A `ValueError` there shows
        `st.error("This strategy cannot be shown in the sidebar: <error>")`.
      - **"Save as preset":** name and description, source `finder`.
      - **Holdout section:**
        - "Reveal holdout" is enabled only after the checkbox "I understand the holdout is
          used up after this".
        - It shows the reveal count, and from the second reveal on
          `"revealed N times — no longer clean"`.
      - **"Verify with real trades":**
        - It starts a Plan 4 trades job for the recommendation's bet slugs: pre-holdout, plus
          the holdout once revealed.
        - Then "Re-run with real trades" runs
          `run_backtest(replace(rec_settings, fill="trades"))` in-process and shows its tiles.

- [ ] **Step 1: Write the failing tests:**
  - the view functions on a report built by Task 5's fixture (copied into tmp);
  - the app entry still serves the Backtest page, and `tests/test_app.py` passes unchanged
    apart from the import paths;
  - `AppTest.from_file("app/finder_page.py")`:
    - Start calls the monkeypatched `start_job` with the documented argv and lock;
    - a fixture run renders the banner and the leaderboard;
    - Reveal is disabled until the checkbox is ticked;
    - Open-in-backtester sets `pending_settings`;
    - an unrepresentable settings value shows the error.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement**, moving the page body without changing behaviour.
- [ ] **Step 4: Run the full suite** and expect PASS. Then start the app headless and load both
  pages.
  - Suite: `uv run pytest -q`
  - App: `uv run streamlit run app/streamlit_app.py --server.headless true` (stop it afterwards).
  - Expected: no errors.
- [ ] **Step 5: Checkpoint.**

---

### Task 7: README and the final check

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Write the README "Strategy finder" section:**
  - what it searches;
  - how walk-forward, baselines and the holdout work;
  - how to read the verdict, and that "No proven edge" is the expected answer for most ranges;
  - the job and resume behaviour;
  - the real-trades verification;
  - the advice to sync the whole range first (with the CLI line for a multi-asset sync).
- [ ] **Step 2: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 3: Checkpoint.**
