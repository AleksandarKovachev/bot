# Task 1 report

Status: DONE (with noted concerns)

Files created: src/po3bt/search/__init__.py, spec.py, space.py; tests/search/test_finder_spec.py, test_finder_space.py (no __init__.py, matching other test folders).

Tests: tests/search 37 passed. Full suite: 1690 passed, 29 failed, 1 skipped; failures are in tests/sim (e.g. test_intrabar_mode.py) which parallel implementers are editing. None in tests/search. Not touched.

Decisions / concerns
- FILTERS is product(sessions, caps) with sessions outer: ids[0]="all|0.99", ids[1]="all|0.60", last="no-none|0.52". The brief's example "Asia|0.60" as the second id is ambiguous; if caps should be the outer loop, swap the two loops in space.py.
- Random draws set only the fields the family uses (mid/po3 for mid, smt for smt, both for confluence); the rest stay at defaults so draws do not create effectively duplicate configs with distinct hashes. max_minute is set only for intrabar draws; confluence_k only for after_close confluence.
- rule_n is drawn 2..size only for "atleast"; "any"/"all" keep rule_n=1. Multi-timeframe draws may still pick rule "any".
- Fixed smt/confluence configs use SmtCfg defaults on smt_tfs=("5m",), so some default cycles do not run there (the cycle-runs-on-tf guarantee applies to random draws only).
- FinderSpec also rejects an unknown regime (ValueError). Gate fields left at their defaults.
- holdout_start verified against run_backtest holdout flag for fracs 0.2/0.37/0.5/0.83 on the synthetic cache (bets' start_ts >= boundary == holdout).
- ruff is not installed in uv env, so no lint/format run.

## Fix round 1
- space.py: drawn tfs and smt_tfs are sorted by TF_SECONDS; "atleast" drawn only for size >= 3 with rule_n in 2..size-1 (size 2 draws any/all).
- spec.py: FinderSpec rejects an asset not in sim.backtest.SYMBOLS (ValueError).
- Tests: sorted-timeframes test, no-atleast-equals-all test (A and B), budget=1 equals fixed_configs by hash and order, holdout test asserts any and not all (fraction 0.83 put every bet in the holdout, replaced by 0.6), unknown-asset case.
- tests/search: 40 passed excluding test_finder_evaluate.py; that file (other implementer) has a failing test_make_folds_months_for_long_range, untouched.
