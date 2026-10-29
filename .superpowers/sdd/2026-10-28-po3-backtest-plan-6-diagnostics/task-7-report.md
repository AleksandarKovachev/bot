# Plan 6 Task 7 and Plan 5 Task 7: report

Status: done. No git state changes.

## Files changed
- src/po3bt/ui_model.py: gates moved out of NO_CONTROL (removed) into default_form, settings_from_form, form_from_settings, shown_keys (trend/vol always; min_strength and first_touch_only only for mid and confluence, normalised to off otherwise); TREND_LABELS, VOL_LABELS; views accuracy_tiles, conditions_view (flagged first, groups as text, "Stands out"), horizon_view.
- app/backtest_page.py: Gates subheader and widgets; Run pipeline add_features -> accuracy/condition_table/horizon_table -> health_checks -> write_run_report -> runlog.append(report_path=...); Health panel first; Results and Diagnostics tabs; report path caption and "Download report". Feature candle failure degrades to a warning in Diagnostics (not cached) instead of aborting the run.
- app/finder_page.py: report.md caption and "Download report"; "Acting on" describes the handed-over settings (end floored to UTC day of holdout_start before reveal). Profile select already worked.
- app/streamlit_app.py: compares url_path instead of the title; gate keys join BACKTEST_KEYS automatically (taken from default_form); long comment wrapped.
- README.md: Gates, Diagnostics, Health checks (table), Reports, Strategy finder sections; presets and file/env sections updated.
- tests/test_ui_model.py, tests/test_app.py, tests/search/test_finder_page.py: new and adjusted tests. test_app open_app now sets PO3BT_REPORTS to a tmp dir; an autouse fixture limits feature candle loads to the fixture month; tab/error/download-button assertions adjusted for the new Results/Diagnostics tabs, the Health coverage error and the extra download button.

## Tests
- ui_model + finder_page + finder_view: 150 passed. test_app: 251 passed. Full suite: 2108 passed, 1 skipped (9 min).
- New: gate round-trips (including the finder-style row trend=with, vol=high, min_strength=0.25, first_touch=True), A-gates ignored for smt/baseline, shown_keys vs rendered (checkbox added), health first with coverage error, Diagnostics tab, report written to tmp PO3BT_REPORTS and logged, pipeline order, offline feature fallback, gates kept across a finder visit, pending settings with gates, finder profile written to spec.json, report.md download, Acting-on caption.

## Pipeline time (synthetic, 50,000 bets over 365 days, 5m)
accuracy 0.02 s, conditions 0.12 s (52 rows), horizon 0.12 s, features (FeatureSource build over a year of 1m candles plus per-bet lookups, excluding parquet candle load) 0.61 s, health 0.01 s, report 0.31 s. Total about 1.2 s, under the 3 s limit. The candle load for the features is extra I/O (and a network download when the warm-up is not cached: about 7 days before the range for 5m, 84 days for 1h).

## Headless check
Started on port 8597 with env dirs in tmp; /_stcore/health returned ok; / and /strategy-finder both 200. Process tree killed; nothing listening and no python or uv left.

## Concerns
- The features need ~2016 bars of history before the first bet, so a Run can download candles beyond the backtest's own warm-up (1h markets: about 84 days). Handled with a warning, not an abort.
- The first full-suite attempt was lost when my session was interrupted; the rerun passed.
- No engine bugs found. README states the memory advice (1-2 GB per worker) as specified; I could not verify the figure from code.

## Fix round 1
- describe_settings now appends "gates: ..." listing only the gates that are on (trend, volatility, min strength, first touch only); unchanged text with no gates. Run caption, run report Settings, finder descriptions and Acting-on pick it up. No search test pinned the old text.
- Diagnostics (accuracy, conditions, horizon, and the flagged count behind `worth_a_gate`) use in-sample bets only (`in_sample_bets`, `bets[~holdout]`). The Diagnostics tab is labelled "In-sample (before the holdout)" and DIAGNOSTICS_NOTE and the README say so. The report receives the in-sample tables; write_run_report is not editable, so its Accuracy/Conditions/Horizon sections carry no label of their own (the README states the scope).
- Warm-up download documented (README intro, Diagnostics section, Sync caption: about 7/21/85 days for 5m/15m/1h, one-off).
- analyse catches RequestException, BadZipFile, OSError, ArrowInvalid, ValueError for the features and for the tables; shows the same warning; adds a `features_unavailable` Health warning ("features unavailable: <reason>"), which therefore also lands in the report.
- Duplicate red boxes: the Partial data banner is dropped when Health shows `coverage`; the last_quote fill-note error is dropped when Health shows `last_quote`. Report write failure is now a warning. test helper `real_errors` hides only the exact synthetic-cache coverage message.
- README: verdict text copied exactly, report name uses the first 8 hash characters, lowercase profile names, memory softened. Python lines wrapped (README tables left as is).
- New tests: describe gates (none/one/all), holdout-only extreme group not flagged, in-sample-only spy, features failure noted in Health and report, table failure, report write OSError, unreadable report, no new report on a page rerun, finder without report.md, exact horizon columns.
- Results: four requested files pass (test_app 257; others 156); full suite 2120 passed, 1 skipped. Headless: health ok, / and /strategy-finder 200, no errors in the log, process tree killed.
