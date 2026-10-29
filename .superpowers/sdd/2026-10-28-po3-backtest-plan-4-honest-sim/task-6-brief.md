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

