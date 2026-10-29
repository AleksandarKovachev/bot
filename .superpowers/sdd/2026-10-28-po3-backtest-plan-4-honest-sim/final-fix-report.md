# Final fix report

Implements every item of `final-fix-brief.md`. Base for the diffs: `snaps/final-fix-base`.
No git commands that change state were run, and no dependencies were added.

## Progress log

- I4 done: fsutil shared writer in every writer, sync CLIs fail loudly (exit 2), reporter logs write errors, execute_run catches OSError/ValueError, cross-kind locks; tests/test_fsutil.py, tests/data (incl. the spawned-reader store race), tests/test_jobs.py, app + finder-page lock tests green.
- I1 done: finder Save as preset disabled + SAVE_LOCKED caption until a reveal, README fixed; finder-page preset tests (locked/unlocked + existing save tests now reveal first) green.
- I3 done: run_finder refuses fill="trades" below 95% synced-trade slugs right after market coverage (no bets dir), README; 3 new tests in tests/search/test_finder_cli.py green.
- I2 done: pending_origin -> finder_origin marker (dropped once the sidebar hash differs), warning above the tiles, report["scored"], run_finder logs every sampled config to runlog.default_path(); tests/conftest.py points PO3BT_RUNLOG/REPORTS/JOBS/RUNS/REVEALS at a session tmp dir; finder-page e2e (Open -> Run -> warning -> sidebar change -> gone), view + run-log tests green.
- I5 done: FINDER_COLUMNS read in run_finder, evaluate.Candidates (lazy Mapping over row positions, no per-filter copies), build_report streams one pass, Workers input -> --workers, README memory note; test_finder_evaluate (40), finder CLI shape test + lean-vs-eager full-report equality on momentum seeds 0-3, finder page workers tests green; full test_finder_cli (31) green before the I5 tests were added.
- Minors done; full suite and headless check below.

## Totals

- **Full suite, 7 foreground chunks: 2197 passed, 1 skipped, 0 failed.** The chunks were:
  - data + jobs + presets + settings + fsutil + stats: 615;
  - sim + signals + ui_model + indicator + parity + smoke + timeutil: 1048, plus 1 skipped;
  - search without the CLI file: 232;
  - `tests/search/test_finder_cli.py`: 38;
  - `test_app`, in two halves: 132 + 132.
- **Headless check:** I started `uv run streamlit run app/streamlit_app.py --server.headless true --server.port 8596` with tmp `PO3BT_*` dirs.
  - `/_stcore/health` returned 200 `ok`; `/` and `/strategy-finder` returned 200.
  - The process tree was killed with `taskkill /T /F`. Afterwards no python or streamlit process was left, and port 8596 was only in TIME_WAIT.
- **Repo paths:** after the whole suite there is no `runs/`, `data/` or `reports/` in the repo, and `strategies/` matches the base.
- **Files:** 45 in total, 41 modified and 4 new. The new ones are `src/po3bt/fsutil.py`, `src/po3bt/markdown.py`, `tests/conftest.py` and `tests/test_fsutil.py`.

## I1 Save as preset locked until a reveal

- Changed:
  - `app/finder_page.py`: `SAVE_LOCKED` holds the brief's caption. While `report["holdout"] is None`, the caption shows in the expander and the Save button is `disabled`. After a reveal it saves as before.
  - `README.md`: the locked-holdout paragraph now says that Open in backtester ends the range before the holdout, and that Save as preset is disabled with that caption until a reveal.
- Tests, in `tests/search/test_finder_page.py`:
  - New `test_save_as_preset_is_locked_until_the_holdout_is_revealed`: before the reveal the button is disabled and the caption shows; after it, the preset saves as a finder preset.
  - The three existing save tests now reveal first, through a `reveal()` helper.
- Deviation: none.

## I2 Open in backtester: origin warning, and the finder's configurations are counted as tried

- Changed:
  - `search/report.py` `build_report` adds `report["scored"] = {"configs", "filters"}`.
  - `search/view.py` adds `finder_origin(report, run)` and `finder_origin_note(origin)`.
    - `finder_origin` returns run, holdout_start, revealed, n_configs and n_filters. An older report without `scored` falls back to `sample_configs` / `filters_for`.
  - `app/finder_page.py`: Open sets `pending_origin` next to `pending_settings`.
  - `app/backtest_page.py`, `apply_pending_settings`:
    - It pops both keys.
    - It stores `finder_origin` as the origin plus the hash of `settings_from_form(form)`, computed inside the guarded block. That hash is exactly what the sidebar will hold.
  - `app/backtest_page.py`, the rest:
    - On every run, `forget_finder_origin_once_changed(settings)` drops the marker for good once the sidebar hash differs.
    - `show_run_results` shows the `st.warning` above the tiles when the shown run's hash is the marker's.
  - `search/job.py` `_log_tried`:
    - After the report is written, it calls `runlog.append(runlog.default_path(), s, {}, report_path=<run>/report.md)` for every sampled configuration.
    - An OSError is printed to the job log and does not fail the search.
  - `tests/conftest.py`: an autouse session fixture points `PO3BT_RUNLOG`, `REPORTS`, `JOBS`, `RUNS` and `REVEALS` at a session tmp dir. A test that forgets to set them, such as the module-scoped `run_finder` fixtures, cannot write into the repo's `runs/`. Per-test `monkeypatch.setenv` still overrides it.
  - `README.md`: an "In the backtester" paragraph, and `PO3BT_RUNLOG` now says it also holds the finder's configurations.
- Tests:
  - `test_finder_page.py::test_open_in_backtester_warns_that_the_holdout_column_is_in_sample_for_the_search` is an end to end test of the full app:
    - It goes to the finder page, presses Open, switches to the backtester and runs. The exact warning shows above the tiles, and "configurations tried" is at least `n_configs`, because the finder's run log was copied in.
    - After premium is changed the warning is gone, and the marker stays gone after the change is undone.
  - `test_open_in_backtester_hands_the_settings_over` now also checks `pending_origin`.
  - `test_finder_view.py`: origin fields and the fallback, and the exact locked and revealed texts.
  - `test_finder_cli.py::test_run_finder_logs_every_sampled_configuration_as_tried`, on a tmp `PO3BT_RUNLOG`:
    - Hashes and report paths are checked, and `count_tried == len(configs)`.
    - A second run leaves the count unchanged, because it de-duplicates.
- Deviation:
  - After a reveal the handed-over range runs through the finder's holdout. The backtester's Holdout column is then the finder's holdout, so "the Holdout column here is in-sample for that search" would be false.
  - The revealed variant therefore says "the In-sample column here is in-sample for that search … holdout from {date} is revealed."
  - The locked text is the brief's verbatim (date as `YYYY-MM-DD HH:MM UTC`, or `YYYY-MM-DD UTC` at midnight).

## I3 Real trades fill needs synced trades

- Changed:
  - `search/job.py` `_require_trades`: when `spec.fill == "trades"`, the check runs right after market coverage and before any backtest.
  - It looks at the stored slugs with `start_ts` in [effective_start, end_ts) and checks the share that is in `load_trade_slugs`.
  - Below `COVERAGE_MIN` it raises the brief's `FinderError`. The pct uses the shared floor formatter, and "95%" comes from `COVERAGE_MIN`.
  - "Real trades" stays in the finder fills.
  - `README.md` documents it in the finder's sync paragraph.
- Tests, in `test_finder_cli.py`:
  - Unsynced: the exact message, and neither `runs/` nor `run/` is created.
  - 94.96% synced is refused as "Only 94.9%". 100% gets past the check (a sentinel on `run_configs`).
  - A quote-fill finder needs no trades.
- Deviation: none.

## I4 Windows file locking: one shared writer and loud failures

- Changed:
  - New `src/po3bt/fsutil.py`:
    - `REPO_DIR`, `REPLACE_ATTEMPTS = 20` and `REPLACE_PAUSE_S = 0.05`.
    - `temp_path` gives a `<name>.<pid>.<thread id>.tmp` name.
    - `atomic_write_via(path, write)` retries `os.replace` on PermissionError only and removes the temp on any failure.
    - `atomic_write_bytes` and `atomic_write_text`; the latter writes UTF-8 with LF line ends.
  - Writers now on fsutil:
    - store.py: the bug, since it had no retry and a shared `.tmp`;
    - binance.py: it keeps "PermissionError and the file exists = done", there only;
    - jobs.py `_write`;
    - presets.py: `write_preset_file` is still public;
    - runner.py;
    - search/report.py: `write_json` and `report.md`;
    - stats/run_report.py: it was at 5 attempts.
  - `REPO_DIR` now comes from fsutil in jobs, presets, report, runlog, run_report and `search/paths.py`. Runlog only appends, so only `REPO_DIR` changed there.
  - `data/sync.py` main moved into `_sync`. After FetchError (exit 1), any `Exception` → `reporter.fail(f"{type(e).__name__}: {e}")`, stderr, exit 2.
  - `data/sync_trades.py`: the same, and reading the slugs file is inside the guarded block.
  - `JobReporter._update` catches OSError and ValueError, prints them to stderr (the job log) and goes on. Progress, note, finish and fail can therefore never crash a sync (or a finder).
  - `backtest_page.execute_run` catches `(OSError, ValueError)` after `RequestException` and shows "Could not run the backtest: …".
  - Cross-kind locks:
    - `jobs.market_lock(kind, asset, duration)` and the pure helper `jobs.running_holder(all_jobs, locks)`. `start_job` uses the helper too.
    - `run_sync` warns and refuses while `finder-<asset>-<duration>` runs.
    - `start_finder` warns and refuses while `sync-…` or `trades-…` of the market runs. The check comes before the run dir is created.
  - M8 is in this work as well, see below.
- Tests:
  - `tests/test_fsutil.py`, 9 tests: the retry succeeds, the last attempt raises and leaves no temp, other OSErrors are not retried, a failed write keeps the old file, and the temp name is per pid and thread. One of the 9 checks that only fsutil calls `os.replace(` and that every module's `REPO_DIR` is fsutil's.
  - `tests/data/test_sync.py::test_save_survives_readers_holding_the_file_open`:
    - Two spawned reader processes loop `load_prices` while `save_prices` replaces the file 20 times. The test checks the final content and that no temp is left. The readers are joined, and terminated if needed.
    - With `fsutil.REPLACE_ATTEMPTS = 1` it fails with `[WinError 5]` on this host, so it catches the bug. It passed 4 runs out of 4 with the retry.
  - Sync CLI tests:
    - A PermissionError in the Polymarket or the Binance phase → job failed with "PermissionError: …", exit 2.
    - The trades CLI, on a sync error or a missing slugs file → exit 2.
    - A job file that cannot be written does not stop the sync.
  - `test_jobs.py`: `running_holder`, the reporter's note, and reporter write errors that are logged and not raised.
  - `test_app.py`: Sync is refused while a finder of the market runs, and is allowed for another asset. A PermissionError in the run shows the error, not an exception.
  - `test_finder_page.py`: Start is refused while a sync or a trades job of the market runs (parametrised), and allowed for another duration.
  - Updated because they pinned the old internals:
    - `test_binance.py` now patches `fsutil.time.sleep`.
    - `test_sync.py`'s refused-replace test patches `os.replace`, since `store.os` is gone.
- Deviation: none. `JobReporter.note(message)` is new: the Binance phase keeps the slug count, see M9.

## I5 Finder parent memory

- Changed:
  - `search/job.py` adds `FINDER_COLUMNS` = start_ts, won, entry, fee_ps, pnl, stake, session, fee_rate, fee_exponent. They are what the filters, `score`, `summary`, `fold_pnls`, `_equity` and `edge_at` read. `run_finder` reads the parquets with `columns=`.
  - `search/evaluate.py`:
    - `candidates` returns `Candidates`, a read-only Mapping. It holds each configuration's frame once plus, per key, the int32 row positions of `(start_ts < holdout) & filter`.
    - `__getitem__` is `frame.take(positions)`, the same rows, labels and dtypes as the old mask. `__contains__` builds nothing.
    - `baseline_candidates` goes through it too.
  - `search/report.py` `build_report` makes one streaming pass, collecting only numbers: the holdout check, the p-values for Holm and the ranking. It then builds only the top 25 rows. `_ranked` is gone.
  - Finder page: a Workers number input, `f_workers`, from 1 to cpu_count with default max(1, cpu − 1), passed as `--workers`. `f_workers` was added to the entry file's `FINDER_KEYS`.
  - `README.md` Memory paragraph: Workers on the page, and the parent holding 9 columns plus row positions, about 150 B per bet.
- Tests:
  - `test_finder_cli.py::test_run_finder_reads_only_the_finder_columns_and_keeps_no_filtered_copies`: every frame's columns are exactly `FINDER_COLUMNS` while the cache keeps all of them, and the candidates are a `Candidates` holding ndarrays.
  - `test_lean_lazy_candidates_give_the_report_of_full_eager_frames`, on momentum seeds 0-3: `build_report` on full-column frames under the old eager mask gives exactly the run's report.
  - `test_finder_evaluate.py`: lazy equals eager `assert_frame_equal` on random sessions. The reference-loop and speed-guard tests stayed green.
  - `test_finder_page.py`: the workers bounds and argv, and the documented argv now ends with `--workers`.
- Deviation:
  - `candidates` and `baseline_candidates` are annotated `-> Candidates`, a Mapping, instead of `dict`. Their parameters are unchanged and every caller only maps, iterates and checks length.
  - `run_configs` gained an optional keyword `status=` for M9.
  - No other public signature changed.

## Minors

- **Entry 3** (`tests/sim/test_fees.py`, tests only):
  - Same-second trades walked in input order, checked with both orders and with a later second listed first.
  - An invalid direction raises, even with no trades.
  - `last_quote_fill` returns None for no point, only later points, a point over max_age, and a zero price.
- **Entry 17 / M5:**
  - `coverage.range_share` returns NaN when nothing has closed. `NO_CLOSED_WINDOW = "No window of this range has closed yet."`
  - That text is now the gate's message (`coverage_block_message`), the Health `coverage` error and the finder's `FinderError`.
  - Tests: coverage (empty frame and a future range), health, ui_model, finder CLI and the app gate.
- **Entry 25:** `test_finder_report.py::test_baselines_take_each_fold_on_that_folds_own_pick_filter`, with Asia|0.99 picks in the even folds and NY|0.55 in the odd ones. The "first pick's filter for all folds" mutant would give 6 wins, and the last pick's filter 6 losses; the test asserts (6, 3, 0.0).
- **Entry 35 / M3:**
  - New `po3bt/markdown.py` `cell()`, used by both `search/report.py` (it was `_cell`) and `stats/run_report.py` `_table`.
  - Test: a flagged `tfs` group `A:5m|B:5m` stays one cell, 7 cells per row.
- **Entry 39:**
  - (a) `analyse` keeps both reasons, joined with "; ".
  - (b) The message is now "Features unavailable: <reasons>.", the README Health table has a `features_unavailable` row, and the Diagnostics text was capitalised.
  - (c) The dead banner branch and `ui_model.partial_data_banner` are removed, with their tests. The README coverage-gate paragraph now names the Health `coverage` error.
  - (d) The fill note is skipped when Health has `fill_delay`. The thresholds live only in `ui_model.LATE_FILL_S` / `LATE_FILL_WARN_ABOVE`, which health imports; `SLOW_FILL_S` and `MAX_SLOW_FILLS` are removed.
  - Tests: both reasons, the note shown or hidden (parametrised), a thresholds-identity test, and the two app tests that pinned "features unavailable".
- **M1:**
  - Regime `help=view.REGIME_HELP` names the cutover dates, taken from timeutil.
  - A caption under Regime gives `view.effective_start_note(spec)`: "The search starts on <date>[: Regime current skips the <d> windows before the TWAP rule]." It also shows the spec error, such as "The range has no data in the current regime.".
  - README has a Regime paragraph. A page test covers it.
- **M4:**
  - `coverage.floor_pct` rounds down with an epsilon guard, and `COVERAGE_MIN_TEXT` is built from `COVERAGE_MIN`.
  - The gate, Health (`coverage` and `coverage_month`) and the finder, for both markets and trades, all use them.
  - `job._floor_pct` is removed. Two app tests now expect "Only 1.3%" (4 of 288, floored) instead of 1.4%.
- **M8:**
  - `jobs._read_values` retries an OSError 5 times, 0.05 s apart; FileNotFoundError is not retried. `read_job`, `JobReporter`, `start_job` and `stop_job` use it.
  - Test: a running job whose file refuses two reads stays running, keeps its lock and blocks `start_job`.
  - A file that is still unreadable after the retries still reads failed, as before.
- **M9:**
  - Sync notes "<asset>: Binance 1m candles" (`JobReporter.note`) before each asset's Binance phase. Sync now finishes with "done".
  - `run_configs(status=)` reports "loading candles" before `_warm_candles`, and `run_finder` passes `status=step`.
  - Tests in `test_sync.py` and `test_finder_runner.py`. The finder's step-order test is unchanged, since workers=1 does no warm-up.
- **M10:**
  - `describe_settings` adds ", max wait N s" and ", fill window N s" when they differ from the `BacktestSettings` defaults.
  - New `space.FILTERS_BY_ID` and `space.with_filter(s, filter_id)`, used by report (`_describe`, reveal, baselines) and view (`strategy_settings`, `recommended_slugs`). Both `_FILTERS_BY_ID` copies are gone.
  - Leaderboard, picks and baseline descriptions now describe the filtered strategy, still followed by " · <filter id>".
  - Tests in ui_model and finder_report. The test that imported `report._FILTERS_BY_ID` now uses `space.FILTERS_BY_ID`.
- **M11:**
  - Report rows gain `eligible` (n ≥ min_bets × factor × folds) and `recommended`.
  - The page leaderboard gains Eligible and Recommended checkbox columns, with a fallback for older reports. `report.md` gains eligible and recommended columns.
  - Tests in view and report. The pinned column list and the md pipe-count test were updated.
- **M12:**
  - `space._base` sets `holdout_frac = CONFIG_HOLDOUT_FRAC`, which is 0.2, the FinderSpec default. Hashes are therefore unchanged for default specs, and the e2e keys are identical.
  - `build_report` puts the spec's `holdout_frac` back into the settings it describes and stores per row, so a hand-over keeps the finder's holdout.
  - The stamp drops the trades mtimes for non-trades fills.
  - README notes that a new Holdout % or a trades sync reuses the cache, and that old `runs/search/cache/<…>` folders must be pruned by hand.
  - Tests:
    - space: identical hashes for 0.2 and 0.3; `with_filter`;
    - report: a 0.3 spec carries 0.3 into the row settings and the "holdout 30%" text;
    - CLI: after a trades-slugs sync, a 0.3 rerun does zero backtests in the same `bets_dir`.
- **M13 (README):**
  - Correlates now include XRP and DOGE (BTC, ETH, SOL).
  - Regime, the trades-fill requirement and the I1 text.
  - The `features_unavailable` row, and the coverage row that names "no closed window".
- **M14:**
  - `data/sync_trades.launch_job(asset, duration, slugs, cache_dir, jobs_dir)` is the one launcher of both pages. It writes the slugs file, starts the job with `market_lock("trades", …)`, and removes the file on JobBusy or any failure.
  - `clear_after_finished_syncs` now also clears on finished "trades" jobs (`DATA_JOB_KINDS`).
  - Tests: the launcher's argv, slugs and cleanup, the app's trades job clearing the run, and the slugs file removed when busy.
- **M15:** `report.holdout_note(report)` → "Holdout: N bets, edge ±x.xx pp.". It shows as a caption under the Tradeable banner, and under the banner in `report.md` (Verdict section). Unit test, plus the page reveal test, which checks both places.
- **M17:**
  - The import cycle was avoided by moving `SYMBOLS` down into `data/binance.py`. `sim.backtest` re-exports it, so `backtest.SYMBOLS` still works.
  - `features` uses `SYMBOLS` and no longer imports `data.sync`.
  - `sync.BINANCE_SYMBOLS = {a: [SYMBOLS[a], *CORRELATES[a]]}`, the same table as before. The agreement test now pins exact equality.
- **M18:**
  - Sync's Binance phase starts at `start − max(features.warmup_s(d) for d in --duration)`. One phase per asset covers every duration synced.
  - The sidebar caption and the README "Sync, then run" and Diagnostics text were updated.
  - Tests: the existing CLI test now expects the warm-up start, and a new test checks that the longest duration's warm-up is used.
- **M19 / M20:** README lines. Nothing prunes `runs/jobs` (Jobs section), and the Skipped-windows table counts every window of the range, closed or not (Coverage gate section).
- **Accepted, no change:** M6 is covered by 39(d). M16 is a known limitation.

## Concerns

- **I3 sync path:**
  - Verify with real trades only syncs the recommendation's bet slugs, before the holdout until a reveal. In practice the 95% trades bar for a trades-fill search is reachable only through the trades sync CLI with the whole range's slugs, and there is no "sync all trades of a range" button.
  - The refusal message follows the brief verbatim.
- **I2 reach:**
  - The warning needs the sidebar to hold exactly the handed-over settings. A user who tweaks one setting and tweaks it back no longer sees the warning, which is what the brief rules.
  - Finder runs made before this change never logged their configurations, so "configurations tried" stays low for their data until a search runs again.
  - The finder logs the unfiltered configurations (as ruled), so the handed-over filtered strategy usually adds one more config key.
- **CRLF:** Python's `write_text` rewrote six LF files with CRLF during editing. I converted them back byte-for-byte to the base's line ends. Every touched file now keeps its base line ending; the new files are LF.
