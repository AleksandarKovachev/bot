# Task 6 report: multipage app and Strategy finder page

Status: DONE.

## Files
- New: `app/backtest_page.py`, `app/finder_page.py`, `src/po3bt/search/view.py`, `tests/search/test_finder_view.py`, `tests/search/test_finder_page.py`.
- Modified: `app/streamlit_app.py` (set_page_config + st.navigation), `tests/test_app.py` (3 tests appended + `utc_midnight` import). `ui_model.py`, `spec.py`, `report.py` untouched.

## Moving the page
- `backtest_page.py` is the old body. Only changes: `set_page_config` removed (it runs once in the entry), and `apply_pending_settings` added (below). `apply_preset_to_sidebar` was split into `current_base_form`, `sidebar_base` and `write_form_to_sidebar`, with the same behaviour.
- `AppTest.from_file("app/streamlit_app.py")` drives the Backtest page fine with st.navigation. All 231 existing tests in `tests/test_app.py` pass unchanged through the entry file (no import-path change needed). New test `test_app_entry_serves_the_backtest_page`.

## Pending settings (Open in backtester)
- `apply_pending_settings()` runs at the top of the sidebar, before the preset picker. It does `settings_from_dict` and `form_from_settings`, and writes the sidebar keys (N and minute bounds via `_x_bound` markers, as for a preset). It sets the selected preset to Custom.
- Unlike a preset it also carries asset, duration, dates and holdout % (a finder strategy belongs to its market and range).
- ValueError shows `st.error("This strategy cannot be shown in the sidebar: <error>")` in the sidebar, once.

## view.py
- `verdict_banner` is re-exported from `report.py`; `PROFILES` exists, so the Profile select is on the page (default balanced).
- Also has `leaderboard_frame`, `baselines_frame` (columns "Pre-holdout (all, cap 0.99)" and "OOS (on the picks' filters)"), `picks_frame`, `walk_forward_figure`, `list_runs`, `summary_tiles_of`, `reveal_note` and `unclean_note`.
- Also has `default_runs_root` (`PO3BT_RUNS`, default `<repo>/runs`), `strategy_settings(row)`, `recommendation_row` and `recommended_slugs`.
- `strategy_settings` applies the row's filter (sessions and price cap) onto the row's settings. The finder filters bets after the backtest, so the raw row settings would not reproduce the strategy. Open in backtester, Save as preset and Re-run all use it.

## Page behaviour notes
- Start writes `runs/search/<job id>/spec.json` and calls `start_job` with the documented argv and lock `finder-{asset}-{duration}`. `--runs-root` is appended only when `PO3BT_RUNS` is not the default, so the argv equals the brief's in the normal case.
- Actions act on the selected leaderboard row, else on the recommendation. AppTest cannot set dataframe selection, so tests cover the fallback path only.
- Reveal text: "Holdout revealed N time(s) on this range or an overlapping one." plus a `st.warning` "revealed N times — no longer clean" from N >= 2.
- "Re-run with real trades" shows pre-holdout tiles only. The holdout tiles appear only after the reveal. Showing them earlier would leak the holdout through a full-range `run_backtest`.
- Jobs panel: a small copy in the finder page (the Backtest one lives in a script and also clears `last_run` on sync).
- Run without `report.json`: a 2 s fragment shows its job progress, found by the run dir in the job's argv, and reruns when the report appears.

## Tests
- `test_finder_view.py` 11, `test_finder_page.py` 14, `test_app.py` 234. Full suite: 2058 passed, 1 skipped (7m35s). No failures in the other implementer's files.
- Tests use `PO3BT_RUNS/JOBS/STRATEGIES/REVEALS/CACHE` pointing at tmp. `runs/` and `strategies/` were never written.

## Headless check
- `uv run streamlit run app/streamlit_app.py --server.headless true --server.port 8598` (with tmp env vars): `/_stcore/health` returned ok, `/` and `/strategy-finder` returned 200.
- Plain HTTP only serves the static shell. The scripts run over a websocket, so page execution is covered by the AppTests, not curl.
- Killed with `taskkill /T /F`. No listener and no uv or streamlit process remains.

## Concerns
- Streamlit drops widget keys of widgets not rendered on a page, so the Backtest sidebar resets to defaults after visiting the finder, except when `pending_settings` is applied.
- `report.py` `_FILTERS_BY_ID` is built from the balanced filters only (a superset of the other profiles' caps, so it works today).
- The `st.dataframe` row selection is untested under AppTest.
- Test file `test_app.py` import list was already unsorted; `utc_midnight` was appended after `shown_keys`.

## Fix round 1
- 1. New `search/paths.py` (`default_runs_root`, `RUNS_ENV`). The CLI's `--runs-root` now defaults to it, `view` re-exports it, and the page never passes the flag. CLI test: no flag plus `PO3BT_RUNS` puts the cache under the env root.
- 2. `view.handover_settings`: until `report["holdout"]` is set, Open in backtester, Save as preset and Re-run use `end_ts` = UTC-day floor of `holdout_start`. The page shows a "holdout stays locked" caption. Tests cover before and after the reveal.
- 3. The entry file keeps the widget keys of the page that is not drawn in the run. A first version that assigned all keys every run broke `test_app_values_typed_under_unchanged_bounds_survive_reruns`, because assigning a drawn widget's key pushes its value to the browser. The `_x_bound` markers are plain state, so they survive. Test: asset and premium kept across finder and back.
- 4. The leaderboard key is `f_leaderboard_<run name>`, with `view.selected_row` bounds-checked and unit-tested.
- 5. The finder holdout slider is 10-50 in steps of 5. `apply_pending_settings` raises for a holdout % outside the backtest slider, and the page shows the error (test with 0.05).
- Minors done: the real-trades re-run ends before the holdout until it is revealed, with a try/except to `st.error` and a `no_trades` caption. `start_job` OSError/ValueError shows `st.error` and removes the run dir. The "Acting on" caption uses `describe_settings`. The empty leaderboard text uses `NO_ELIGIBLE`. New tests: verify slugs pre-holdout, `recommended_slugs`, `strategy_settings` (no-none and cap), and the banner asserts the known `pre_holdout_pass` warning. `build_report` is not called by the page.
- The real-trades re-run result is keyed by run (`f_trades_rerun_<run name>`), with a page test that a second run shows none.
