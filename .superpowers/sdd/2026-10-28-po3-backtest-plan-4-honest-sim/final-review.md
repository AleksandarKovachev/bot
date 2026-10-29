# Final whole-branch review — Plans 4, 5 and 6 (po3bt)

Reviewer: final cross-task review (2026-10-29). Scope: the review-final.diff (pre-Plan-4 → now, 83 files),
read against the two specs, the three plans' Global Constraints / Review Focus, and the three ledgers'
rulings. Repo files untouched; probes under `C:\tmp\finalreview`; no processes left running.

**What I ran.**

- **Tests, in the foreground, in five subsets:** 2121 passed and 1 skipped.
  - stats + data + jobs + presets + settings: 580;
  - search: 242;
  - sim + signals + ui_model: 855;
  - test_app: 257;
  - indicator + parity + smoke + timeutil: 187.
- **Probes:**
  1. **Round trip:** 115,200 finder rows (4 assets × 3 durations × both mode sets × both fills × 3 profiles × every filter) go settings → form → settings with 0 mismatches. All 8 built-in presets load and round-trip on 5m, 15m and 1h.
  2. **Finder memory and time:** the finder fixture stretched to 120 days was used.
  3. **Finder with fill = trades:** run on the momentum fixture.
  4. **Windows file locking:** `os.replace` and `store.save_prices` against a concurrent parquet reader.
  5. **Trades job:** a `sync_trades` job end to end.
  6. **Feature cost:** FeatureSource timing on a year of 1m candles. It takes 0.7 s for 5m.

---

## Strengths

- **The fill models are honest by construction.**
  - `next_quote_fill` and `trades_fill` read only `[decision + latency, … + wait/window]`, and both bounds are inclusive.
  - `_before_end` drops any fill at or after `end_ts`, and the pricers return a `Literal` count.
  - `last_quote` is kept only behind the red error banner, and `FinderSpec` refuses it.
  - No path I traced prices a bet with data from at or after its decision. That covers every fill, both modes, the gates, the strength and first-touch columns, the FeatureSource lookups (`close_ts ≤ decision_ts` on bars built from `ts < decision_ts`), the memo keys and the finder.
- **The lookahead guard is strong.** It covers every signal × mode × fill. The gate tests use adversarial "calm"/"reverse" corruptions and prove that each corruption would have flipped the gate if it had been read.
- **Holdout discipline inside the finder is tight.**
  - `candidates` slices at `holdout_start`, and `_require_pre_holdout` asserts it.
  - Walk-forward bins exclude the test fold.
  - Holm runs over the whole family.
  - The like-for-like baselines read only pre-holdout folds.
  - `reveal_holdout` logs the reveal before it discloses.
  - The re-run with real trades and the trades sync slugs stay pre-holdout until a reveal.
- **Definitions are consistent.**
  - Break-even = mean(entry + fee_ps) in `summary`, `edge_at`, `score`/`_score_from`, the report rows, the health `_edge` and the bootstrap. The diagnostics' "excess" is deliberately before fees and labelled so.
  - COUNT_KEYS, OUTCOME_LABELS, the documented invariant and health `lost_signals` (no_price + no_fill + no_trades) agree.
  - Session labels and filter ids agree across timeutil, ui_model, space and view.
- **Hashing and round trips hold.** `settings_hash` is stable (sorted frozensets, floats normalised in the form), and `form_from_settings` is strict, so the Open-in-backtester and preset round trips are exact (probe 1).
- **Resume and the runner are robust.**
  - `_done` re-reads both files.
  - Temp names are per pid, and candles are warmed in the parent.
  - The memo keys are complete and its cap is sized to the working set.
  - The engine fingerprint is part of the bets cache key.
- **Jobs are Windows-correct.** `OpenProcess`/`GetExitCodeProcess` replace `os.kill(pid, 0)`, jobs start DETACHED | NEW_GROUP | NO_WINDOW, `taskkill /T /F` kills the tree, and there is a start grace.
- **The README is broad and mostly accurate.** It covers the fills, gate, jobs, presets, gates, diagnostics, health, reports, finder, profiles and file locations.

---

## Critical

None found.

## Important

### I1. Save as preset drops the holdout cut; with the default ranges the preset then runs on the finder's holdout

- **Where:**
  - `app/finder_page.py:233` and `:240-258`;
  - `src/po3bt/presets.py:13` (`PRESET_EXCLUDED` drops `start_ts`, `end_ts`, `holdout_frac`) and `:33-40`;
  - `src/po3bt/search/view.py:37-44`;
  - `README.md:290-293`.
- **What:**
  - Before a reveal, `handover_settings` ends the range at the UTC day before `holdout_start`. The preset then stores the settings without any range.
  - Picking the preset on the Backtest page keeps the sidebar's range. The default range is the last 7 days (`ui_model.py:82`, `:169`).
  - The finder's default range is the last 28 days with a 20% holdout (`finder_page.py:34`, `:72-74`), so the finder's holdout is the last 5.6 days.
  - A fresh session, choosing the saved preset and pressing Run, therefore backtests the recommendation on the whole finder holdout.
  - No reveal is logged, and the finder page keeps saying "Holdout revealed 0 times".
- **Why:** this is the main protection of Plan 5 ("the holdout is never read before a reveal"), bypassed on the default path. The README states the opposite: "Open in backtester and Save as preset hand over settings that end … so a backtest of them cannot show it".
- **Fix:** do one of the following, and correct `README.md:292` either way.
  - (a) Disable Save as preset until the holdout is revealed, with a caption that says why.
  - (b) Write the finder origin into the preset (asset, duration, `holdout_start`, run). The Backtest page then warns, and appends a reveal entry, when a finder preset runs on a range that overlaps an unrevealed holdout.

### I2. Open in backtester, before the reveal, shows finder training data as a "Holdout" and says "configurations tried: 1"

- **Where:**
  - `app/backtest_page.py:754-787` (`apply_pending_settings`);
  - `:110-113` (`HOLDOUT_NOTE`);
  - `:1015-1019` and `:1062-1070` (the tried count);
  - `src/po3bt/search/job.py:27-89` (the finder never appends to `runs.jsonl`).
- **What:**
  - The handed-over range is `[effective_start, floor_day(holdout_start))` with the finder's `holdout_frac` of 0.2. The backtester's Holdout column is therefore the last 20% of the finder's pre-holdout data.
  - The recommendation was selected on all of that data, including this 20%.
  - The page then says "Profitable only if win rate is above break-even in the HOLDOUT column".
  - The tried box reads "configurations tried on overlapping data: 1", though the finder has just scored about 300 configurations × 20 filters on the same data.
- **Why:** an in-sample number is presented as the judge. This is the spec's anti-goal of "a run … that looks like a normal run", on the main finder → backtester path. After a reveal the two holdouts coincide, so only the pre-reveal case is affected.
- **Fix:**
  - Carry a finder-origin marker with `pending_settings` (run, `holdout_start`, revealed) in session state. While the sidebar still equals those settings, show a warning above the tiles: "Selected by the strategy finder on this range — the Holdout column here is in-sample for that search; the finder's holdout from <date> is locked/revealed".
  - Have `run_finder` append its sampled configurations to the run log, so `count_tried` reflects the search. It already de-duplicates by config key.

### I3. The finder's "Real trades" fill silently answers "No proven edge" when trades are not synced

- **Where:**
  - `app/finder_page.py:32-33` and `:90-92`;
  - `src/po3bt/search/job.py:42-55` (only market coverage is gated);
  - `README.md:352`.
- **What:** trades are synced per window on demand, and the Sync job never fetches them for a range. So under `fill="trades"` nearly every window of every configuration counts as `no_trades`.
- **Probe 3 (momentum fixture, same spec):**
  - `next_quote` gives `pre_holdout_pass` with 25 leaderboard rows.
  - `trades` gives `no_edge: "no eligible candidate (too few bets or below the profile's bound)"` with an empty leaderboard.
  - Nothing says that the trades are missing.
- **Why:** the verdict reads as "no edge" when the cause was absent data. The run is wasted, and spec §3 says "the finder refuses partial data".
- **Fix:** do one of the following, and document it.
  - When `spec.fill == "trades"`, refuse with a `FinderError` if fewer than `COVERAGE_MIN` of the effective range's stored slugs are in `load_trade_slugs`. Message: "Only X% of the range's markets have synced trades …".
  - Or drop "Real trades" from `FINDER_FILLS` and keep Verify with real trades as the trades path.

### I4. On Windows, a Sync dies as "stopped" (no error) when a Run or finder reads the same market during a flush

- **Where:**
  - `src/po3bt/data/store.py:110-119`: no PermissionError retry, and the temp name is shared.
  - `src/po3bt/data/sync.py:384-388` and `src/po3bt/data/sync_trades.py:49-53`: only `FetchError` is handled.
  - `app/backtest_page.py:983-999`: only `RequestException` is caught.
  - Every other writer already retries: `binance.py:131-140`, `jobs.py:54-62`, `presets.py:107-115`, `runner.py:165-170`, `report.py:218-227`.
- **Probe 4, on this host:**
  - With a pyarrow reader holding `prices.parquet`, `os.replace` raises `PermissionError [WinError 5]`.
  - `store.save_prices` against a looping `store.load_prices` failed 20 of 20 flushes.
  - In the first probe, a reader that opened during a replace also got a PermissionError.
- **What happens:**
  - The flush's PermissionError escapes `sync_polymarket` (the `finally` flush fails again) and then `main`. The child dies while its job file still says `running`, so `read_job` shows `stopped`, with the last progress and no error. The traceback is only in the `.log`.
  - A finder of the same market (13 workers, each reading `markets` + `prices` per config) makes this near-certain on the first flush. A concurrent Run can instead get an uncaught PermissionError traceback.
  - If a replace does land mid-finder, that report mixes old and new data under the old stamp.
- **Why:** Windows is the declared host. "Press Sync data, then Run anyway on partial data" and "extend a market's range while a finder runs" are ordinary flows.
- **Fix:**
  - Use the same pid-temp + retry loop in `store._write_atomic`. Better, use one shared atomic writer (M2).
  - In both sync CLIs, catch `Exception`, call `reporter.fail(...)` and exit 2, as `po3bt.search` does.
  - Catch `OSError`/`ValueError` in `execute_run`.
  - Optionally, refuse a Sync of a market while that market's finder runs, and the reverse, by checking the other kind's lock in `start_finder`/`run_sync`.

### I5. The finder's parent process holds every configuration's full bets plus 20 filtered copies, so memory is unbounded on long ranges

- **Where:**
  - `src/po3bt/search/job.py:72`: all 36 columns of every parquet are read.
  - `src/po3bt/search/evaluate.py:34-48`: one boolean-indexed copy per filter, i.e. 20 per config under balanced.
  - `README.md:347-350` warns only about the workers.
- **Probe 2 (finder fixture stretched to 120 days of BTC 5m, families mid + baseline):** 120 configurations, 434k bet rows, and a peak working set of 1.45 GB in the parent. That is about 3 KB per row at peak; the frame itself is 357 B/row.
- **Projection:** with `regime=all`, a year of 5m and 300 configurations is millions of rows, i.e. roughly 10 GB or more in the parent. That comes on top of the README's 1–2 GB per worker × 13 default workers, which the page cannot lower.
- **Scope:** the default `regime="current"` clips 5m/15m to about 2.5 months today, so the default is fine. But the README's own sync example is a 9-month range, and the clip widens as the cutover ages.
- **Fix:**
  - Read only the 9 columns the finder uses (`start_ts, won, entry, fee_ps, pnl, stake, session, fee_rate, fee_exponent`). `recommended_slugs` and `reveal_holdout` re-read the parquet anyway.
  - Keep per-filter masks or row indices instead of 20 frame copies.
  - Add a Workers input to the finder page and a README note on parent memory.

## Minor

- **M1. Regime "current" silently clips the start.**
  - Where: `app/finder_page.py:66` (no help); `src/po3bt/search/spec.py:73-82`; the README finder section never mentions Regime.
  - What: a year-long 5m range runs on about 2.5 months, and only the fold dates show it.
  - Fix: add help text and a caption with the effective start, plus a README line.
- **M2. Seven atomic writers behave differently.**
  - Where: `store.py:110` (no retry, shared `.tmp`), `binance.py:125`, `jobs.py:51`, `presets.py:92`, `runner.py:160`, `report.py:212`/`:378`, `run_report.py:65` (`REPLACE_ATTEMPTS = 5` at `:19`, 20 elsewhere).
  - Related duplicates: `REPO_DIR` is defined 5 times (`jobs.py:14`, `presets.py:12`, `report.py:24`, `runlog.py:15`, `run_report.py:18`), and `_FILTERS_BY_ID` twice (`report.py:31`, `view.py:26`).
  - Fix: one `po3bt/fsutil.py` holding `atomic_write_bytes`/`atomic_write_text` (pid temp, retry) and `REPO_DIR`. This also fixes I4's writer.
- **M3. The run report does not escape `|` in table cells.**
  - Where: `src/po3bt/stats/run_report.py:179-182` (used by `_conditions` at `:125`).
  - What: a flagged confluence `tfs` group such as `A:5m|B:5m` splits the Markdown row.
  - Fix: reuse `search/report.py:500` `_cell`.
- **M4. Coverage percentages round up to the threshold.**
  - Where: `ui_model.py:719-725` and `health.py:48` use `fmt_pct`; the finder floors (`job.py:92-94`).
  - What: 94.96% reads "Only 95.0% … (minimum 95%)".
  - Fix: share the floor formatter, and build "95%" from `COVERAGE_MIN`.
- **M5. A range with no closed window yet reads as "0.0% synced".**
  - Where: `coverage.py:50-52`, which feeds `ui_model.py:719`, `health.py:46` and `job.py:50`.
  - What: the user is told "Press Sync data", which cannot help.
  - Fix: return NaN or treat it as no data, and say "No window of this range has closed yet."
- **M6. The fill delay is reported twice.**
  - Where: `app/backtest_page.py:1282-1283` with `ui_model.py:84-85`/`:664` (the info box), next to the Health `fill_delay` warning (`health.py:13-14`, `:62-64`).
  - What: same fact, same thresholds, two copies of each constant.
  - Fix: skip the note when `fill_delay` is in the codes (as is already done for `last_quote`), and keep one threshold pair.
- **M7. The partial-data banner is dead code, and the README describes it.**
  - Where: `app/backtest_page.py:1261-1263` and `ui_model.py:728`; `README.md:91`.
  - What: when share < 95%, Health always has `coverage`, so the banner never shows. The README promises a "Partial data banner", but the user sees the Health coverage error.
  - Fix: remove the branch and the function, and reword the README.
- **M8. `read_job` turns any transient OSError into a terminal FAILED and blanks kind, argv and lock.**
  - Where: `src/po3bt/jobs.py:97-108`.
  - What: on Windows, a 2 s poll during a replace flickers "failed – unreadable job file". `run_progress` briefly shows "no report and no job". `start_job`'s lock check (`jobs.py:136-139`) can then miss the running job and start a second sync or finder of the same market.
  - Fix: retry the read a few times, and never treat an OSError as terminal or lock-free.
- **M9. Job progress has gaps.**
  - Where: `sync.py:394-398` (the Binance phase reports nothing, so the job sits at N/N slugs for minutes); `runner.py:82` (`_warm_candles` runs under the message "sampling" while months of candles download).
  - Fix: one `reporter.progress` message before each phase.
- **M10. Descriptions omit or contradict settings.**
  - Where: `describe_settings` (`ui_model.py:506`) omits `max_wait_s` and `fill_window_s`; the finder `_describe` (`report.py:276-278`) describes the unfiltered configuration.
  - What: the leaderboard and picks text says "price cap 0.99 … · NY|0.55".
  - Fix: show the wait and window when they differ from the defaults, and describe `strategy_settings(row)`.
- **M11. The leaderboard has no eligibility column and does not mark the recommendation.**
  - Where: `report.py:268-273`, `view.py:82-100`, `finder_page.py:184-208`.
  - What: a candidate below `min_bets × folds` can rank first. Under "no eligible candidate" a full leaderboard sits beneath the verdict.
  - Fix: add Eligible and Recommended columns.
- **M12. The bets cache is invalidated too eagerly and never pruned.**
  - Where: `space.py:70` (`holdout_frac` is in the hash, though the finder never reads the `holdout` column); `store.py:49-56` (the trades files are in the stamp).
  - What: changing Holdout %, or running Verify with real trades, recomputes every configuration of a `next_quote` search. `runner.py:30` makes one `runs/search/cache` directory per stamp, and none is ever pruned.
  - Fix: normalise `holdout_frac` in `_base`, leave the trades files out of the stamp for non-trades fills, and add a README note on pruning.
- **M13. The README has drifted from the code.**
  - Where: `README.md:135-136` (correlates: XRP and DOGE are missing, both use BTC, ETH, SOL); `README.md:91` (M7); the Health table (`:233-249`) lacks `features_unavailable`.
  - Undocumented: the finder's Regime option (M1) and the trades-fill requirement (I3).
  - `README.md:292-293` is wrong (I1).
- **M14. Code is duplicated between the two pages.**
  - Where: `backtest_page.py:879-898` vs `finder_page.py:284-309` (the same trades-sync launcher, `chr(10)` vs `"\n"`); `jobs_panel` at `backtest_page.py:917` and `finder_page.py:146`; `FILL_CHOICES` (`finder_page.py:33`) vs `FILL_LABELS`/`FILL_NAMES`.
  - Also: a finished "trades" job does not clear `last_run` (`backtest_page.py:910`), although it changes the stamp the run cache keys on.
- **M15. "Tradeable" needs only a holdout edge > 0.**
  - Where: `report.py:120-121`.
  - What: this is spec-compliant, but a handful of lucky holdout bets can confirm a strategy.
  - Suggestion (spec change): require a holdout n floor, such as Health's `MIN_HOLDOUT = 50`, or at least show the holdout n next to the green banner.
- **M16. Style and layering.**
  - `health.py:48-112` has ten lines of 104–117 columns.
  - `stats/health.py:10`, `stats/run_report.py:15`, `search/report.py:20` and `search/space.py:18` import the UI model, and with it plotly and the jobs module, for formatters and `describe_settings`.
- **M17. The asset tables live in four places.**
  - Where: `backtest.py:57` `SYMBOLS`, `polymarket.py:28` `LONG_NAMES`, `sync.py:41` `BINANCE_SYMBOLS`, `smt.py:33` `CORRELATES`.
  - Fix: derive `BINANCE_SYMBOLS` as `[SYMBOLS[a], *CORRELATES[a]]`.
- **M18. Sync does not fetch the warm-up candles the finder needs.**
  - Where: `sync.py:395` downloads only `[start, end)`.
  - What: gated configurations need 7, 21 or 85 days before the range. An offline finder fails hard in `_warm_candles`, while the backtester degrades gracefully. "Sync the whole range first" (`README.md:323`) suggests that is enough.
- **M19. The job history grows without bound.**
  - Where: `jobs.py:122-125`.
  - What: every 2 s poll on both pages reads every job file ever written, and the slugs files stay in `runs/jobs`.
- **M20. The results page shows two different coverage numbers.**
  - Where: `ui_model.py:745` `coverage(counts)` (Skipped windows) counts every window of the range, including ones not closed yet. The gate and Health count closed windows only.

---

## Deferred minors adjudication

Plan 4

1. T1 trades_fill comprehension ~100 cols — **accept**: cosmetic; fold into a style pass.
2. T1 no stake ≤ 0 guard — **accept**: every entry point gives stake ≥ 1 (form) or 10 (finder). If anything, `BacktestSettings.__post_init__` is the place for the guard.
3. T1 no test for trades same-second order / invalid direction / last_quote None — **fix now**: Review Focus 3 names "trades walked by time, then input order", and only the quote tie is pinned. It is a 10-line test.
4. T2 no test of sync_trades progress / data-bucket pacing — **accept**: the bucket is shared code tested on the other clients.
5. T2 sync_trades CLI main untested; read_text without encoding — **accept**: probe 5 ran the job end to end (done, report printed). The writer and reader use the same locale, and the slugs are ASCII.
6. T2 synced-but-not-stored slug counts skipped_existing — **accept**: harmless count label.
7. T9a test_metrics docstring and names, speed test scope — **accept**: test cosmetics.
8. T9a edge_at Python loop — **accept**: at most 26 calls per report.
9. T6a parent pid read-modify-write; stop_job overwrite or raise — **accept**: a microsecond window. The unreadable-file raise belongs with M8's read-retry fix.
10. T6a POSIX zombie; temp name per pid — **accept**: the host is Windows and each file has one writer.
11. T6a sync CLI: no Binance progress; non-FetchError leaves the job "running"; reporter write error crashes the sync — **fix now**: I4 makes a non-FetchError (PermissionError) reachable on the host, and the user then sees "stopped" with no reason (also M9).
12. T6a test_jobs cosmetics — **accept**.
13. T6a stop while "starting" — **accept**: the pid is written in the same call, and Stop only appears on the next 2 s poll.
14. T6a PermissionError killpg test has no assertion — **accept**: POSIX only.
15. T3 LateSource assumes 5m; last_quote end bound — **accept**: provably a no-op (quote_ts ≤ decision < end).
16. T4 smt_minute_trades ignored without intrabar; ids lambda — **accept**.
17. ui1 share 0.0 with nothing expected blocks with the Sync copy — **fix now**: a user-visible misleading message on the gate, the Health check and the finder (M5); cheap.
18. T8b describe_settings repeat; baseline max_minute — **accept**: cosmetic.
19. T10a preset lookalikes, unreadable built-in, _scan re-reads, TOCTOU — **accept**: single user, atomic writer.
20. T6b Stop shows on the next 2 s poll — **accept**: an AppTest limitation, harmless.
21. T10b suffix wording, repeated defaults, `.*name` regexes, Streamlit message — **accept**: in Streamlit 1.66 the message is a server log line (`policies.py` `_LOGGER.warning`), not page text.
22. T11 chr(10) join, slugs files never cleaned, test nits — **accept**: cosmetic; the duplicated launcher is tracked as M14.

Plan 5

23. T1 `{"asset": "nope"}` without match= — **accept**.
24. T3 NaN propagation in cumsum — **accept**: unreachable, since BET_DTYPES has no NaN entry.
25. T5 no unit test with different filters per fold in `_baselines`; pre and oos labels — **fix now**, test only: the like-for-like OOS rows decide the verdict's baseline check, and a "first pick's filter for all folds" mutation would pass today. The labels are already done (`view.PRE_COLUMN`/`OOS_COLUMN`).
26. T2 `end` in memo keys unpinned — **accept**: every configuration of a finder run shares `end_ts`, and the app runs without a memo.

Plan 6

27. T3 accuracy synthesises pnl — **accept**: production bets always carry pnl.
28. T3 strength_bucket fallback, TABLE_COLUMNS[:6], CI bracket, k=3, bh tie — **accept**: cosmetic or test depth.
29. T3 numpy dtypes in group values — **accept**: callers already convert (`str(row.group)`, `.map(str)`).
30. T4 local `_edge` mirrors metrics — **accept**: same definition (checked).
31. T4 message literals not from constants — **accept**, but build "95%" from `COVERAGE_MIN` when fixing M4.
32. T4 no NaN first_touch test — **accept**: `first_touch` is bool in BET_DTYPES and is never NaN.
33. T1a bars, not time; long test lines — **accept**: the README says "previous 2016 bars".
34. T5a run_report writer duplicates jobs._write — **fix now**, as part of I4/M2: one shared writer with the retry. The store writer is the one missing it.
35. T5a same-second overwrite, `|` not escaped, float32 NaN, make_bets import, assertions — **fix now** for the `|` escape (M3, which breaks real confluence reports); **accept** the rest.
36. T2 run_backtest docstring reflow; long test lines — **accept**.
37. T2c duplicated START_TS + 3 d; redundant variant — **accept**.
38. T6+5b no `_fmt` large-value test — **accept**.
39. T7 cached_tables overwrites the features' reason; README lacks a features_unavailable row; dead banner; double fill-delay notice — **fix now**: three of the four are user-visible text (M6, M7, M13), and the overwrite can join both reasons.

**Marked "fix now": 7** (3, 11, 17, 25, 34, 35, 39).

---

## Verdict

**needs fixes.**

- The engine itself is honest: no pricing from data at or after the decision on any path, and the finder's own holdout handling is sound.
- Five Important integration issues remain, each in what a user hits when the parts run together:
  - two finder → backtester handovers that undo the holdout lock or mislabel in-sample data (I1, I2);
  - a selectable finder fill that yields a false "no edge" (I3);
  - a Windows file-locking crash that silently kills Sync (I4);
  - parent memory that grows without bound on long ranges (I5).
- Each has a contained fix. After them and the 7 "fix now" minors, the branch is ready.
