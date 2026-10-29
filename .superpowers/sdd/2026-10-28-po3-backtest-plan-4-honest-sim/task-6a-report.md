# Task 6a report: background jobs module and CLI hooks

## Implemented
- `src/po3bt/jobs.py`: JOBS_ENV, default_jobs_dir, JobState, JobBusy, start_job, JobReporter, read_job, list_jobs, pid_alive (ctypes OpenProcess on Windows, never os.kill there), stop_job (taskkill /T /F on Windows, killpg on POSIX). Atomic writes (temp + os.replace, retry on PermissionError). The reporter also writes its own pid so a parent/child write race cannot lose it.
- `po3bt.data.sync`: `--asset`/`--duration` nargs="+" (every pair in order, then Binance per asset), `--job-file`; shared `progress_printer(asset, duration, reporter)` (also used by sync_trades). Fail on FetchError, finish on success.
- `po3bt.data.sync_trades`: `--job-file`, same reporting.

## TDD
RED: tests/test_jobs.py failed at import (`cannot import name 'jobs'`); the new sync tests were written before the CLI change. GREEN: `tests/test_jobs.py tests/data/test_sync.py` 59 passed.
Tests: tests/test_jobs.py (progress/finish, dead pid -> stopped and lock freed, live lock -> JobBusy + stop_job, unreadable file, list order, reporter fail, pid_alive, dataclass fields), test_sync.py (multi-pair order, test_sync_cli_reports_to_the_job_file, sync_trades CLI job file).

## Full suite
1398 passed, 1 skipped, 1 failed: tests/test_ui_model.py::test_form_options_are_exactly_what_the_engine_accepts ('month' extra) - not my file, from the parallel ui_model work; not touched. No stray python processes left.

## Files
src/po3bt/jobs.py (new), src/po3bt/data/sync.py, src/po3bt/data/sync_trades.py (src/po3bt/data/ shows untracked in git), tests/test_jobs.py (new), tests/data/test_sync.py.

## Concerns
- Progress is per (asset, duration) pair, not across pairs.
- Lock check is not atomic across concurrent start_job callers (acceptable for a single UI).
- runs/jobs may need a .gitignore entry (.gitignore is being edited by someone else; not touched).

## Fix report (review issues)
1. stop_job: now only kills when pid > 0 (new `_kill_tree`, which also catches PermissionError/ProcessLookupError); pid 0 just marks stopped. Tests: test_stop_job_with_pid_zero_sends_no_signal_and_marks_stopped, test_kill_tree_ignores_missing_and_foreign_processes.
2. read_job: a running job with pid 0 and `started` under START_GRACE_S (30 s) reads running (`_starting`); start_job's lock check uses read_job so it gets JobBusy. Tests: test_starting_job_without_a_pid_holds_its_lock_and_reads_running, test_job_without_a_pid_for_longer_than_the_grace_reads_stopped (60 s old).
Command: `uv run pytest tests/test_jobs.py tests/data/test_sync.py -q` -> 63 passed in 13.88s.
Files: src/po3bt/jobs.py, tests/test_jobs.py.
