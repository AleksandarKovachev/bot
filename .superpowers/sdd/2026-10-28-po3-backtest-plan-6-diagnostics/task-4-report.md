# Task 4 report: health checks

Status: DONE
Files: src/po3bt/stats/health.py (new), tests/stats/test_health.py (new)

Implemented: frozen Check(level, code, message); health_checks(...) with all 15 codes, verbatim messages,
stable sort error/warning/info keeping table order. range_share not in po3bt.data.coverage, so computed inline.
TDD: RED = collection ImportError (no health module); GREEN = 34 passed in tests/stats/test_health.py.
Full suite: 1453 passed, 1 skipped, 1 failed: tests/test_ui_model.py::test_form_options_are_exactly_what_the_engine_accepts
(set mismatch, extra 'month'; not my files, another task's in-flight change).

Interpretations: fill_delay = entry_delay_s > 60; lost_signals = (no_price+no_fill)/signals (no_trades not counted,
per brief wording); few_big_wins = total>0 and total minus 10 best < 0; clustered = share with first_touch False;
clustered_significance = p_value<0.05 and p_boot>=0.05 (NaN p_boot never fires); mixed_regimes lists sorted regimes.
Empty bets: no crash, few_bets only.
Concern: the 0.05 significance threshold was not specified in the brief.

## Fix round 1
- few_big_wins now fires at without_best <= 0 (total > 0); tests: exactly-zero warns, 0.01 case does not.
- lost_signals includes no_trades; new test.
- Imports COVERAGE_MIN and range_share from po3bt.data.coverage; inline share and own constant removed.
- first_touch NaN treated as True via fillna(True).
- Ordering test now includes last_quote error before coverage_month warning.
- tests/stats/test_health.py: 36 passed.
