# Task 1a report
Built src/po3bt/stats/features.py (constants, FeatureSource, vol_bucket, trend_rel, warmup_s, add_features, FEATURE_COLUMNS).
Reused po3.atr_series, bars.resample, polymarket.WINDOW_S, binance.load_1m, backtest.SYMBOLS (imported lazily inside add_features, since backtest will import TOUCH_WINDOWS from features -> avoids a cycle).
mid_reaction.py: new reaction_strength(c, band) and a float64 `strength` column (before `reason`); intrabar.py detail gains "strength" (NaN when no band).
FeatureSource computes the vol percentile series once (O(bars*lookback) numpy loop) and looks up by searchsorted on close_ts <= decision_ts; htf_trend uses 1h bars the same way.
Tests: tests/stats/test_features.py (new), tests/signals/test_mid_reaction.py, tests/signals/test_intrabar.py (strength asserts, closed-minute equality), and tests/sim/test_intrabar_mode.py (two expected TfReading details gained "strength"; broken by the detail change).
Full suite: 1520 passed, 3 failed at the time; the 2 intrabar_mode failures were mine and are fixed (file re-run 111 passed). Remaining: known tests/test_ui_model.py::test_form_options_are_exactly_what_the_engine_accepts.
Concerns: vol_pct treats "previous values" as non-NaN ATR/close values; tests/sim/test_intrabar_mode.py edit is outside the named files (needed). Backtest.py (part 1b) must pick up `strength` from the series/detail.

## Part 1b

Status: DONE. `strength` (float64, after `mid`) and `first_touch` (bool, after `strength`) bet columns added in `src/po3bt/sim/backtest.py`.
- strength: `_MID_DETAIL` gains "strength" (after close, series row); intrabar reads `detail["strength"]`; `_Decision.strength` defaults NaN.
- first_touch: `_record_touch` keeps `(mid, dir) -> [decision_ts]`, called right after `counts["signals"]`, before filters and pricing; open interval `(ts - TOUCH_WINDOWS*window_s, ts)`; NaN mid -> True. No cycle (features.py imports nothing from backtest). Docstring updated.
- Tests: test_backtest (BET_COLUMNS, golden, dtypes, series equality, WIN/NO_PRICE second touch under next_quote, price-cap-dropped signal still a touch, SMT bet NaN/True); test_lookahead (SAME + baseline after-close, momentum yields bets for each fill); test_intrabar_mode fakes given "strength".
- Results: tests/sim 424 passed; full suite 1631 passed, 1 skipped, 1 Windows PermissionError flake (os.replace on tmp parquet) in test_intrabar_lookahead[tfs0-down], which passes on rerun.
- Concern: unresolved / fee_unknown windows are skipped before decide, so their signals do not count as touches.
