# Task 3 report
Status: DONE_WITH_CONCERNS
Files: src/po3bt/search/evaluate.py, tests/search/test_finder_evaluate.py (new)
Tests: tests/search 58 passed; full suite 1800 passed, 1 skipped.
Concerns:
- score() does not call metrics.summary: summary runs a 2000-rep bootstrap, too slow per candidate x fold, and its Wilson uses the two-sided Z_95. score computes wins/n/break-even (mean entry+fee_ps) directly with the one-sided z.
- An earlier tests/search run showed test_finder_spec holdout[0.83] failing (not my file); it passed on rerun (parallel edits).
- ruff is not installed, so no lint run.
- walk_forward with an empty OOS returns bets.iloc[0:0] of the first candidate (columns preserved).

## Fix round 1
- walk_forward vectorised: per candidate one searchsorted + bincount cumulative totals (n, wins, sum entry+fee_ps, pnl); score/tie-break from scalars via shared _score_from/_wilson_lower; only the pick is sliced for OOS. 600x5000x10 folds takes ~0.57s. recommend uses the same scalar path. OOS uses concat(ignore_index=True).
- New tests: pnl tie-break (walk_forward and recommend), bet at fold start, inclusive eligibility, holm NaN, 183-day threshold, reference-loop equivalence (seeded), speed guard, assert_frame_equal OOS with distinct A/B timestamps, empty-OOS columns.
- Each of the four wrong versions (a-d) was applied temporarily; the matching test failed; reverted.
