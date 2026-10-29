# Task 2 report
Status: DONE.
Files: new src/po3bt/sim/memo.py, src/po3bt/search/runner.py, tests/sim/test_memo.py, tests/search/test_finder_runner.py; modified src/po3bt/sim/backtest.py (memo param, _Series helper), src/po3bt/data/store.py (data_stamp). app/streamlit_app.py untouched.
Memo key additions vs the brief (all so a hit never returns another input's series):
- every key starts with str(cache_dir);
- "candles"/"bars"/"mid" start/end are the LOADED range (start_ts - warmup, window-grid end), since warm-up varies by signal/tfs/cycles/gates;
- "smt" key also has s.asset (correlates differ per asset); tf bars of correlates keyed by their own symbol.
- Only smt_series is memoised (not smt_signal_series, which depends on s.smt state/rules).
run_backtest does not mutate candle/bar frames (checked). Deciders got an extra `series` arg (internal only).
_run_chunk mkdirs bets_dir. Chunk size follows the brief formula, so <=4 configs at workers=1 are one config per chunk (no memo sharing across them).
Tests: new 13 pass; tests/sim + runner 466 pass; full suite 1872 passed, 1 skipped.

## Fix round 1
Done: items 1-8.
- binance._write_parquet: per-process temp name, os.replace retry, a denied replace with an existing destination counts as done, temp always cleaned. Tests: 4 spawned processes writing one path, plus two PermissionError unit tests (tests/data/test_binance.py).
- backtest: loaded_range(s) and candle_symbols(s) exposed; _Series no longer takes frames (bars key built from self.candles(symbol); candles loaded once per run); _load_candles lost cache_dir.
- runner: warms each symbol once over the union of ranges before the pool (workers > 1); SeriesMemo(16) per chunk, mid/smt entries discarded when group_key changes (SeriesMemo.discard); bets_cache_dir hashes (stamp, BET_DTYPES, COUNT_KEYS, ENGINE_VERSION=1); progress counts skipped configs as done, as_completed; workers < 1 raises ValueError.
- New tests: memo-key chain over 15 configs (po3, dr_width, mid cfg, tf, warm-up, asset, intrabar, baseline, smt cycles/tol/tf, confluence) vs plain; bar-count test for warm-up start. Mutation check: dropping s.po3, the smt tol, the candles start or the mid symbol fails the chain test; dropping the start from the mid or bars key fails the bar-count test only (a settled warm-up leaves results alike, so results cannot show it). All reverted.
- Heads-up: after a parquet round trip pandas returns str dtype for string columns (object in memory); tests compare with check_dtype=False.
- Full suite: 1954 passed, 1 skipped, 1 failed: tests/test_app.py::test_app_values_typed_under_unchanged_bounds_survive_reruns (app owner's file, not touched).

## Fix round 2
- MEMO_ENTRIES = 48; on a group_key change the chunk drops the old group's bars, mid and smt entries and keeps candles.
- _warm_candles calls backtest._check_supported on each config, so an unsupported asset gives the same ValueError as run_backtest.
- Tests: count spies over _run_chunk (4 same-group configs, smt with 3 smt_tfs and confluence 3+3: load 4, resample 12, mid 0/3, smt 3, each once); cap and discard test; warm-range union test; unsupported-asset test; "smt asset" step (asset eth, same cycles/tol/tf) in the key chain.
- Mutations checked and reverted: cap 16 fails 3 tests; keeping bars on a group change, dropping candles on a group change, warming only the first range, and dropping the asset from the smt key each fail a test.
- Not pinned: `end` in the keys. The fixtures have no markets past the range, so results cannot differ with a different end (intrabar reads minutes only of existing windows).
