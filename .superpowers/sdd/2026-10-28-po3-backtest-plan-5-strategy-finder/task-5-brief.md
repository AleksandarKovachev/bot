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

