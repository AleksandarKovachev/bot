# Task 2 report: signal gates

Status: DONE (with concerns below).

Changed: src/po3bt/settings.py, src/po3bt/sim/backtest.py, tests/sim/test_backtest.py,
tests/sim/test_lookahead.py, tests/sim/test_intrabar_mode.py (COUNT_KEYS/OUTCOMES/partition
gained `gated`), tests/test_settings.py. presets.py / settings_from_dict untouched: generic over
fields, round-trip verified (new case with all gates on).

Implementation: TREND_FILTERS/VOL_FILTERS, four fields + validation; `gated` count after
`filtered`; `_gated` after `_allowed`, before pricing; one FeatureSource per run on the loaded
chart candles; warm-up extended to max(signal warm-up, features.warmup_s) only with trend/vol gate.
Carry-over (a): decide(t0) now runs for unresolved/fee_unknown windows and records the touch;
they still count only unresolved/fee_unknown, not signals. (b) edge tests added (4 windows
apart, and _record_touch at exactly TOUCH_WINDOWS is a first touch). (c) formatting done.

Tests: sim + settings + full suite: 1800 passed, 1 skipped (before two last cosmetic reflows;
test_backtest.py re-run: 180 passed).

Concerns:
- test_lookahead has min_strength and first_touch_only parametrisations only; the all-four-gates
  case waits for the Plan 5 finder_cache fixture.
- Trend/vol gate tests need days of warm-up the one-month synthetic cache lacks; they use a
  `clipped_warmup` fixture (clamps load_1m start to MONTH_START_TS) and a fake FeatureSource for
  the pass/fail logic. On the synthetic cache vol is always unknown and trend always flat.
- src/po3bt/ui_model.py has an outcomes table without "gated" (owned by another implementer);
  its tests pass now, but a gated window would be missing from its breakdown.
- tests/test_settings.py line ~311 (pre-existing) is >100 columns.


## Part 2c: gates on the finder cache (tests only)

Files: `tests/sim/test_lookahead.py`, `tests/sim/test_backtest.py`. No source changes.

Finding that shaped the tests: with a trend or volatility gate on, the run loads `warmup_s("5m")` = 169.25 h
(7 days) of 1m candles before `start_ts`. The finder cache has only 26 h before 2025-01-06, so a run
started at `START_TS` reaches into 2024-12 and calls the network (the no-network guard fires). Both
new test sets therefore start the run at `START_TS + 3 days` (2025-01-09), which keeps the load inside
the cached January file. Features are known from then on (vol history of 504 bars is satisfied).
This is a property of the fixture/warm-up pairing, not a bug in backtest.py.

### test_lookahead.py (all four gates: vol high, trend with, min_strength 0.1, first_touch_only)
Exact requested gate values yield bets, no fallback values needed. Gated bets on the finder cache
(windows 7200): mid 34, baseline (momentum) 1188 (mid ungated 349, baseline ungated 7200).
- `test_all_gates_never_change_a_bet_with_the_candles_from_the_decision`: mid/next_quote (34 bets),
  mid/last_quote, baseline/next_quote (1188 bets). Candles with ts >= decision_ts corrupted.
- `test_all_gates_never_change_the_entry_with_the_quotes_before_decision_plus_latency`: mid and baseline,
  next_quote only (last_quote legitimately reads quotes before the decision). Quotes/trades before decision+latency corrupted.
- At most 5 bets checked per case: `_spread` picks evenly spaced bets by decision_ts, first and last included.
  Each check copies the clean cache, corrupts, re-runs; asserts bet present and all SAME fields unchanged.
- Runtime: 5 tests 29 s (about 4 s per case, module-scoped cache build 4.6 s).

### test_backtest.py (real FeatureSource, no fakes)
`test_real_features_gate_exactly_the_bets_the_diagnostics_label_otherwise`, two params, on a module-scoped
ungated mid run (349 bets) plus `add_features`:
- trend_filter="with": 173 of 349 pass (trend_rel == "with"), 176 gated.
- vol_filter="high": 95 of 349 pass (vol_bucket == "high"), 254 gated.
Asserts: gated slugs equal the labelled ungated slugs in order; whole bets frame equal to the ungated subset;
counts gated == dropped, bets + gated == ungated bets, signals unchanged, outcome counts sum to windows
(invariant); non-trivial (some pass, some gated).
Runtime: 11 s (6.5 s fixture setup).

### Runs
- tests/sim/test_lookahead.py + test_backtest.py new tests: pass.
- Whole tests/sim: 469 passed in 158 s.
- ruff is not installed in the uv env (not run).


## Part 2c fix round 1: gate-adversarial candles (tests/sim/test_lookahead.py only)

Added `test_candles_from_the_decision_never_flip_a_gate_on_a_bet`, parametrised by kind (calm, reverse) x
(mid/next_quote, mid/last_quote, baseline/next_quote) = 6 cases, at most 5 evenly spaced bets each.
Existing cases untouched.
- calm: every chart/correlate 1m candle at ts >= decision_ts becomes O=H=L=C= the last close before the decision.
- reverse: from the decision, close walks against X's direction by 0.1 % of the price per minute (6 %/h), capped at 360 minutes
  then flat (keeps prices positive; uncapped it went negative over 28 days).
- Strength proof, per bet: the clean vol bucket / trend_rel at the decision equals the gate value (high / with);
  FeatureSource on the corrupted candles at decision_ts + 2 h (reads them) gives a different label
  (calm: vol bucket != high; reverse: trend_rel != with). Asserted for all checked bets, so both flips hold.
- Then X present and all SAME decision fields unchanged.
- Note: comparing against the CLEAN value at the probe time failed (clean vol at +2 h is often already "low"
  by chance), so the comparison is against the bet's own clean value at its decision, which is what a leak would change.
- Runtime per case: 6 to 7 s (6 cases about 50 s). test_lookahead.py: 42 passed in 84 s. tests/sim: 478 passed in 226 s.
