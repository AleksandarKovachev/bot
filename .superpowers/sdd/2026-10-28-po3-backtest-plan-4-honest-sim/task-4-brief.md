### Task 4: The lookahead guard

**Files:**
- Create: `tests/sim/test_lookahead.py` (and a fix in `src/po3bt/sim/` if a test exposes a leak)

**Interfaces:**
- Consumes: `build_synthetic_cache(tmp, intrabar=…, correlates=…, trades=…)`,
  `one_minute_path` and `run_backtest`.

- [ ] **Step 1: Write the tests**, parametrised over:
  - signal ∈ {mid, smt, confluence};
  - mode ∈ {after_close, intrabar};
  - fill ∈ {next_quote, trades}.

  smt and confluence use `correlates=True`, and trades uses `trades=True`. Helpers:
  - `_corrupt_candles_from(cache_dir, ts)`: in every Binance parquet, multiply O/H/L/C of the
    candles with `ts >= ts` by 1.5.
  - `_corrupt_quotes_before(cache_dir, asset, duration, ts)`: set `p_up = 1 - p_up` for the
    price points with `t < ts`, and halve the price of the trades with `t < ts`.

  Tests:
  - `test_candles_from_the_decision_never_change_the_bet`: for every bet B of a clean run, a
    fresh cache gets `_corrupt_candles_from(B.decision_ts)`. B's slug is still bet, with equal
    `dir`, `decision_ts`, `minute`, `kind`, `mid`, `smt_cycle`, `entry` and `quote_ts`.
  - `test_quotes_before_decision_plus_latency_never_change_the_entry`: for every bet B, a fresh
    cache gets `_corrupt_quotes_before(B.decision_ts + s.latency_s)`. B's `entry` and
    `quote_ts` are unchanged.
  - `test_last_quote_does_read_quotes_before_the_decision`: after close, mid, `fill="last_quote"`,
    the corrupted quotes change WIN's entry. This documents why it is invalid.

  Settings come from `dataclasses.replace(settings, signal=…, mode=…, fill=…)` on the fixture's
  settings. Signal smt reads `smt_settings` as `tests/sim/test_backtest.py` does.
- [ ] **Step 2: Run them.**
  - Run: `uv run pytest tests/sim/test_lookahead.py -q`
  - Expected: PASS. A failure is a leak: fix it in `src/po3bt/sim/` and record the cause in the
    report.
- [ ] **Step 3: Checkpoint.**

---

