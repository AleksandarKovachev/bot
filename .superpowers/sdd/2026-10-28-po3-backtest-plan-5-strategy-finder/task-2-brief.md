### Task 2: Memoised series and the parallel, resumable runner

**Files:**
- Create: `src/po3bt/sim/memo.py`, `src/po3bt/search/runner.py`
- Modify: `src/po3bt/sim/backtest.py` (an optional memo), `src/po3bt/data/store.py`
  (`data_stamp`, moved from the app), `app/streamlit_app.py` (import it)
- Test: `tests/sim/test_memo.py`, `tests/search/test_finder_runner.py`

**Interfaces:**
- Produces:
  - **`memo.SeriesMemo(max_entries: int = 64)`:**
    - `.get(key: tuple, compute: Callable[[], T]) -> T` is an LRU on `OrderedDict`.
    - Callers must not mutate what they get back.
  - **`run_backtest(s, cache_dir, memo: SeriesMemo | None = None)`.** With a memo it caches:
    - `("candles", symbol, start, end)` → `load_1m`;
    - `("bars", symbol, tf, start, end)` → `resample`;
    - `("mid", symbol, tf, start, end, s.mid, s.po3, s.dr_width)` → `mid_reaction_series`;
    - `("smt", tf, start, end, s.smt.cycles, s.smt.tol_pct)` → `smt_series`.

    Results are identical with and without a memo.
  - **`store.data_stamp(cache_dir, asset, duration) -> tuple[int, int, int, int]`:** the
    mtime_ns of markets, prices, trades and trades_synced, or 0 for a missing file.
  - **`runner.bets_cache_dir(runs_root: Path, asset: str, duration: str, stamp: tuple) -> Path`:**
    `runs_root / "search" / "cache" / f"{asset}_{duration}_{sha1(repr(stamp))[:12]}"`.
  - **`runner.group_key(s) -> tuple`:**
    `(s.signal, s.mode, s.tfs, s.smt_tfs, tuple(sorted(s.smt.cycles)), s.smt.tol_pct, s.dr_width)`.
  - **`runner.run_configs(configs: Sequence[BacktestSettings], cache_dir: Path, bets_dir: Path, workers: int = 1, progress: Callable[[int, int], None] | None = None) -> dict[str, Path]`:**
    - It maps each `settings_hash` to `bets_dir / f"{hash}.parquet"`, next to
      `f"{hash}.counts.json"`.
    - A configuration whose two files exist and read back is skipped.
    - The rest are sorted by `group_key` and split into chunks of
      `max(1, ceil(n / (workers·4)))` consecutive configurations.
    - With `workers == 1` the chunks run in-process. Otherwise a `ProcessPoolExecutor` runs the
      module-level `_run_chunk(settings_json: list[str], cache_dir: str, bets_dir: str) -> list[str]`,
      which holds one `SeriesMemo` per chunk.
    - `progress(done_configs, total)` follows each finished chunk.

- [ ] **Step 1: Write the failing tests:**
  - memo LRU eviction at `max_entries`;
  - on the Plan 4 synthetic cache, `run_backtest` with and without a memo gives equal bets and
    counts for mid, smt and confluence;
  - a spy shows `smt_series` computed once for two SMT configurations that share
    (tf, cycles, tol) but differ in state;
  - `run_configs` writes the files;
  - a second call computes nothing (spy);
  - a truncated parquet is recomputed;
  - `workers=2` gives the same files as `workers=1`;
  - `data_stamp` changes when a trades file is written.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

