# Final fix brief — controller rulings on the whole-branch review

Review: `final-review.md` next to this file. Section ids (I1…, M1…, entries 3…) refer to it. Read it for
file:line evidence and probes. Every item below is ruled; implement exactly this.

## Important

- **I1 Save as preset bypasses the holdout lock.** Ruling (a): on the finder page, "Save as preset" is
  disabled until the run's holdout is revealed, with the caption "Saving is locked until the holdout is
  revealed — a preset has no date range, so it could run on the holdout." After a reveal it saves as now.
  Fix README.md:290-293 to say exactly this. Test: unrevealed → button disabled + caption; revealed → saves.
- **I2 Open in backtester labels finder-training data as "Holdout" and "configurations tried: 1".**
  - Carry a finder-origin marker with `pending_settings` in session state (run name, holdout_start,
    revealed, configs × filters scored). While the sidebar still equals the handed-over settings, show
    `st.warning` above the tiles: "Selected by the strategy finder on this range: the Holdout column here
    is in-sample for that search (the finder scored {n_configs} configurations × {n_filters} filters). The
    finder's own holdout from {date} is {locked|revealed}." Drop the marker as soon as the settings differ.
  - `run_finder` appends every sampled configuration to the run log (`runlog.append`, which
    de-duplicates by config key in `count_tried`), so "configurations tried" reflects the search.
    Use the run-log path the Backtest page uses (`runlog.default_path()`), env-overridable for tests.
  - Tests: the warning appears after Open and disappears after a sidebar change; after run_finder the
    run log holds the sampled configs (tmp PO3BT_RUNLOG).
- **I3 Finder "Real trades" without synced trades gives a false "No proven edge".** Ruling: when
  `spec.fill == "trades"`, `run_finder` refuses with `FinderError(f"Only {pct} of the range's markets have
  synced trades (minimum 95%). Sync real trades first (Verify with real trades, or the trades sync CLI).")`
  if fewer than `COVERAGE_MIN` of the effective range's stored slugs are in `load_trade_slugs`. Check it
  right after market coverage, before any backtest. Keep "Real trades" in the finder fills. README:
  document it. Test on the finder fixture (trades not synced → refusal, no bets dir).
- **I4 Windows: a Sync dies "stopped" with no error when a reader holds a parquet.**
  - **One shared atomic writer** (also entry 34 / M2): new `src/po3bt/fsutil.py` with
    `REPO_DIR`, `atomic_write_bytes(path, data)`, `atomic_write_text(path, text)` and a helper for
    "write via a callable to a temp path" (for parquet): per-process temp name
    `f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp"`, `os.replace` with `REPLACE_ATTEMPTS = 20`
    retries on PermissionError (sleep 0.05), temp cleaned up on failure. Use it in store.py (was missing
    the retry — the bug), binance.py, jobs.py, presets.py (`write_preset_file` stays public, delegating),
    runner.py, search/report.py, stats/run_report.py, stats/runlog.py if it writes atomically. Keep
    binance's "PermissionError with an existing destination counts as done" semantics there only.
    `REPO_DIR` comes from fsutil everywhere it was redefined.
  - Both sync CLIs (`data/sync.py`, `data/sync_trades.py`): catch `Exception` (after FetchError), call
    `reporter.fail(f"{type(e).__name__}: {e}")`, exit 2 (like `po3bt.search`). Reporter write errors must
    not crash the sync (log and continue). (Entry 11.)
  - `execute_run` in the Backtest page also catches `OSError` and `ValueError` and shows `st.error`.
  - Cross-kind locks: `run_sync` refuses (st.warning) while a finder of the same asset/duration is
    running, and `start_finder` refuses while a sync or trades job of that market is running. Use
    `jobs.list_jobs` + kind + args/lock; a small pure helper in jobs.py with a unit test.
  - Tests: store writer survives a concurrent reader (spawn readers, like the binance race test);
    sync CLI non-FetchError → job failed with the message, exit 2.
- **I5 Finder parent memory unbounded.**
  - `job.run_finder` reads only the columns the finder uses (`start_ts, won, entry, fee_ps, pnl, stake,
    session, fee_rate, fee_exponent`; check evaluate/report/`edge_at` for the exact set and keep a
    module constant `FINDER_COLUMNS`).
  - `evaluate.candidates`/`baseline_candidates` keep per-filter row indices or masks instead of 20 frame
    copies, or build filtered frames lazily — your design, with the public signatures and results
    unchanged (the reference-loop and e2e tests must stay green).
  - Finder page: a Workers number input (1..cpu_count, default max(1, cpu−1)) passed as `--workers`.
  - README: parent memory note next to the workers note.
  - Test: a memory/shape test that run_finder's frames hold only FINDER_COLUMNS.

## Minor — fix now

- **Entry 3:** tests for `trades_fill` same-second input order, invalid direction, and `last_quote_fill`
  returning None.
- **Entry 17 / M5:** a range with no closed window yet: `range_share` returns NaN (or coverage says "no
  data"), and the gate, Health and the finder say "No window of this range has closed yet." instead of
  "0.0% synced… Press Sync data". Tests.
- **Entry 25:** a `_baselines` unit test with different filters in different folds (a "first pick's filter
  for all folds" mutant must fail).
- **Entry 35 / M3:** escape `|` in run_report table cells (reuse search/report.py's `_cell` via a shared
  helper). Test with a confluence tfs group `A:5m|B:5m`.
- **Entry 39:** (a) when both the features and the tables fail, keep both reasons; (b) README Health table
  gains `features_unavailable`, message capitalised and ending with a full stop like the others; (c) remove
  the dead partial-data banner branch and `ui_model.partial_data_banner`, and reword README.md:91 to the
  Health coverage error; (d) the late-fill info note is skipped when Health shows `fill_delay`, and the
  60 s / 20 % thresholds live in one place.
- **M1:** finder page Regime gets help text and a caption with the effective start date; README line.
- **M4:** coverage percentages never round up to the threshold: one shared floor formatter for the gate,
  Health and the finder; "95%" built from `COVERAGE_MIN`.
- **M8:** `read_job` retries a transient OSError a few times and never reports a running job as FAILED or
  lock-free because of one bad read. Test.
- **M9:** a `reporter.progress` message before each sync phase (Binance) and before `_warm_candles`.
- **M10:** `describe_settings` shows `max_wait_s` / `fill_window_s` when they differ from the defaults; the
  finder's leaderboard/picks descriptions describe the filtered strategy (sessions + cap applied, i.e.
  `strategy_settings(row)`-equivalent in the engine — put the filter→settings mapping in a search module
  both report.py and view.py use).
- **M11:** leaderboard gains "Eligible" (≥ min_bets × folds) and "Recommended" columns.
- **M12:** normalise `holdout_frac` in `space._base` (the finder never reads the holdout column) so changing
  Holdout % reuses the bets cache; leave the trades files out of the stamp for non-trades fills; README note
  on pruning `runs/search/cache`.
- **M14:** a finished "trades" job clears `last_run` like a sync; share the trades-sync launcher between the
  two pages.
- **M15 (no spec change):** next to the "Tradeable" banner and in report.md, show the holdout n and edge.
- **M17:** derive `BINANCE_SYMBOLS` as `[SYMBOLS[a], *CORRELATES[a]]` (watch for import cycles; if one
  appears, keep the table and add a test that they agree, which may exist already).
- **M18:** Sync's Binance phase downloads from `start − features.warmup_s(duration)` so gated runs and the
  finder have their warm-up; update the README's "a Run may download…" note accordingly.
- **M13:** README fixes: correlates for XRP/DOGE (BTC, ETH, SOL), Regime, trades-fill requirement, I1 text,
  Health table row.

## Accepted (no change): M6 is covered by entry 39(d); M16, M19, M20 stay as known limitations — add one
README line each for M19 (prune runs/jobs) and M20 (the skip table counts every window of the range).
