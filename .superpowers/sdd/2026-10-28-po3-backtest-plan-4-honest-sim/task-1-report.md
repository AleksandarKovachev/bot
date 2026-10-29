# Task 1 report: fill models and settings

Implemented `Fill`, `next_quote_fill`, `last_quote_fill`, `trades_fill` in src/po3bt/sim/fees.py; `FILLS` and fields `fill`, `latency_s`, `max_wait_s`, `fill_window_s` (after `confluence_k`) with validation in src/po3bt/settings.py. backtest.py untouched.

RED: `uv run pytest tests/sim/test_fees.py tests/test_settings.py -q` -> ImportError: cannot import name 'Fill' from 'po3bt.sim.fees'.
GREEN: same command -> 125 passed.
Full suite: `uv run pytest -q` -> 1339 passed, 1 skipped.

Files: src/po3bt/sim/fees.py, src/po3bt/settings.py, tests/sim/test_fees.py, tests/test_settings.py.

Notes: last_quote_fill's quote_ts = decision_ts - age (equals t for integer timestamps). trades_fill and next_quote_fill raise ValueError on direction not in (+1,-1), like entry_quote. trades_fill skips trades with non-positive price/size. Added fill/latency/max_wait/fill_window cases to the every-field-changes-hash parametrization plus defaults and validation tests.
Concerns: none.
