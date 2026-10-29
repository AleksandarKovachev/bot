# Task 3 report: signal diagnostics

## Implemented
`src/po3bt/stats/diagnostics.py`: CONDITIONS, FLAG_Q, FLAG_MIN_N, accuracy, strength_bucket, bh, condition_table, horizon_table.
- accuracy: bootstrap CI on a copy with fee_ps=0 (pnl column synthesised as won-entry if absent, since day_block_bootstrap needs it).
- condition_table: skips absent conditions; builds strength_bucket from `strength` when present and no `strength_bucket` column; groups with NaN condition values are dropped by groupby (except strength, which gives "n/a"). Rest hit rate is computed over rows with a non-null condition value.
- horizon_table: map of start_ts -> +1/-1 for resolved markets; unresolved/missing skipped; n=0 gives NaN hit_rate.

## TDD
RED: collection error ModuleNotFoundError (module missing). GREEN: 17 passed. One of my own tests was initially wrong (noise groups compared against a planted rest differ legitimately); fixed the test design (independent `kind` condition as noise), not the code.

## Full suite
`uv run pytest -q`: collection error in tests/stats/test_health.py (health module, not mine). With that ignored: 1419 passed, 1 skipped, 1 failed: tests/test_ui_model.py::test_form_options_are_exactly_what_the_engine_accepts ('month' extra in breakdown options; not my files).

## Files
src/po3bt/stats/diagnostics.py, tests/stats/test_diagnostics.py (new only).

## Concerns
ruff not available via uv, so lint/format not checked. Group values keep their native dtype (e.g. int hour), not strings.
