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

