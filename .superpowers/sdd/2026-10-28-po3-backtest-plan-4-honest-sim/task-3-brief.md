### Task 3: The backtest prices by the fill model

**Files:**
- Modify: `src/po3bt/sim/backtest.py`, `tests/fixtures/synthetic_cache.py`, `src/po3bt/ui_model.py`
  (only the `entry_age_s` references, renamed to `entry_delay_s`)
- Test (and update): `tests/sim/test_backtest.py`, `tests/sim/test_intrabar_mode.py`, `tests/test_ui_model.py`,
  `tests/test_app.py`. The form does not carry a fill yet, so the app runs `next_quote`. Hard-coded app
  expectations move to the next-quote results: 3 bets, WIN, NO_PRICE and LOSS, at 0.91, 0.51 and 0.91.

**Interfaces:**
- Consumes: Task 1's fills and Task 2's `load_trades` / `load_trade_slugs`.
- Produces:
  - **`BET_DTYPES`:**
    - `entry_age_s` is replaced by `entry_delay_s` (int64, `quote_ts − decision_ts`, signed);
    - then come `quote_ts` (int64), `fill` (object), `fee_ps`, `fee_rate` (float64, 0.0 when
      fees are off) and `fee_exponent` (float64, 1.0 when fees are off);
    - the other columns keep their order.
  - **`COUNT_KEYS`:** `no_fill` and `no_trades` are added after `no_price`.
    - The invariant becomes `signals == bets + filtered + no_price + no_fill + no_trades + above_cap`.
  - **Dispatch on `s.fill`:**
    - `next_quote` → `next_quote_fill(points, decision_ts, dir, s.premium, 0.99, s.latency_s, s.max_wait_s)`;
    - `last_quote` → `last_quote_fill(..., max_age=120)`;
    - `trades` → a window whose slug is not in `load_trade_slugs` is `no_trades`, and
      `trades_fill(..., s.stake, s.latency_s, s.fill_window_s)` returning None is `no_fill`;
    - a quote fill returning None is `no_price` (as now).
  - The same path serves both modes, with `decision_ts = t0 + 60·minute`.
  - **`build_synthetic_cache(..., trades: bool = False)`:**
    - It returns settings with `fill="last_quote"`.
    - With `trades=True` it writes these trades (offsets from each window's open; intrabar
      layout: from its decision at +120 s):
      - **WIN:**
        - `(+1, Up, BUY, 0.40, 100)`;
        - `(+3, Up, BUY, 0.60, 10)`;
        - `(+4, Down, BUY, 0.45, 100)`;
        - `(+4, Up, SELL, 0.58, 100)`;
        - `(+5, Up, BUY, 0.62, 20)`;
        - `(−5, Up, BUY, 0.10, 1000)`.
      - **LOSS:** `(+4, Down, BUY, 0.30, 100)`.
      - **NO_PRICE:** `(+3, Up, BUY, 0.50, 4)` and `(+3, Down, BUY, 0.50, 4)`.

      The synced slugs are WIN, LOSS and NO_PRICE.

- [ ] **Step 1: Write the failing tests** in `tests/sim/test_backtest.py`, on the default
  synthetic cache, after close:
  - `test_next_quote_prices_from_the_first_point_after_decision_plus_latency`:
    - with `fill="next_quote"`, the bets in start order are WIN, NO_PRICE and LOSS;
    - `dir == [1, 1, -1]`;
    - `entry == approx([0.91, 0.51, 0.91])`;
    - `entry_delay_s == [30, 10, 20]`;
    - `fill` is all `"next_quote"`;
    - `counts["no_price"] == 0`.
  - `test_last_quote_keeps_the_old_entries_with_negative_delays`: entries `[0.505, 0.505]`,
    delays `[-30, -20]`.
  - `test_trades_fill_prices_the_synced_windows`:
    - with `trades=True` and `fill="trades"`, WIN's entry is `approx(10/(10+4/0.62))` with
      `quote_ts = t0+5`;
    - LOSS's entry is `0.30`;
    - `counts["no_fill"] == 1` (NO_PRICE);
    - `counts["no_trades"] == 0`.
  - `test_window_without_synced_trades_counts_no_trades`: LOSS is dropped from the synced set →
    `no_trades == 1`.
  - `test_signal_outcomes_sum_to_the_signals` for each fill.
  - `test_fee_rate_and_exponent_columns`.
  - In `tests/sim/test_intrabar_mode.py`: `test_intrabar_next_quote_waits_for_the_point_after_the_minute`:
    - WIN fills at the +150 s point (delay 30) for `0.91`;
    - LOSS fills at the +130 s point (delay 10) for `0.91`.

  Update every existing `entry_age_s` assertion to `entry_delay_s`, with the sign flipped
  (old 30 → −30). Update the column-order lists.
- [ ] **Step 2: Run them** and expect FAIL.
  - Run: `uv run pytest tests/sim -q`
- [ ] **Step 3: Implement.** Store the trades as a dict from slug to a list of tuples.
  `ui_model` reads `entry_delay_s` where it read `entry_age_s`:
  - The stale share becomes the share with `entry_delay_s < −60`.
  - The trades column is relabelled "Fill delay (s)".
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

