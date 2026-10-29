import json
import os
import secrets
import signal
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from pathlib import Path

JOBS_ENV = "PO3BT_JOBS"
REPO_DIR = Path(__file__).resolve().parents[2]  # src/po3bt/jobs.py is in the repository
RUNNING, DONE, FAILED, STOPPED = "running", "done", "failed", "stopped"
WINDOWS = sys.platform == "win32"
STILL_ACTIVE = 259
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
REPLACE_ATTEMPTS = 20
START_GRACE_S = 30  # a running job without a pid yet is starting, not dead, for this long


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
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(values))
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(temp, path)
            return
        except PermissionError:  # Windows: a reader has the file open for a moment
            if attempt == REPLACE_ATTEMPTS - 1:
                temp.unlink(missing_ok=True)
                raise
            time.sleep(0.05)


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
        values = json.loads(path.read_text())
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


def start_job(
    kind: str, argv: Sequence[str], jobs_dir: Path, lock: str | None = None
) -> JobState:
    """Spawn `python *argv --job-file <job file>` detached and return its state.

    Raises JobBusy when a running job holds the lock.
    """
    jobs_dir.mkdir(parents=True, exist_ok=True)
    if lock is not None and any(
        job.lock == lock and job.state == RUNNING for job in list_jobs(jobs_dir)
    ):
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
    values = json.loads(path.read_text())
    if values["pid"] in (0, state.pid):  # the job has not yet written its own pid
        values["pid"] = state.pid
        _write(path, values)
    return state


class JobReporter:
    """Writes a job's progress into its job file; every write replaces the file atomically."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def _update(self, **changes) -> None:
        values = json.loads(self._path.read_text())
        values["pid"] = os.getpid()
        values.update(changes)
        _write(self._path, values)

    def progress(self, done: int, total: int, message: str = "") -> None:
        self._update(done=done, total=total, message=message)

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
    values = json.loads(path.read_text())
    values.update(state=STOPPED, finished=_now())
    _write(path, values)
