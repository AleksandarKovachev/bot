# Task 6b report
Status: DONE.
Files: app/streamlit_app.py, src/po3bt/ui_model.py (ordered_jobs, job_fraction, job_line), tests/test_app.py, tests/test_ui_model.py.
- Sync button now calls jobs.start_job("sync", argv, default_jobs_dir(), lock="sync-<asset>-<duration>"); JobBusy -> st.warning. The app uses `from po3bt import jobs`, so tests patch po3bt.jobs.start_job.
- Sidebar expander "Jobs" holds an st.fragment(run_every=2) panel: running first, caption line, progress bar and Stop button per running job.
- A finished sync job pops last_run once: ids are kept in session_state["handled_jobs"]. Jobs already finished at session start are pre-marked handled. On a clear it calls st.rerun() so the page results vanish.
- The 6 old in-process sync tests were replaced by 6 job tests. SyncReport/FetchError imports removed from tests.
Tests: ui_model+app 229 passed; full suite 1656 passed, 1 skipped.
Concerns: Stop does not st.rerun(scope="fragment") (AppTest raises); the next 2s poll shows "stopped". ruff is not installed, so lint/format was not run. No processes spawned.
