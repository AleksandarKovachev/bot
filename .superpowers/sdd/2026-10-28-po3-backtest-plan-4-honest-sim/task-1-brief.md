### Task 1: Fill models and their settings

**Files:**
- Modify: `src/po3bt/sim/fees.py`, `src/po3bt/settings.py`
- Test: `tests/sim/test_fees.py`, `tests/test_settings.py`

**Interfaces:**
- Consumes: the existing `entry_quote`.
- Produces:
  - `settings.FILLS = ("next_quote", "trades", "last_quote")`.
  - `BacktestSettings` fields, appended after `confluence_k`:
    - `fill: str = "next_quote"`;
    - `latency_s: int = 2`;
    - `max_wait_s: int = 90`;
    - `fill_window_s: int = 10`.

    `__post_init__` raises `ValueError` for:
    - an unknown fill;
    - `latency_s < 0`;
    - `max_wait_s < 1`;
    - `fill_window_s < 1`.
  - `fees.Fill`: `@dataclass(frozen=True)` with `price: float` and `quote_ts: int`.
  - `fees.next_quote_fill(points: list[tuple[int, float]], decision_ts: int, direction: int, premium: float, cap: float = 0.99, latency_s: int = 2, max_wait_s: int = 90) -> Fill | None`.
  - `fees.last_quote_fill(points, decision_ts, direction, premium, cap: float = 0.99, max_age: int = 120) -> Fill | None`. It is `entry_quote` with `quote_ts = t`.
  - `fees.trades_fill(trades: Sequence[tuple[int, int, str, float, float]], decision_ts: int, direction: int, stake: float, latency_s: int = 2, fill_window_s: int = 10) -> Fill | None`.
    - A trade is `(t, outcome, side, price, size)`: outcome 1 = Up, 0 = Down; side `"BUY"` or `"SELL"`.
- `entry_quote` and `entry_price` stay as they are (the drill-down uses them).

- [ ] **Step 1: Write the failing tests** in `tests/sim/test_fees.py`.

```python
def test_next_quote_uses_the_earliest_point_from_decision_plus_latency():
    points = [(100, 0.40), (130, 0.55), (125, 0.50), (121, 0.30)]  # unsorted; 121 < 120 + 2
    assert next_quote_fill(points, 120, 1, 0.01) == Fill(price=pytest.approx(0.51), quote_ts=125)
    assert next_quote_fill(points, 120, -1, 0.01) == Fill(price=pytest.approx(0.51), quote_ts=125)

def test_next_quote_bounds_are_inclusive():
    assert next_quote_fill([(122, 0.50)], 120, 1, 0.0).quote_ts == 122
    assert next_quote_fill([(212, 0.50)], 120, 1, 0.0).quote_ts == 212  # 120 + 2 + 90
    assert next_quote_fill([(213, 0.50)], 120, 1, 0.0) is None

def test_next_quote_same_second_tie_takes_the_later_point():
    assert next_quote_fill([(125, 0.50), (125, 0.60)], 120, 1, 0.01).price == pytest.approx(0.61)

def test_next_quote_caps_and_rejects_non_positive_prices():
    assert next_quote_fill([(125, 0.995)], 120, 1, 0.01).price == 0.99
    assert next_quote_fill([(125, 1.0)], 120, -1, 0.0) is None

def test_last_quote_is_entry_quote_with_its_time():
    assert last_quote_fill([(90, 0.495), (150, 0.9)], 120, 1, 0.01) == Fill(pytest.approx(0.505), 90)

TRADES = [
    (1001, 1, "BUY", 0.40, 100),   # before decision + latency
    (1003, 1, "BUY", 0.60, 10),    # $6.00
    (1004, 0, "BUY", 0.45, 100),   # the other outcome
    (1004, 1, "SELL", 0.58, 100),  # a sell
    (1005, 1, "BUY", 0.62, 20),    # the rest, $4.00 of $12.40
    (1013, 1, "BUY", 0.10, 1000),  # after the 10 s window
]

def test_trades_fill_walks_buys_of_the_bet_outcome_until_the_stake():
    fill = trades_fill(TRADES, 1000, 1, 10.0)
    assert fill.quote_ts == 1005
    assert fill.price == pytest.approx(10 / (10 + 4 / 0.62))  # 0.6078...

def test_trades_fill_down_reads_outcome_0_and_bounds_are_inclusive():
    trades = [(1002, 0, "BUY", 0.30, 100), (1012, 0, "BUY", 0.90, 100)]
    assert trades_fill(trades, 1000, -1, 10.0) == Fill(pytest.approx(0.30), 1002)
    assert trades_fill([(1012, 0, "BUY", 0.40, 100)], 1000, -1, 10.0).quote_ts == 1012

def test_trades_fill_without_enough_volume_is_none():
    assert trades_fill([(1003, 1, "BUY", 0.5, 2)], 1000, 1, 10.0) is None
```

In `tests/test_settings.py`:
- the defaults are `("next_quote", 2, 90, 10)`;
- each invalid value raises `ValueError`;
- `fill` is part of `settings_hash`.

- [ ] **Step 2: Run them.**
  - Run: `uv run pytest tests/sim/test_fees.py tests/test_settings.py -q`
  - Expected: FAIL on the missing names.
- [ ] **Step 3: Implement** the fields and the three functions.
  - The trades walk is stable by `t`, so input order breaks same-second ties.
  - The last trade it needs contributes only `remaining / price` shares.
- [ ] **Step 4: Run the full suite.**
  - Run: `uv run pytest -q`
  - Expected: PASS. The defaults are not wired into the backtest yet.
- [ ] **Step 5: Checkpoint.** List the changed files.

---

