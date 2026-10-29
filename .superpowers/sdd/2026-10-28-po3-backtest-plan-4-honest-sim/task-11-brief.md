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
