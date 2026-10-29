# Task 7 report: XRP and DOGE

## Status
DONE for the four symbol tables and the slug tests. Full suite has 6 failures in `tests/test_app.py`, which is outside this task and was not touched (details below).

## Changes

### Source
- `src/po3bt/sim/backtest.py`: `SYMBOLS` gains `"xrp": "XRPUSDT"`, `"doge": "DOGEUSDT"`. Reformatted to one entry per line because the single-line form exceeded 100 columns.
- `src/po3bt/data/polymarket.py`: `LONG_NAMES` gains `"xrp": "xrp"`, `"doge": "dogecoin"`. Reformatted to one entry per line for the same reason.
- `src/po3bt/data/sync.py`: `BINANCE_SYMBOLS` gains `xrp` → `["XRPUSDT", "BTCUSDT", "ETHUSDT", "SOLUSDT"]` and `doge` → `["DOGEUSDT", "BTCUSDT", "ETHUSDT", "SOLUSDT"]`.
- `src/po3bt/indicator/smt.py`: `CORRELATES` gains `xrp` and `doge` → `("BTCUSDT", "ETHUSDT", "SOLUSDT")`.

### Tests
- `tests/data/test_polymarket.py`: added `test_slug_for_xrp_5m`, `test_slug_for_doge_1h_uses_the_dogecoin_long_name`, `test_slug_for_xrp_1h_uses_the_xrp_long_name` next to the existing slug tests, with the values from the brief. The existing `test_slug_for_unknown_asset_raises` used `"doge"` as its unknown asset, which now resolves, so it uses `"ada"`.
- `tests/sim/test_backtest.py`:
  - `test_the_symbol_tables_agree` already existed. Extended to assert that `SYMBOLS`, `BINANCE_SYMBOLS`, `CORRELATES` and `LONG_NAMES` have the same key set, and that `xrp` and `doge` are included. Added the `LONG_NAMES` import.
  - `test_unsupported_settings_raise_value_error` parametrization used `{"asset": "doge"}` as the unsupported case. Changed to `{"asset": "ada"}`.

## TDD evidence
- Before the source change: the 3 new slug tests and `test_the_symbol_tables_agree` failed (`unknown asset: 'xrp'`, and the set assertion failed).
- After the source change: `tests/data/test_polymarket.py` and `tests/sim/test_backtest.py` pass, 309 passed.

## Full suite (`uv run pytest -q`)
1539 passed, 1 skipped, 6 failed. All 6 failures are in `tests/test_app.py`:
- `test_app_run_counts_the_configurations_tried_and_logs_every_run`
- `test_app_run_on_a_range_ending_at_todays_midnight_needs_no_network`
- `test_app_run_counts_configurations_on_overlapping_ranges_but_not_disjoint_ones`
- `test_app_blocks_a_run_on_partial_data_unless_allowed`
- `test_app_run_anyway_on_partial_data_shows_the_results_and_the_banner`
- `test_app_run_offers_one_breakdown_tab_per_dimension`

They are UI-layout assertions (extra "Month" tab, extra "Filters (New York time)" expander), not asset assertions. Running `tests/test_app.py` alone gives 114 passed, so the failures come from the other implementers' in-progress `app/` and `ui_model.py` work. Not fixed, per instructions.

## Hard-coded asset lists checked
- `src/po3bt/ui_model.py` derives `ASSETS = tuple(SYMBOLS)`, so the UI picks up xrp and doge automatically. `tests/test_ui_model.py` asserts `set(ASSETS) == set(SYMBOLS)`, which still holds.
- `sync.py` and `parity.py` CLI `choices` derive from `BINANCE_SYMBOLS`, so they pick up the new assets.
- No test or helper asserts exactly `{"btc","eth","sol"}`. The only hard-coded asset strings were the two `"doge"` negative cases above.
- `tests/fixtures/synthetic_cache.py` and `tests/test_app.py` were not edited.

## Files not touched
`tests/sim/test_lookahead.py`, `tests/fixtures/synthetic_cache.py`, `src/po3bt/ui_model.py`, `app/`, `tests/test_ui_model.py`, `tests/test_app.py`. No git state-changing commands were run.

## Concerns
- The brief's values were used as written; I did not re-verify them against live Gamma or Binance.
- Only the two negative-case `"doge"` usages were changed. No other test depended on doge being unsupported.
- The 6 `test_app.py` failures in the full run need a look from whoever owns the UI work. They pass in isolation.
