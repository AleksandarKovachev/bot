### Task 5: Run reports (backtest and finder)

**Files:**
- Create: `src/po3bt/stats/run_report.py`
- Modify: `src/po3bt/stats/runlog.py` (an optional `report_path` in `append`),
  `src/po3bt/search/job.py` and `src/po3bt/search/report.py` (write `report.md`)
- Test: `tests/stats/test_run_report.py`, `tests/stats/test_runlog.py`,
  `tests/search/test_finder_report.py`

**Interfaces:**
- Produces:
  - **`run_report.REPORTS_ENV = "PO3BT_REPORTS"`;** `run_report.default_reports_dir() -> Path`
    (env, else `<repo>/runs/reports`).
  - **`run_report.write_run_report(reports_dir: Path, s: BacktestSettings, result: BacktestResult, split: dict, checks: list[Check], accuracy: dict | None, conditions: pd.DataFrame | None, horizon: pd.DataFrame | None, coverage: pd.DataFrame) -> Path`.**
    - File: `f"{UTC %Y%m%d-%H%M%S}-{asset}-{duration}-{settings_hash[:8]}.md"`, created with its
      directory and written atomically.
    - Sections, in order, with `##` headings: `Settings` (`describe_settings` and the UTC
      range), `Summary` (all, in-sample, holdout table), `Health`, `Accuracy`,
      `Conditions that stand out` (flagged rows; "none" if empty), `Horizon`, `Breakdowns`
      (session, kind, month), `Coverage`.
  - **`runlog.append(path, settings, split, report_path: str | None = None)`** stores
    `"report"` when given.
  - **`report.write_finder_markdown(run_dir: Path, report: dict) -> Path`:** `run_dir/report.md`
    with `Verdict`, `Profile`, `Walk-forward`, `Picks`, `Leaderboard` (top 25), `Baselines`
    and `Holdout`.
    - `run_finder` calls it after `report.json`, and `reveal_holdout` after rewriting it.

- [ ] **Step 1: Write the failing tests:**
  - the file name pattern and the section headings in order;
  - "none" when nothing is flagged;
  - a directory with spaces is created;
  - the runlog line holds `report`;
  - the finder markdown has the verdict text from `view.verdict_banner`, and is rewritten on
    reveal.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

