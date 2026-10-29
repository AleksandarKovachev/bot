# Task 4 report

Status: done. Created `src/po3bt/search/report.py` and `tests/search/test_finder_report.py` (24 tests).

Tests: `tests/search` 88 passed. Full suite: 1863 passed, 1 skipped, 1 failed. The failure is `tests/search/test_finder_runner.py::test_run_configs_shares_series_within_a_chunk` (smt_calls 2 != 1). That is the runner task's file, not mine. I did not fix it.

Decisions and concerns:
- `summary()` has no `edge` key, so the report adds `edge = win_rate - break_even` to the walk-forward summary, the baseline `pre`/`oos` summaries and the holdout summary.
- The leaderboard holds only the top 25 by score, but the recommendation can rank lower because of the min-bets rule. `build_report` therefore also stores `recommendation_row`. `verdict` looks in the leaderboard first and falls back to that row. If neither exists, the folds check and the +1¢ check fail.
- `verdict` returns early with only the "no candidate" message when there is no recommendation. Otherwise it collects every failed check, in the brief's order.
- `p_holm` uses a cheap binomial p-value, identical to `summary`'s `p_value`, for all non-empty candidates. The bootstrap `summary` is run only for the 25 leaderboard rows.
- Candidates with 0 bets are left off the leaderboard.
- `reveal_holdout` reads `bets_dir/<settings_hash>.parquet`, takes bets with `start_ts >= holdout_start(spec)`, applies the recommendation's filter, and rewrites `report.json` atomically. It uses a local temp-file plus `os.replace` helper with a PermissionError retry; no shared generic JSON writer exists.
- `count_reveals` counts entries with the same asset and duration whose range overlaps [start_ts, end_ts). It skips corrupt lines. Reveals are logged with the spec's `start_ts` and `end_ts`.
- ruff is not installed in the uv environment, so I did not lint.
- I found no bugs in evaluate.py.

## Fix round 1

Done. `tests/search`: 125 passed (full suite not re-run).
- space.py: `fixed_configs` always adds the 9 baselines. Tests updated; the drawn-config count in the smt-cycles test is now 69 (80 - 2 - 9).
- report.py `verdict`:
  - Empty baselines give "no baselines to compare against".
  - A baseline is exempt only when every non-None pick has its hash.
  - Every numeric check is NaN/None-safe.
  - A zero or missing fold count fails without dividing.
- Leaderboard ties break by (-score, -pnl, key).
- `build_report` raises ValueError when any candidate bet has `start_ts >= holdout_start`.
- `_equity` returns [] for empty candidates.
- `reveal_holdout` appends the reveal record before rewriting report.json.
- Tests added or changed:
  - parametrized failures now assert `failed == [message]`;
  - NaN/None cases;
  - partial-baseline-pick probe and full-pick exemption;
  - stability rewritten (picks B,B,B,B,A|all,A|NY give 2/6, which proves a hash comparison);
  - tie-break;
  - holdout-leak ValueError;
  - `recommendation_row` fallback, in both build_report and verdict;
  - zero folds;
  - exact reveal-record keys and range;
  - a log failure leaves report.json unchanged;
  - empty candidates.
