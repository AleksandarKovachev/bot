# Scoped re-review of the final fix pass (po3bt)

Scope: `review-final-fix.diff` (snapshot final-fix-base..final-fix-head, 45 files), read against
`final-fix-brief.md`, `final-review.md` and `final-fix-report.md`. The working tree is byte-identical
to `snaps/final-fix-head`. No repo files were edited and no git state was changed. Probes are under
`C:\tmp\rereview`, with every `PO3BT_*` path pointed there. No python or streamlit process was left
running, and the repo has no `runs/`, `data/` or `reports/` afterwards. `strategies/` matches the head.

## What I ran

- **Full suite, foreground, 6 chunks: 2197 passed, 1 skipped, 0 failed.**
  - data + jobs + presets + settings + fsutil + stats: 615 (57 s).
  - sim + signals + ui_model + indicator + parity + smoke + timeutil: 1048 + 1 skipped (3 min). This
    chunk includes `tests/sim/test_lookahead.py`.
  - search without the CLI file: 232 (1 min).
  - `tests/search/test_finder_cli.py`: 38 (7 min). This covers momentum seeds 0-3, random-walk seeds
    0-1 and the two profile variants.
  - test_app, in halves: 132 + 132 (1.3 + 2 min).
- **Probes:**
  - **I1:** `probe_i1_bypass.py`, run through the full app with AppTest.
  - **I2:** `probe_i2_marker.py`, 72 handed-over rows.
  - **I3:** `probe_trades_finder.py`.
  - **I4:** `probe_store_lock.py`, with a thread reader and with 3 spawned reader processes. I also ran
    the fixer's race test with `REPLACE_ATTEMPTS = 1`.
  - **I5:** `probe_scale_cached.py`: the review's 120-day BTC 5m cache, 120 configs and 434k bets,
    with every bet cached. It was run once on the base snapshot's `src` and once on the head.

## 1. Brief items

| Item | Status | Evidence |
| --- | --- | --- |
| I1 | ADDRESSED as ruled, but see R1 | `finder_page.py:40` `SAVE_LOCKED` is the brief's caption verbatim. `:281-284` shows the caption and sets `disabled=locked` while `report["holdout"] is None`. README:310-314 is verbatim. Test `test_save_as_preset_is_locked_until_the_holdout_is_revealed`, and the three save tests reveal first. Probe: the finder's Save is disabled before a reveal. The lock is still bypassed through the Backtest page (R1). |
| I2 | ADDRESSED (the post-reveal wording deviation is justified, see §2) | `finder_page.py:276` sets `pending_origin`. `backtest_page.py:764-799` stores the marker with the hash of `settings_from_form(form)` and drops it once the hash differs. `:1293-1295` shows the warning above the tiles. `job.py:113,119-127` makes `_log_tried` call `runlog.append(runlog.default_path(), s, {}, …)`: the split is empty, so nothing about the holdout is logged. Tests: the e2e Open → Run → warning → change → gone test, and `test_run_finder_logs_every_sampled_configuration_as_tried` (de-duplicated). Probe: the marker survives the sidebar for 72 of 72 rows (3 assets × 3 durations × 2 mode sets × 2 fills × random filters and profiles, holdout 0.2 or 0.3). |
| I3 | ADDRESSED | `job.py:68-71,130-142`: the check comes right after market coverage and before the folds and any backtest. The message is verbatim, with `floor_pct` and `COVERAGE_MIN_TEXT`. "Real trades" stays in `FINDER_FILLS`. README:369-373. Re-probe 3: next_quote gives `pre_holdout_pass` with 25 rows. Trades gives FinderError "Only 0.0% of the range's markets have synced trades (minimum 95%). Sync real trades first (…)", and no run dir is created. |
| I4 | ADDRESSED as ruled; residual in R2 | There is one writer, `fsutil.atomic_write_via` (§3). Both sync CLIs catch `Exception` after FetchError, call `reporter.fail(f"{type}: {e}")` and exit 2 (`sync.py:375-379`, `sync_trades.py:85-89`). `JobReporter._update` logs OSError and ValueError instead of raising. `execute_run` catches `(OSError, ValueError)` (`backtest_page.py:1015`). The cross-kind locks are in §4. The store race test fails with `REPLACE_ATTEMPTS = 1`, so it catches the missing retry, and passes 2 of 2 with the retry. Re-probe 4 is in R2. |
| I5 | ADDRESSED | `FINDER_COLUMNS` (`job.py:38`) is read with `columns=`. `evaluate.Candidates` (`:38`) is a lazy Mapping over int32 positions. Workers input (`finder_page.py:114`, 1..CPUS, default CPUS−1) is passed as `--workers`, and `f_workers` is in `FINDER_KEYS`. README Memory paragraph. Re-probe 5, same 120 configs and 434k bets, fully cached: **parent peak 1472 MB (base) → 309 MB (head)**, from a 142 MB start, and 9.3 s → 8.8 s. |
| Entry 3 | ADDRESSED | `test_fees.py`: the same-second input order test distinguishes the two orders (0.571 vs 0.80) and the time-first case. Invalid direction is tested with and without trades. `last_quote_fill` returns None in 4 cases. |
| Entry 17 / M5 | ADDRESSED | `range_share` returns NaN. `NO_CLOSED_WINDOW` is used by the gate (`ui_model.coverage_block_message`), Health and the finder. There are tests in coverage, health, ui_model, finder CLI and app. |
| Entry 25 | ADDRESSED | `test_baselines_take_each_fold_on_that_folds_own_pick_filter` uses Asia\|0.99 and NY\|0.55 folds and asserts (6, 3, 0.0). The first-pick mutant would give 6 wins and the last-pick mutant 6 losses, so both fail it. |
| Entry 35 / M3 | ADDRESSED | `po3bt/markdown.cell` is used by both reports. The test checks the `A:5m\|B:5m` group gives 7 cells. |
| Entry 39 | ADDRESSED | (a) The reasons are joined with "; " (`backtest_page.py:977-988`), with an app test. (b) "Features unavailable: ….", plus the README row. (c) The banner and `partial_data_banner` are removed, and README:91-95 is reworded. (d) The note is skipped on `fill_delay` (`:1300`), and the thresholds exist only in `ui_model` (identity test). |
| M1 | ADDRESSED | `view.REGIME_HELP` gives the cutover dates from timeutil, `effective_start_note` gives the caption, README has a Regime paragraph, and there is a page test. |
| M4 | ADDRESSED | `coverage.floor_pct` (epsilon-guarded, so 0.57 → 57.0%) is used by the gate, Health (`coverage`, `coverage_month`) and the finder (markets and trades). "95%" comes from `COVERAGE_MIN`. |
| M8 | ADDRESSED | `jobs._read_values` makes 5 tries, 0.05 s apart, and does not retry FileNotFoundError. It is used by `read_job`, the reporter, `start_job` and `stop_job`. Test: two refused reads leave the job running, locked, and blocking `start_job`. |
| M9 | ADDRESSED | `reporter.note("<asset>: Binance 1m candles")` before each Binance phase. `run_configs(status=)` reports "loading candles" before `_warm_candles`. Tests. |
| M10 | ADDRESSED | `describe_settings` adds max wait and fill window when they are off the defaults. `space.with_filter` and `FILTERS_BY_ID` are shared by report and view. Probe 5: leaderboard descriptions now say "price cap 0.52 … filters: sessions …". |
| M11 | ADDRESSED | The row gains `eligible`, using the same `need` as `recommend`, and `recommended`. Page CheckboxColumns, with a fallback for older reports. `report.md` columns. |
| M12 | ADDRESSED | `CONFIG_HOLDOUT_FRAC = 0.2` equals the FinderSpec default, so the e2e and probe-5 hashes are unchanged and probe 5 found all 120 cached bets. `build_report` puts `spec.holdout_frac` back (`report.py:65`). The stamp drops the trades mtimes for non-trades fills, and the engine reads trades only under `fill="trades"` (`backtest.py:_trades`). README pruning note. |
| M13 | ADDRESSED | Correlates for XRP and DOGE, Regime, the trades requirement, the I1 text and the Health rows are in. Two new README claims overreach, see R3 and R4. |
| M14 | ADDRESSED | `sync_trades.launch_job` is the one launcher, and it removes the slugs file on JobBusy or any error. `DATA_JOB_KINDS` makes a finished trades job clear `last_run`. |
| M15 | ADDRESSED | `report.holdout_note` shows under the Tradeable banner and in the `report.md` Verdict. The spec is unchanged. |
| M17 | ADDRESSED | `SYMBOLS` moved to `data/binance.py` and is re-exported by `sim.backtest`. `BINANCE_SYMBOLS` is derived. I checked separately that it equals the old literal table; the test compares it with its own definition (nit). |
| M18 | ADDRESSED as ruled; see R3 | `sync.py:403` starts at `start − max(warmup_s(d))`. |
| M19 / M20 | ADDRESSED | One README line each (README:110, :97-99). |
| M6 / M16 | Accepted | M6 is covered by 39(d). |

## 2. Deviations

- **I2 post-reveal wording: justified.**
  - `effective_start`, the cutovers and the spec dates are UTC midnights. The backtester's `holdout_from` boundary is therefore exactly `holdout_start(spec)` (which is a ceil of the same value).
  - After a reveal, the handed-over full range has the finder's holdout as its Holdout column and the search's training data as its In-sample column.
  - The pre-reveal text is the brief's, verbatim.
- **Lazy `Candidates`: consumers work and the results are identical.**
  - The consumers are `walk_forward` (it builds each candidate once for the totals, and once more per pick), `recommend` (one pass), `build_report` (one streaming pass, then 25 rows plus the recommendation), `_baselines` and `_empty_like`.
  - `view`, the page and the report JSON never touch a Candidates.
  - Every built frame passes `_check_pre_holdout` in `build_report`. The positions are only `start_ts < holdout_start`, and the full frames are reachable only through the private `_frames`, which tests use.
  - Evidence: the lean-vs-eager full report is equal on momentum seeds 0-3. In probe 5, base vs head gave equal verdict, recommendation, folds, walk-forward summary, equity, stability and picks; 25 equal leaderboard keys and p_holm; and 9 equal baselines. Only `description`, `eligible`, `recommended` and `scored` differ, as intended.
- **`run_configs(status=)`: fine.**
  - It is an optional keyword, called only on the workers > 1 path. `step("loading candles")` resets the job to 0/0, as "sampling" did.
- **`tests/conftest.py`: hides no default-path test.**
  - Every default assertion first deletes its variable: jobs, runlog, run_report and reveals. `PO3BT_RUNS` only ever had an env test; that is a pre-existing gap.
  - App tests set their own paths through `open_app`, and finder page tests through `env` and the explicit e2e. The shared session files therefore create no order dependence among readers.
  - It does make a forgotten isolation silent (by design). `PO3BT_CACHE` and `PO3BT_STRATEGIES` are not covered, but nothing leaked.
- **M12 fixed `holdout_frac`: fine.**
  - Hashes are stable for the default 0.2. A 0.3 spec now shares the 0.2 hashes and cache.
  - Row and handover settings carry the spec's value (test `test_rows_describe_the_filtered_strategy_with_the_specs_holdout`).
  - Nothing compares `row["settings"]`'s hash with the key digest. The verdict's baseline exemption, the reveal and `recommended_slugs` all use the key.
  - Side effect: a pre-fix non-0.2 cache is recomputed once.

## 3. fsutil

- **The writer:**
  - The temp name is `<name>.<pid>.<thread id>.tmp`.
  - `_replace` retries only PermissionError, 20 × 0.05 s, and the temp is removed on any failure.
  - `atomic_write_text` writes UTF-8 with LF. Job JSON is `ensure_ascii`, so the locale-encoded `read_text` in jobs is safe.
- **Users:** store, binance, jobs, presets (`write_preset_file` is still public), runner (bets and counts), search/report (`write_json` and `report.md`) and run_report (5 → 20 attempts).
- **binance:** it alone treats "PermissionError + destination exists" as done.
- **Grep:** `os.replace` / `rename` / `shutil.move` / `REPLACE_ATTEMPTS` / `REPO_DIR =` occur only in `fsutil.py`, and `test_no_module_keeps_its_own_repo_dir_or_replace_loop` pins this.
- **Remaining raw writes are new files:** the finder spec.json (rewritten atomically by `run_finder`), the slugs file and the append-only logs.

## 4. Cross-kind locks

- **Refusals:**
  - `run_sync` refuses while `finder-<a>-<d>` runs (`backtest_page.py:883`).
  - `start_finder` refuses while `sync-` or `trades-<a>-<d>` runs, before the run dir is created (`finder_page.py:145`).
- **Helper:** the pure helper is `jobs.running_holder(all_jobs, locks)`. `start_job` uses it too, and it has a unit test, an app test and a parametrised page test.
- **Stale files do not block:**
  - A dead pid reads STOPPED. A pid-0 job blocks only within the 30 s start grace.
  - A file still unreadable after M8's 5 tries reads FAILED and lock-free. That is the old behaviour, and only after the retries.
  - Pre-existing and unchanged: a Windows pid reused by another process keeps a stale job "running". It now also blocks the other kind, and Stop would `taskkill` the stranger.
- **Not covered:**
  - The trades launcher does not check a running finder (R4).
  - The check-then-start is TOCTOU (accepted: single user).

## 5. Line endings

- I compared bytes with Python. Git Bash's `grep -c $'\r$'` miscounts here.
- Every one of the 41 modified files keeps its base ending: 33 CRLF and 8 LF. None is mixed.
- The 4 new files are LF.
- No whole-file rewrite: the diff stat is proportional for each file.

## Binding constraints

- **Lookahead:** the guard and the sim chunk are green, and no engine pricing changed.
- **Verdict:** identical for every profile. `verdict()` does not read the profile, and the profile e2e is green.
- **Baselines:**
  - always 9, pre on all\|0.99, OOS on each pick's filter;
  - the exemption is on key digests only;
  - Holm runs over every candidate with bets (`live`), and p_holm is equal in probe 5.
- **Finder e2e:** green. Momentum seeds 0-3 give `pre_holdout_pass` → `tradeable`, and random-walk seeds 0-1 give `no_edge`.
- **Streamlit entry file:**
  - Only the undrawn page's keys are assigned. `f_workers` was added, and it is a number input with a static max.
  - No button, dataframe or leaderboard keys are assigned. The new session keys `pending_origin` and `finder_origin` are not widgets.
  - `follow_bound` is untouched, and `write_form_to_sidebar` still writes the bound markers. The 72-row probe confirms the handover is not reset.
- **Holdout before a reveal:**
  - The I2 warning shows only the date. `_log_tried` writes `split={}`. The trades re-run keeps `handover_settings`. Candidates expose pre-holdout positions only. `_require_trades` reads only which slugs are synced.
  - **Except R1.**

## New findings

### Important

**R1. The I1 lock is bypassed through the Backtest page's own Save as preset, right after Open in backtester.**

- **Where:** `backtest_page.py:825-831`. `preset_actions` has no lock, and `finder_origin` is set at that moment.
- **Probe (`probe_i1_bypass.py`):**
  1. Unrevealed momentum run: the finder's Save is disabled.
  2. Press Open, go to the Backtest page: the sidebar's Save is enabled. It saved "Leak" with source `user` and no range.
  3. A fresh session picks "Leak" with the finder's range and runs: **Holdout n 720, win rate 71.0%, PnL $2,572.65, reveals logged 0, no warning.**
- **Why it matters:** with the default ranges (Backtest: last 7 days; finder: last 28 days, 20% holdout), picking the preset and pressing Run in a fresh session covers the whole finder holdout. That is exactly I1's path, with one page in between.
- **Fix (cheap, since the marker already exists):** while `finder_origin` is set and not revealed, disable the sidebar's Save with `SAVE_LOCKED`. Alternatively, carry the origin into the preset (the review's option (b)).
- **Related limitation, not covered by either fix:** widening the end date after Open also reads the holdout, and the marker is dropped at that same moment. This is inherent to "drop on change". Only an origin keyed by market and holdout range, rather than by settings hash, would warn there.

### Minor

**R2. The store retry still loses to a reader that keeps the file open.**

- **Re-probe 4** (330k-row prices file):
  - thread reader: 9 of 20 flushes fail (the review saw 20 of 20);
  - 3 spawned tight-loop readers: 29 of 30 fail, about 1 s each;
  - readers also get PermissionError mid-replace.
- **Why the test passes:** the fixer's test readers sleep 20 ms between reads.
- **Mitigated:** the cross-kind lock removes the finder case, a failed flush now fails the job loudly (exit 2, with the reason), and a Run shows `st.error`.
- **Suggestion:** document it, or retry longer. It is not a blocker.

**R3. M18 covers the features' warm-up but not the signal's, and README:19 says "so a synced range runs offline".**

- On 5m, 60 of 300 sampled configs (1h timeframes or the W cycle) need up to 15.0 days of warm-up. Sync fetches 7.1 days.
- Candles are monthly, so for starts on about the 8th-15th of a month a Run or `_warm_candles` must download, or fails offline.
- 15m and 1h are covered.
- **Fix:** sync from `start − max(warmup_s(d), the longest signal warm-up the finder samples)`, or soften the README.

**R4. README:105-107 "a Sync waits for a strategy finder run … so a search never reads data that changes under it" is not quite true.**

- The trades launcher (Backtest "Sync real trades", finder "Verify with real trades") does not check a running finder of the market. A Real-trades finder can therefore have `trades.parquet` replaced mid-search. The brief did not require this check.
- "Waits" is really "is refused".
- **Fix:** add the finder lock to `launch_job`'s callers, or reword the README.

### Nits

- The late-fill info note can no longer show for next_quote or trades. Health's `fill_delay` has the identical condition on the same rows, so the note is now dead code, like the banner that was removed.
- `test_the_symbol_tables_agree` compares the derived table with its own definition.

## Verdict

**Open findings remain.**

- One Important finding: R1, the I1 lock is bypassed through the Backtest page's Save. Its fix is about 5 lines plus a test.
- Every ruled item is addressed, the deviations are sound, the binding constraints otherwise hold, and the suite is green: 2197 passed, 1 skipped.
- R2-R4 are minors to fix or document.
