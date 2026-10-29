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

