import json
import os
import secrets
import signal
import subprocess
import sys
import time
from collections.abc import Collection, Sequence
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from pathlib import Path

from po3bt.fsutil import REPO_DIR, atomic_write_text

JOBS_ENV = "PO3BT_JOBS"
RUNNING, DONE, FAILED, STOPPED = "running", "done", "failed", "stopped"
WINDOWS = sys.platform == "win32"
STILL_ACTIVE = 259
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
START_GRACE_S = 30  # a running job without a pid yet is starting, not dead, for this long
READ_ATTEMPTS = 5  # a job file being replaced can be unreadable for a moment on Windows
READ_PAUSE_S = 0.05


@dataclass
class JobState:
    id: str
    kind: str
    argv: list[str]
    state: str  # running, done, failed or stopped
    done: int
    total: int
    message: str
    pid: int
    started: str
    finished: str | None
    error: str | None
    lock: str | None


class JobBusy(Exception):
    """A live job already holds the lock."""


def default_jobs_dir() -> Path:
    return Path(os.environ.get(JOBS_ENV) or REPO_DIR / "runs" / "jobs")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write(path: Path, values: dict) -> None:
    atomic_write_text(path, json.dumps(values))


def _read_values(path: Path) -> dict:
    """The job file's JSON. An OSError is retried: on Windows a file being replaced can refuse
    a read for a moment, and one bad read must not end a running job."""
    for attempt in range(READ_ATTEMPTS):
        try:
            text = path.read_text()
            break
        except FileNotFoundError:
            raise
        except OSError:
            if attempt == READ_ATTEMPTS - 1:
                raise
            time.sleep(READ_PAUSE_S)
    return json.loads(text)


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if WINDOWS:
        return _windows_pid_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _windows_pid_alive(pid: int) -> bool:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = wintypes.HANDLE
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def read_job(path: Path) -> JobState:
    try:
        values = _read_values(path)
        state = JobState(**{field.name: values[field.name] for field in fields(JobState)})
    except (OSError, ValueError, KeyError, TypeError):
        return JobState(
            id=path.stem, kind="", argv=[], state=FAILED, done=0, total=0, message="",
            pid=0, started="", finished=None, error="unreadable job file", lock=None,
        )  # fmt: skip
    if state.state == RUNNING and not pid_alive(state.pid) and not _starting(state):
        state.state = STOPPED
    return state


def _starting(state: JobState) -> bool:
    if state.pid != 0:
        return False
    try:
        started = datetime.strptime(state.started, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    age = (datetime.now(timezone.utc) - started.replace(tzinfo=timezone.utc)).total_seconds()
    return age < START_GRACE_S


def list_jobs(jobs_dir: Path) -> list[JobState]:
    """The jobs in jobs_dir, newest first (ids start with their UTC start time)."""
    paths = sorted(jobs_dir.glob("*.json"), key=lambda path: path.stem, reverse=True)
    return [read_job(path) for path in paths]


def market_lock(kind: str, asset: str, duration: str) -> str:
    """The lock a job of this kind holds on a market: one such job per market at a time."""
    return f"{kind}-{asset}-{duration}"


def running_holder(all_jobs: Sequence[JobState], locks: Collection[str]) -> JobState | None:
    """The first running job that holds one of locks, else None."""
    for job in all_jobs:
        if job.state == RUNNING and job.lock in locks:
            return job
    return None


def start_job(
    kind: str, argv: Sequence[str], jobs_dir: Path, lock: str | None = None
) -> JobState:
    """Spawn `python *argv --job-file <job file>` detached and return its state.

    Raises JobBusy when a running job holds the lock.
    """
    jobs_dir.mkdir(parents=True, exist_ok=True)
    if lock is not None and running_holder(list_jobs(jobs_dir), {lock}) is not None:
        raise JobBusy(lock)
    job_id = f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"
    path = jobs_dir / f"{job_id}.json"
    state = JobState(
        id=job_id, kind=kind, argv=list(argv), state=RUNNING, done=0, total=0, message="",
        pid=0, started=_now(), finished=None, error=None, lock=lock,
    )  # fmt: skip
    _write(path, asdict(state))
    command = [sys.executable, *argv, "--job-file", str(path)]
    if WINDOWS:
        flags = (
            subprocess.DETACHED_PROCESS
            | subprocess.CREATE_NEW_PROCESS_GROUP
            | subprocess.CREATE_NO_WINDOW
        )
        options = {"creationflags": flags}
    else:
        options = {"start_new_session": True}
    with (jobs_dir / f"{job_id}.log").open("wb") as log:
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=log, stderr=log, **options
        )
    state.pid = process.pid
    values = _read_values(path)
    if values["pid"] in (0, state.pid):  # the job has not yet written its own pid
        values["pid"] = state.pid
        _write(path, values)
    return state


class JobReporter:
    """Writes a job's progress into its job file; every write replaces the file atomically.

    A write that fails is printed to stderr (the job's log) and the job goes on: the work
    matters more than its progress line.
    """

    def __init__(self, path: Path) -> None:
        self._path = path

    def _update(self, **changes) -> None:
        try:
            values = _read_values(self._path)
            values["pid"] = os.getpid()
            values.update(changes)
            _write(self._path, values)
        except (OSError, ValueError) as error:
            print(f"could not update the job file {self._path}: {error!r}", file=sys.stderr)

    def progress(self, done: int, total: int, message: str = "") -> None:
        self._update(done=done, total=total, message=message)

    def note(self, message: str) -> None:
        """Change the message only: a new phase that keeps the count reached so far."""
        self._update(message=message)

    def finish(self, message: str = "") -> None:
        changes = {"state": DONE, "finished": _now()}
        if message:
            changes["message"] = message
        self._update(**changes)

    def fail(self, error: str) -> None:
        self._update(state=FAILED, finished=_now(), error=error)


def _kill_tree(pid: int) -> None:
    if WINDOWS:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
        return
    try:
        os.killpg(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass


def stop_job(state: JobState, jobs_dir: Path) -> None:
    """Kill the job's process tree and mark it stopped."""
    if state.pid > 0:  # pid 0 would signal the caller's own process group
        _kill_tree(state.pid)
    path = jobs_dir / f"{state.id}.json"
    values = _read_values(path)
    values.update(state=STOPPED, finished=_now())
    _write(path, values)
