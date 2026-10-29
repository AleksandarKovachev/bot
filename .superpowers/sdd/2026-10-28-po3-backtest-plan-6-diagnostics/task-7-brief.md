### Task 7: UI and README

**Files:**
- Modify: `src/po3bt/ui_model.py`, `app/backtest_page.py`, `app/finder_page.py`, `README.md`
- Test: `tests/test_ui_model.py`, `tests/test_app.py`, `tests/search/test_finder_page.py`

**Interfaces:**
- Produces:
  - **Backtest results:**
    - a **Health** panel first, with each `Check` as `st.error`, `st.warning` or `st.info`;
    - a **Diagnostics** tab with the accuracy tiles, the conditions table (flagged rows first,
      with a "Stands out" column) and the horizon table;
    - a caption with the report path, and `st.download_button("Download report", …)`.
  - **Every Run** calls `add_features`, then the diagnostics, `health_checks` and
    `write_run_report`, and then `runlog.append(..., report_path=…)`.
  - **The sidebar** gets a "Gates" subheader: trend, volatility, min strength (A signals only)
    and first touch only (A signals only). The gates join `default_form`, `settings_from_form`
    and `form_from_settings`.
  - **The finder page** gets a Profile select (default Balanced), and a link and download for
    `report.md`.
  - **README:** diagnostics and how to read them, the health checks, reports, profiles and
    gates.

- [ ] **Step 1: Write the failing tests:**
  - the form round-trip with gates;
  - a run on the synthetic cache (partial data allowed) shows the Health panel with the
    `coverage` error first, plus the Diagnostics tab, and writes a report into a tmp
    `PO3BT_REPORTS`;
  - the finder Start passes the profile in the spec file.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement**, and update the README.
- [ ] **Step 4: Run the full suite** and expect PASS. Then start the app headless and confirm
  both pages serve.
  - Suite: `uv run pytest -q`
  - App: `uv run streamlit run app/streamlit_app.py --server.headless true` (stop it afterwards).
  - Expected: no errors.
- [ ] **Step 5: Checkpoint.**
