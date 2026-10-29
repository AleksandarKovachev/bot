# PO3 Polymarket Backtester — Plan 4 (honest simulation)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the backtester never prices a bet from data older than its decision, refuses to run
silently on partial data, and gains the building blocks the strategy finder (Plan 5) needs:

- baselines;
- day-block bootstrap statistics;
- background jobs;
- presets;
- two more assets.

**Architecture:**

- **Pricing.** Three fill models are pure functions in `sim/fees.py`, and `run_backtest`
  dispatches on `settings.fill`.
- **Trades.** Trades come from the Polymarket Data API. They are synced on demand per slug and
  stored next to markets and prices.
- **Background work.** Long work (sync, trades sync) runs as detached subprocesses through
  `po3bt/jobs.py`. They report to a JSON job file that the app polls.
- **Presets** are JSON files in `strategies/`.

**Tech Stack:** as Plans 1-3. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-28-honest-sim-and-strategy-finder-design.md` §1-§6 and
§8. Background: `docs/superpowers/specs/2026-10-21-polymarket-candle-backtest-design.md`.

## Global Constraints

- **Python and commands:** Python **3.12**, managed by `uv`.
  - Before `uv`: `export PATH="/c/Users/aleksandarnikolaev/AppData/Roaming/Python/Python39/Scripts:$PATH"`.
  - Tests: `uv run pytest`.
- **Git:** no git commits, branches, worktrees, stashes or pushes by tooling. The owner commits
  manually. Every "Checkpoint" step only lists the changed files.
- **Dependencies:** no new dependencies. Only public, unauthenticated APIs.
- **Tests:** they always run in the **foreground**. Leave no processes running.
  - A test that spawns a job kills it in a `finally`.
- **Timezones:** session, hour and weekday logic stays in `America/New_York`.
- **Fill rule (spec §1).** Except under `fill = "last_quote"`, a bet's price uses only data with
  timestamp **≥ decision_ts + latency_s**.
  - `next_quote` waits at most `max_wait_s`.
  - `trades` reads [decision_ts + latency_s, decision_ts + latency_s + fill_window_s].
  - Both bounds are inclusive.
- **No lookahead:** a decision at `decision_ts` uses only 1m candles with `ts < decision_ts`
  (unchanged).
- **Changed defaults:** `BacktestSettings` defaults become `fill = "next_quote"`,
  `latency_s = 2`, `max_wait_s = 90` and `fill_window_s = 10`.
  - The synthetic test cache returns settings with `fill = "last_quote"`, so the existing
    expected numbers keep their meaning.
- **Coverage:** `COVERAGE_MIN = 0.95`.
- **Windows host:**
  - Never call `os.kill(pid, 0)` on Windows. Signal 0 there is `CTRL_C_EVENT`.
  - Spawn jobs with `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`.
- **Changing behaviour on purpose:** a task that does so updates the existing tests that pin the
  old behaviour, and lists them in its Files block.

## Review Focus

1. **A range ending today or in the future.**
   - Windows that have not closed yet are not expected, so a future end date never blocks a run
     forever.
   - → Task 5.
2. **A market with more trades than the Data API pages back to t0** (a deep offset is refused).
   - The slug is counted `failed` and is not marked synced.
   - The backtest then counts that window `no_trades`.
   - → Tasks 2, 3.
3. **Unsorted or duplicated price points and trades.**
   - Quotes: the earliest qualifying time wins. A same-second tie goes to the later point in
     input order.
   - Trades are walked by time, then input order.
   - → Task 1.
4. **A hand-edited or corrupt file in `strategies/`.** It is skipped and reported as a warning,
   and the sidebar still loads. → Task 10.
5. **A job process killed from outside** (sleep, Task Manager) that leaves state `running`.
   - It reads as `stopped`, and its lock is released so Sync can start again.
   - → Task 6.

---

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

### Task 2: Data API trades: client, store and sync

**Files:**
- Modify: `src/po3bt/data/polymarket.py`, `src/po3bt/data/store.py`, `src/po3bt/data/sync.py`
- Create: `src/po3bt/data/sync_trades.py` (CLI)
- Test: `tests/data/test_polymarket.py`, `tests/data/test_trades.py` (create), `tests/data/test_sync.py`

**Interfaces:**
- Produces:
  - `polymarket.DATA_API_URL = "https://data-api.polymarket.com/trades"`, `TRADES_PAGE = 500`.
  - `PolymarketClient(..., max_rps_data: float = 10)` with a third token bucket.
  - `PolymarketClient.fetch_trades(condition_id: str, since_ts: int, page_size: int = TRADES_PAGE) -> list[tuple[int, int, str, float, float]]`.
    - It GETs with params `{"market": condition_id, "takerOnly": "true", "limit": page_size, "offset": k * page_size}`.
    - It pages until a page is empty, shorter than `page_size`, or its oldest `timestamp` is
      `< since_ts`.
    - It returns the trades with `t >= since_ts`, sorted by `t` (stable).
    - `outcome` is 1 for `"Up"` and 0 for `"Down"`. Anything else, or an unreadable field,
      raises `PermanentFetchError`. A 4xx at any offset is a `PermanentFetchError` (existing
      `_get_json`).
  - `store.TRADE_COLUMNS = ["slug", "t", "outcome", "side", "price", "size"]`.
  - `store.trades_frame(rows)`.
  - `store.load_trades(cache_dir, asset, duration) -> pd.DataFrame` and
    `store.save_trades(cache_dir, asset, duration, frame)`, at `polymarket/<asset>_<duration>/trades.parquet`.
  - `store.load_trade_slugs(cache_dir, asset, duration) -> set[str]` and
    `store.save_trade_slugs(cache_dir, asset, duration, slugs: set[str])`, at `trades_synced.parquet`
    (one `slug` column).
  - `sync.TradesReport`: frozen dataclass with `fetched`, `skipped_existing`, `missing`, `failed`.
  - `sync.sync_trades(asset: str, duration: str, slugs: Sequence[str], cache_dir: Path, client: PolymarketClient, workers: int = 4, progress: Callable[[int, int], None] | None = None) -> TradesReport`.
    - A slug that is already synced counts `skipped_existing`.
    - A slug not in the stored markets counts `missing`.
    - Otherwise it calls `fetch_trades(market.condition_id, market.start_ts - 120)`, keeps
      `t <= market.end_ts`, and replaces that slug's stored trades.
    - It flushes every `BATCH_SIZE` slugs: trades first, then the synced-slug set.
    - `PermanentFetchError` counts `failed`, and the slug is not marked synced. Any other
      `FetchError` aborts after a flush.
  - The CLI `python -m po3bt.data.sync_trades --asset A --duration D --slugs-file PATH [--cache-dir DIR]`
    reads one slug per line and prints the report. Exit codes are as in `po3bt.data.sync`.

- [ ] **Step 1: Write the failing tests** with the existing `FakeSession` and `FakeResponse`:
  - `test_fetch_trades_pages_until_older_than_since`:
    - `page_size=2`;
    - pages `[t=110 Up BUY, t=105 Down BUY]`, then `[t=101 Up BUY, t=95 Up BUY]`;
    - with `since_ts=100` it returns `[(101,1,…),(105,0,…),(110,1,…)]`;
    - there are exactly 2 calls, with offsets 0 and 2 and `takerOnly="true"`.
  - `test_fetch_trades_stops_on_a_short_or_empty_page`.
  - `test_fetch_trades_rejects_an_unknown_outcome`.
  - `test_fetch_trades_deep_offset_refusal_is_permanent`: page 1 is full, then HTTP 400 →
    `PermanentFetchError`.
  - `test_trades_store_round_trip_and_synced_slugs`.
  - `test_sync_trades_counts_and_stores`, with a fake client:
    - one synced slug → `skipped_existing`;
    - one unknown slug → `missing`;
    - one fetched slug, whose trades after `end_ts` are dropped;
    - one `PermanentFetchError` → `failed` and not in `load_trade_slugs`.
- [ ] **Step 2: Run them** and expect FAIL.
  - Run: `uv run pytest tests/data -q`
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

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

### Task 5: The coverage gate

**Files:**
- Create: `src/po3bt/data/coverage.py`
- Modify: `src/po3bt/ui_model.py`, `app/streamlit_app.py`
- Test: `tests/data/test_coverage.py`, `tests/test_ui_model.py`, `tests/test_app.py` (update its
  Run helper)

**Interfaces:**
- Produces:
  - `coverage.COVERAGE_MIN = 0.95`.
  - `coverage.coverage_by_month(cache_dir: Path, asset: str, duration: str, start_ts: int, end_ts: int, now_ts: int | None = None) -> pd.DataFrame`.
    - Columns: `month` ("YYYY-MM", UTC of the window open), `expected`, `stored` and `share`.
    - Expected are the distinct slugs of the windows that open in [start_ts, end_ts) and close
      by `now_ts` (default `int(time.time())`).
    - Stored are those slugs present in the stored markets.
  - `coverage.range_share(frame: pd.DataFrame) -> float`: Σ stored ÷ Σ expected, and 0.0 when
    nothing is expected.
  - `ui_model.coverage_block_message(share: float) -> str | None`. Below `COVERAGE_MIN` it
    returns `f"Only {fmt_pct(share)} of the range's windows are synced (minimum 95%). Press Sync data, or tick 'Run anyway on partial data'."`.
    `COVERAGE_WARN_BELOW` is removed and its uses move to `COVERAGE_MIN`.
  - **The app.**
    - Before running, it computes the coverage. Below the minimum, with the
      sidebar checkbox `"Run anyway on partial data"` (key `allow_partial`) unticked, it shows
      the message with `st.error` at the top of the main area and does not run.
    - With the box ticked, it runs, and the results open with
      `st.error(f"Partial data: {pct} coverage — these results do not represent the range.")`.
    - The results gain an expander "Data coverage" with the per-month table.

- [ ] **Step 1: Write the failing tests:**
  - per-month rows for a range spanning two months;
  - `now_ts` excludes the windows that have not closed (`test_future_windows_are_not_expected`);
  - the DST-repeated hourly slug is counted once;
  - an empty store gives share 0.0;
  - the app shows the error and no results when the synthetic cache (4 of 12 windows) is run
    without the box;
  - with the box, results plus the banner.

  The existing app tests tick `allow_partial` in their Run helper.
- [ ] **Step 2: Run them** and expect FAIL.
  - Run: `uv run pytest tests/data/test_coverage.py tests/test_ui_model.py tests/test_app.py -q`
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

### Task 6: Background jobs

**Files:**
- Create: `src/po3bt/jobs.py`
- Modify: `src/po3bt/data/sync.py` and `src/po3bt/data/sync_trades.py` (add `--job-file`; the sync
  CLI's `--asset`/`--duration` take several values), `app/streamlit_app.py`
- Test: `tests/test_jobs.py` (create), `tests/data/test_sync.py`, `tests/test_app.py` (the
  in-process sync tests become job tests)

**Interfaces:**
- Produces:
  - `jobs.JOBS_ENV = "PO3BT_JOBS"` and `jobs.default_jobs_dir() -> Path` (env, else
    `<repo>/runs/jobs`).
  - `jobs.JobState`: dataclass with `id: str`, `kind: str`, `argv: list[str]`, `state: str`
    (`running`, `done`, `failed`, `stopped`), `done: int`, `total: int`, `message: str`,
    `pid: int`, `started: str`, `finished: str | None`, `error: str | None`, `lock: str | None`.
  - `jobs.JobBusy(Exception)`.
  - `jobs.start_job(kind: str, argv: Sequence[str], jobs_dir: Path, lock: str | None = None) -> JobState`.
    - It raises `JobBusy` when a live job holds `lock`.
    - It writes `<id>.json`, then spawns `[sys.executable, *argv, "--job-file", <path>]`
      detached, with stdout and stderr to `<id>.log`.
    - `id` = UTC `YYYYmmdd-HHMMSS-` + 6 hex.
  - `jobs.JobReporter(path: Path)` with `.progress(done: int, total: int, message: str = "")`,
    `.finish(message: str = "")` and `.fail(error: str)`. Writes are atomic (temp file +
    `os.replace`).
  - `jobs.read_job(path: Path) -> JobState`.
    - `running` with a dead pid reads as `stopped`.
    - An unreadable file reads as `failed` with error `"unreadable job file"`.
  - `jobs.list_jobs(jobs_dir: Path) -> list[JobState]`, newest first.
  - `jobs.pid_alive(pid: int) -> bool`.
    - On Windows: `ctypes` `OpenProcess(0x1000, False, pid)`, then
      `GetExitCodeProcess == 259`, then `CloseHandle`.
    - On POSIX: `os.kill(pid, 0)`.
  - `jobs.stop_job(state: JobState, jobs_dir: Path) -> None`.
    - On Windows: `taskkill /PID <pid> /T /F`. On POSIX: `os.killpg(SIGTERM)`.
    - Then it writes state `stopped`.
  - **CLIs.**
    - `--job-file PATH` makes `po3bt.data.sync` and `po3bt.data.sync_trades` report through
      `JobReporter`: progress per batch, with message `"<asset> <duration>: <done>/<total> slugs"`,
      then `finish` on success and `fail(str(error))` on a stop.
    - `po3bt.data.sync --asset btc eth --duration 5m 15m` syncs every pair in order.
  - **The app.**
    - "Sync data" starts job kind `"sync"` with lock `f"sync-{asset}-{duration}"`.
    - A sidebar expander "Jobs" shows the jobs (running first): progress, message and a Stop
      button. It is refreshed by `st.fragment(run_every=2)`.
    - A sync job that finishes clears `last_run`.
    - `JobBusy` shows `st.warning("A sync of this market is already running.")`.

- [ ] **Step 1: Write the failing tests.** Spawned processes are killed in `finally`.
  - `test_job_reports_progress_and_finishes`: `start_job("t", ["-c", <script that uses JobReporter on sys.argv[-1]: progress(1,2,"half"); finish()>], tmp)`,
    then poll `read_job` (≤ 30 s) until `done`, with `done == 1` and `total == 2`.
  - `test_dead_running_job_reads_stopped_and_frees_its_lock`: write a job file with state
    `running` and pid of an exited process → `stopped`, and `start_job(..., lock=same)` works.
  - `test_live_lock_raises_job_busy`, with a `time.sleep(60)` job that `stop_job` then ends;
    `pid_alive` is False afterwards.
  - `test_unreadable_job_file_reads_failed`.
  - `test_sync_cli_reports_to_the_job_file` (fake client, monkeypatched).
  - **App tests** (`start_job` monkeypatched in the app module): Sync starts
    `["-m","po3bt.data.sync","--asset","btc","--duration","5m","--start","<YYYY-MM-DD>","--end","<YYYY-MM-DD>","--cache-dir","<dir>"]`
    with lock `"sync-btc-5m"`, and `JobBusy` shows the warning.
- [ ] **Step 2: Run them** and expect FAIL.
  - Run: `uv run pytest tests/test_jobs.py tests/data/test_sync.py tests/test_app.py -q`
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS, with no stray `python` processes left.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

### Task 7: XRP and DOGE

**Files:**
- Modify: `src/po3bt/sim/backtest.py` (`SYMBOLS`), `src/po3bt/data/polymarket.py` (`LONG_NAMES`),
  `src/po3bt/data/sync.py` (`BINANCE_SYMBOLS`), `src/po3bt/indicator/smt.py` (`CORRELATES`)
- Test: `tests/data/test_polymarket.py`, `tests/sim/test_backtest.py` (`test_the_symbol_tables_agree`)

**Interfaces — the values:**
- `SYMBOLS`: `xrp → "XRPUSDT"`, `doge → "DOGEUSDT"`.
- `LONG_NAMES`: `xrp → "xrp"`, `doge → "dogecoin"`. Verified on Gamma:
  `xrp-up-or-down-october-27-2026-7pm-et` and `dogecoin-up-or-down-october-27-2026-7pm-et`.
- `CORRELATES`: `xrp` and `doge → ("BTCUSDT", "ETHUSDT", "SOLUSDT")`.
- `BINANCE_SYMBOLS`: `xrp → ["XRPUSDT", "BTCUSDT", "ETHUSDT", "SOLUSDT"]` and
  `doge → ["DOGEUSDT", "BTCUSDT", "ETHUSDT", "SOLUSDT"]`.

- [ ] **Step 1: Write the failing tests:**
  - `slug_for("xrp","5m",1793145300) == "xrp-updown-5m-1793145300"`;
  - `slug_for("doge","1h",1793142000) == "dogecoin-up-or-down-october-27-2026-7pm-et"`;
  - `slug_for("xrp","1h",1793142000) == "xrp-up-or-down-october-27-2026-7pm-et"`;
  - the symbol tables cover the same assets.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Add the entries.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

### Task 8: Baseline signals

**Files:**
- Create: `src/po3bt/signals/baseline.py`
- Modify: `src/po3bt/settings.py`, `src/po3bt/sim/backtest.py`, `src/po3bt/ui_model.py`,
  `app/streamlit_app.py`
- Test: `tests/signals/test_baseline.py`, `tests/sim/test_backtest.py`, `tests/test_ui_model.py`,
  `tests/test_app.py`, `tests/sim/test_lookahead.py` (add `baseline` to the signal parameter,
  after close only)

**Interfaces:**
- Produces:
  - **Settings:** `SIGNALS` gains `"baseline"`, and
    `settings.BASELINES = ("up", "down", "momentum", "mean_reversion", "drift")`.
    - Fields `baseline: str = "momentum"` and `baseline_n: int = 1` come after the Task 1 fields.
    - `ValueError` for an unknown baseline, for `baseline_n < 1`, and for
      `signal == "baseline"` with `mode == "intrabar"`.
  - **`baseline.baseline_dir(ts: np.ndarray, open_: np.ndarray, high: np.ndarray, low: np.ndarray, close: np.ndarray, t0: int, window_s: int, kind: str, n: int) -> tuple[int, str]`.**
    The arrays are 1m candles sorted by `ts`, and only rows with `ts < t0` are read.
    - It returns `(dir, reason)`, with reason `"signal"`, `"none"` or `"no_data"`.
    - **`up` / `down`:** `(1, "signal")` / `(-1, "signal")`.
    - **`momentum`:** sign(close of the last candle before t0 − open of the first candle with
      `ts >= t0 − n·window_s`).
      - No candle in [t0 − n·window_s, t0) → `no_data`.
      - Zero → `none`.
    - **`mean_reversion`:** the negated momentum.
    - **`drift`:** the candle with `ts == t0 − 60` must exist, else `no_data`. Then
      sign(c − (o + h + l + c) / 4). Zero → `none`.
  - **The backtest bet of a baseline:** `tfs = f"baseline:{kind}"`, `kind = None`, `mid = NaN`,
    no SMT.
  - **`ui_model`:**
    - `SIGNAL_LABELS["baseline"] = "Baseline"`;
    - `BASELINE_LABELS = {"up": "Always Up", "down": "Always Down", "momentum": "Momentum", "mean_reversion": "Mean reversion", "drift": "Pre-start drift"}`;
    - form keys `baseline` and `baseline_n`;
    - `describe_settings` reads e.g. `"Baseline: Momentum (n=2)"`.
  - **The app:** with signal Baseline, the Signal section shows the kind and `n`
    (`n` for momentum and mean reversion only) and hides the A/B controls.

- [ ] **Step 1: Write the failing tests** with crafted arrays:
  - each kind's direction;
  - `no_data` at the edges;
  - zero → `none`;
  - only `ts < t0` is read: a candle at `t0` with an extreme close changes nothing;
  - the backtest on the synthetic cache with `baseline="up"` bets Up on every resolved window
    with a price;
  - settings validation;
  - the form round-trip.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

### Task 9: Day-block bootstrap and breakdowns

**Files:**
- Modify: `src/po3bt/stats/metrics.py`, `src/po3bt/ui_model.py` (tiles), `app/streamlit_app.py` (if
  a tile row needs it)
- Test: `tests/stats/test_metrics.py`, `tests/test_ui_model.py`

**Interfaces:**
- Produces:
  - **`SUMMARY_KEYS`** gains `p_boot`, `edge_ci_low` and `edge_ci_high`.
    `BOOT_REPS = 2000` and `BOOT_SEED = 0`.
  - **`metrics.day_block_bootstrap(bets: pd.DataFrame, reps: int = BOOT_REPS, seed: int = BOOT_SEED) -> tuple[float, float, float]`:**
    - A day is the UTC date of `start_ts`.
    - Aggregate per day first: n, wins, Σ break-even, Σ pnl.
    - Each rep sums D days drawn with replacement by `np.random.default_rng(seed)`.
    - `p_boot` = the share of reps with Σ pnl ≤ 0.
    - The CI holds the 2.5 / 97.5 percentiles of the rep's wins/n − Σ break-even/n.
    - Empty input gives NaN ×3.
  - **`summary`** fills the three keys.
  - **`BREAKDOWN_BY`** gains `month` (UTC "YYYY-MM" of `start_ts`, computed inside `breakdown`).
  - **`metrics.edge_at(bets: pd.DataFrame, extra: float) -> dict`** with keys `n`, `win_rate`,
    `break_even`, `edge`, `pnl`, `roi`.
    - Each entry becomes `min(entry + extra, 0.99)`.
    - The fee is `fee_rate·(p(1−p))^fee_exponent` (Task 3 columns), and the PnL is recomputed
      with `bet_result`.
  - **`ui_model.summary_tiles`** adds `("p (day bootstrap)", fmt_p(p_boot))`, and
    `BREAKDOWN_TABS` gains `("month", "Month")`.

- [ ] **Step 1: Write the failing tests:**
  - **all-winning days:** `p_boot == 0.0`;
  - **all-losing days:** `p_boot == 1.0`;
  - **seed determinism;**
  - **one day:** every rep equals the sample, so the CI is degenerate at the sample edge;
  - **known numbers:** `edge_at` on two bets
    (entry 0.50, fee_rate 0.07, exp 1, one win and one loss, stake 10, extra 0.01) equals the
    value computed by hand in the test with `bet_result` and `fee_per_share`;
  - **month breakdown** order;
  - **speed:** 2,000 reps over 250 days × 20 bets finish in < 1 s.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

### Task 10: Strategy presets

**Files:**
- Create: `src/po3bt/presets.py` and `strategies/` with 8 built-in files: `baseline-up.json`,
  `baseline-down.json`, `baseline-momentum.json`, `baseline-mean-reversion.json`,
  `baseline-drift.json`, `mid-reaction-default.json`, `smt-default.json` and
  `confluence-default.json`
- Modify: `src/po3bt/settings.py` (`settings_from_dict`), `src/po3bt/ui_model.py`
  (`form_from_settings`), `app/streamlit_app.py`
- Test: `tests/test_presets.py` (create), `tests/test_settings.py`, `tests/test_ui_model.py`,
  `tests/test_app.py`

**Interfaces:**
- Produces:
  - **`settings.settings_from_dict(d: dict) -> BacktestSettings`:** the inverse of
    `json.loads(canonical_json())`.
    - It rebuilds `MidReactionCfg` and `SmtCfg`, and turns frozensets and tuples back from lists.
    - Unknown keys raise `ValueError`. Missing keys take the defaults.
  - **`presets.STRATEGIES_ENV = "PO3BT_STRATEGIES"`;** `presets.default_dir() -> Path` (env, else
    `<repo>/strategies`).
  - **`presets.PRESET_EXCLUDED = ("asset", "duration", "start_ts", "end_ts", "holdout_frac")`.**
  - **`presets.Preset`:** frozen, with `name: str`, `description: str`, `source: str`
    (`builtin`, `user`, `finder`), `created: str` and `settings: dict` (canonical settings
    JSON without `PRESET_EXCLUDED`).
  - **`presets.preset_from_settings(name: str, description: str, source: str, s: BacktestSettings) -> Preset`.**
  - **`presets.apply_preset(p: Preset, base: BacktestSettings) -> BacktestSettings`:**
    `base` supplies the excluded fields.
  - **`presets.list_presets(directory: Path) -> tuple[list[Preset], list[str]]`:**
    - It returns the presets (built-in first, then by name) and a warning per unreadable or
      invalid file.
    - A file is invalid when `apply_preset` on a default base raises.
  - **`presets.save_preset(directory: Path, p: Preset) -> Path`:**
    - The file name is the name lowercased, with every non-alphanumeric run replaced by `-`,
      plus `.json`.
    - Overwriting a built-in raises `ValueError`.
  - **`presets.delete_preset(directory: Path, name: str) -> None`:** a built-in raises
    `ValueError`.
  - **`ui_model.form_from_settings(s: BacktestSettings, base_form: dict) -> dict`:**
    - Every form key comes from `s`, except `asset`, `duration`, `start_date`, `end_date` and
      `holdout_pct`, which come from `base_form`.
    - Settings the form cannot hold raise `ValueError`.
  - **The app sidebar**, at the top:
    - `st.selectbox("Strategy", ["Custom", *names], key="preset")`. Choosing a preset writes the
      sidebar's widget keys from `form_from_settings`, then reruns.
    - An expander "Save as preset…" with a name, a description and Save (source `user`).
    - "Delete preset" for the selected non-built-in.
    - `list_presets` warnings shown as `st.warning`.

- [ ] **Step 1: Write the failing tests:**
  - `settings_from_dict(json.loads(s.canonical_json())) == s` for the fixture settings, a
    baseline, an SMT and an intrabar settings;
  - for every built-in file,
    `settings_from_form(form_from_settings(apply_preset(p, base), form)) == apply_preset(p, base)`;
  - save, list, delete;
  - a built-in refuses overwrite and delete;
  - a corrupt JSON and a file with an unknown settings key are skipped with warnings;
  - in the app, picking "Baseline: Always Up" sets the signal widget to Baseline, Run bets Up,
    and Save creates the file in `PO3BT_STRATEGIES` (a tmp dir).
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement** and write the 8 built-in files. Their settings come from
  `preset_from_settings` on the defaults with the signal (and baseline kind) set.
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

### Task 11: Fill controls, real-trade verification, README

**Files:**
- Modify: `src/po3bt/ui_model.py`, `app/streamlit_app.py`, `README.md`
- Test: `tests/test_ui_model.py`, `tests/test_app.py`

**Interfaces:**
- Produces:
  - **`ui_model.FILL_LABELS`:**

    ```python
    FILL_LABELS = {
        "next_quote": "Next quote after the decision",
        "trades": "Real trades (Data API)",
        "last_quote": "Last quote before the decision (optimistic, invalid for TWAP and intrabar)",
    }
    ```
  - **Form keys:** `fill`, `latency_s`, `max_wait_s` and `fill_window_s`, in
    `default_form` / `settings_from_form` / `form_from_settings`. `describe_settings` appends
    e.g. `"fill: next quote, latency 2 s"`.
  - **`ui_model.fill_note(bets: pd.DataFrame, fill: str) -> str | None`:**
    - For `last_quote` it returns
      `"These prices predate the decision. Since the TWAP rule (5m from 2026-08-14, 15m from 2026-08-07) and in intrabar mode they are not tradable."`.
    - Otherwise, when > 20% of the bets have `entry_delay_s > 60`, it returns
      `f"{pct} of bets were filled more than 60 s after the decision; their prices include later moves (conservative)."`.
    - Else it returns None.
    - It replaces `approximation_note`, `stale_quote_share` and `STALE_QUOTE_S`.
  - **App, Bet section:** the Fill model select, latency, max wait, and the fill window
    (trades only).
    - `last_quote` results show `fill_note` as `st.error`. Other notes use `st.info`.
    - When a run has bets and its fill is not `trades`, the results offer
      "Sync real trades for these bets". It starts job kind `"trades"` with
      `["-m","po3bt.data.sync_trades","--asset",…,"--duration",…,"--slugs-file",<runs/jobs/<id>-slugs.txt>,"--cache-dir",…]`
      and lock `f"trades-{asset}-{duration}"`.
  - **README:**
    - the fill models and why `last_quote` is invalid;
    - the coverage gate;
    - jobs (sync, trades);
    - presets;
    - the XRP and DOGE assets.

- [ ] **Step 1: Write the failing tests:**
  - the form round-trip with every fill;
  - each `fill_note` branch at the 20% threshold;
  - in the app, picking Real trades shows the fill window;
  - a `last_quote` run shows the error note;
  - the Sync-real-trades button starts the job with the run's bet slugs written to the slugs file.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement**, and update the README.
- [ ] **Step 4: Run the full suite** and expect PASS. Then start the app headless and confirm it
  serves.
  - Suite: `uv run pytest -q`
  - App: `uv run streamlit run app/streamlit_app.py --server.headless true` (stop it afterwards).
  - Expected: no errors.
- [ ] **Step 5: Checkpoint.**
