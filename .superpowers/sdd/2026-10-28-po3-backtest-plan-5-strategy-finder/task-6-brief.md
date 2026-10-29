### Task 6: Multipage app and the Strategy finder page

**Files:**
- Create: `app/backtest_page.py` (the current page body, moved), `app/finder_page.py`,
  `src/po3bt/search/view.py`
- Modify: `app/streamlit_app.py`, which becomes
  `st.navigation([st.Page("backtest_page.py", title="Backtest", default=True), st.Page("finder_page.py", title="Strategy finder")]).run()`
  after `set_page_config`.
- Test: `tests/test_app.py` (should still pass through the entry file), `tests/search/test_finder_view.py`,
  `tests/search/test_finder_page.py`

**Interfaces:**
- Produces:
  - **`view.leaderboard_frame(report: dict) -> pd.DataFrame`:** columns `Strategy`, `Bets`,
    `Win rate`, `Break-even`, `Edge (pp)`, `PnL`, `ROI`, `p (boot)`, `p (Holm)`, `Folds +`,
    `Edge +1¢ (pp)`, plus a hidden `key`.
  - **`view.baselines_frame(report) -> pd.DataFrame`**, with pre and OOS columns.
  - **`view.picks_frame(report) -> pd.DataFrame`.**
  - **`view.verdict_banner(verdict: dict) -> tuple[str, str]`:**
    - `("success", "Tradeable candidate: passed walk-forward, baselines, +1¢, fold and holdout checks.")`;
    - `("warning", "Passed pre-holdout checks — reveal the holdout to confirm.")`;
    - `("error", "No proven edge: " + "; ".join(failed))`.
  - **`view.walk_forward_figure(report) -> go.Figure`:** the OOS equity, in the app palette.
  - **`view.list_runs(runs_root: Path) -> list[Path]`:** the run directories under
    `runs_root/"search"` other than `cache`, newest first.
  - **The finder page:**
    - **Inputs:**
      - asset, duration, start and end dates, regime, holdout % (default 20);
      - families and modes (multiselects);
      - budget (default 300), fill (Next quote / Real trades), premium, latency, seed, min
        bets per fold.
    - **Start** writes `runs/search/<job id>/spec.json` and calls
      `start_job("finder", ["-m","po3bt.search","--spec",<spec>,"--run-dir",<dir>,"--cache-dir",<cache>], jobs_dir, lock=f"finder-{asset}-{duration}")`.
      `JobBusy` shows `st.warning`.
    - **A run picker** (`list_runs`). A run without `report.json` shows its job progress.
    - **Results:**
      - the verdict banner (`st.success`, `st.warning` or `st.error`);
      - the walk-forward tiles and figure;
      - the picks;
      - the leaderboard with single-row selection;
      - the baselines.
    - **Actions:**
      - **"Open in backtester":** `st.session_state["pending_settings"] = row settings`, then
        `st.switch_page("backtest_page.py")`. The backtest page applies it on load with
        `form_from_settings`. A `ValueError` there shows
        `st.error("This strategy cannot be shown in the sidebar: <error>")`.
      - **"Save as preset":** name and description, source `finder`.
      - **Holdout section:**
        - "Reveal holdout" is enabled only after the checkbox "I understand the holdout is
          used up after this".
        - It shows the reveal count, and from the second reveal on
          `"revealed N times — no longer clean"`.
      - **"Verify with real trades":**
        - It starts a Plan 4 trades job for the recommendation's bet slugs: pre-holdout, plus
          the holdout once revealed.
        - Then "Re-run with real trades" runs
          `run_backtest(replace(rec_settings, fill="trades"))` in-process and shows its tiles.

- [ ] **Step 1: Write the failing tests:**
  - the view functions on a report built by Task 5's fixture (copied into tmp);
  - the app entry still serves the Backtest page, and `tests/test_app.py` passes unchanged
    apart from the import paths;
  - `AppTest.from_file("app/finder_page.py")`:
    - Start calls the monkeypatched `start_job` with the documented argv and lock;
    - a fixture run renders the banner and the leaderboard;
    - Reveal is disabled until the checkbox is ticked;
    - Open-in-backtester sets `pending_settings`;
    - an unrepresentable settings value shows the error.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement**, moving the page body without changing behaviour.
- [ ] **Step 4: Run the full suite** and expect PASS. Then start the app headless and load both
  pages.
  - Suite: `uv run pytest -q`
  - App: `uv run streamlit run app/streamlit_app.py --server.headless true` (stop it afterwards).
  - Expected: no errors.
- [ ] **Step 5: Checkpoint.**

---

