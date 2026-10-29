# Task 4 report: lookahead guard

File created: tests/sim/test_lookahead.py (no src changes).

## Coverage
Tests 1 and 2 are parametrised over signal x mode x fill (12 cases each), every bet of the clean run is
re-run on a fresh cache (own tmp subdir) with a corruption:
1. test_candles_from_the_decision_never_change_the_bet: all Binance parquets (incl. correlates) x1.5 from B.decision_ts; slug still bet, dir/decision_ts/minute/kind/mid/smt_cycle/entry/quote_ts equal (NaN-aware).
2. test_quotes_before_decision_plus_latency_never_change_the_entry: p_up flipped and trade prices halved for t < decision_ts + latency_s; entry and quote_ts unchanged.
3. test_last_quote_does_read_quotes_before_the_decision: mid, after_close, last_quote; flipped quotes change WIN's entry (or drop the bet).

Bets checked per combination (signal mode fill: bets): mid after_close next_quote 3, trades 2; mid intrabar next_quote 3, trades 2; smt after_close 1/1; smt intrabar next_quote 1, trades 0; confluence after_close 1/1; confluence intrabar 1/1.

## Results
tests/sim/test_lookahead.py: 23 passed, 2 skipped. No leak found in src/po3bt/sim.
Full suite: 1476 passed, 3 skipped, 1 failed: tests/test_ui_model.py::test_form_options_are_exactly_what_the_engine_accepts (not my file; another task's area, not touched).

## Concerns
- Fixture limitation: smt / intrabar / trades yields no bet. Intrabar SMT decides at minute 1 (bear SMT forms on the LOSS bar's first minute), but the fixture times its trades from minute 2, so fill=trades finds no trades. The two tests skip that combination explicitly (pytest.skip with the reason in _build). Fix would be a fixture variant with trades timed at minute 1 for smt.
- ruff is not installed in the env (uv run ruff failed), so lint was not checked.

## Fix round 1
- last_quote test now asserts WIN is bet and its entry differs.
- Quote test asserts the bet set is unchanged and all SAME fields equal. To make the bet set stable, _corrupt_quotes_before takes an optional slug and the test corrupts only that bet's own market: a global corruption before a later bet's decision also halves earlier windows' trades, which legitimately drops their bets (mid/trades lost WIN). Without slug it is the global helper.
- Removed unused import, the no-op replace, and the noqa CASES helper (itertools.product parametrize).
- Removed the smt/intrabar/trades skip: build_synthetic_cache has a new additive keyword smt_minute_trades=False (adds one Down buy 0.30 to LOSS 4 s after minute 1 when intrabar+trades). Default off, so existing expected numbers are unchanged; the guard builds with it on. smt/intrabar/trades now has 1 bet.
- Results: test_lookahead.py 25 passed; tests/sim + tests/test_app.py see below.
tests/sim: 410 passed. tests/test_app.py: 73 failed in the UI (app/streamlit_app.py is modified in the working tree by another task, e.g. the Filters expander assertion at test_app.py:741); not caused by the fixture change (default off).

## Fix round 2
The quote test again corrupts globally (every market's prices and trades with t < X.decision_ts + latency_s) and asserts only on X: still present, and all SAME fields (incl. entry, quote_ts) unchanged. The bet-set-equality assertion and the slug argument of _corrupt_quotes_before are removed (the candle test never had the set assertion). test_lookahead.py 25 passed; tests/sim 410 passed.
