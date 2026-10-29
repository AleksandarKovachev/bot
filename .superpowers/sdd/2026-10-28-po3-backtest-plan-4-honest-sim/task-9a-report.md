# Task 9a report
Implemented in src/po3bt/stats/metrics.py: SUMMARY_KEYS + p_boot/edge_ci_low/edge_ci_high (appended), BOOT_REPS=2000, BOOT_SEED=0, vectorised day_block_bootstrap (per-UTC-day aggregate, reps x D integer matrix from default_rng(seed)), summary fills keys (NaN when empty), BREAKDOWN_BY gains month (computed in breakdown via _utc_month), edge_at (fee_rate==0 -> no fee, price capped 0.99, bet_result).
TDD: RED = ImportError for BOOT_REPS on collection; GREEN = tests/stats/test_metrics.py 57 passed.
Tests added: all-win/all-lose p_boot, seed determinism, one-day degenerate CI, UTC date grouping, empty NaN, CI brackets, speed (<1s), summary keys, month order, edge_at hand-computed/cap/no-fee/empty.
Full suite (ignoring tests/test_jobs.py, which fails to collect: po3bt.jobs not yet present): 1386 passed, 4 failed, 1 skipped.
Failures not mine: tests/data/test_sync.py (3, sync CLI work) and tests/test_ui_model.py::test_form_options_are_exactly_what_the_engine_accepts (BREAKDOWN_TABS lacks "month" until the UI task adds ("month","Month")).
ui_model.summary_tiles picks keys explicitly, so extra summary keys break nothing.
Files: src/po3bt/stats/metrics.py, tests/stats/test_metrics.py. ruff not available via uv, so no lint run.
