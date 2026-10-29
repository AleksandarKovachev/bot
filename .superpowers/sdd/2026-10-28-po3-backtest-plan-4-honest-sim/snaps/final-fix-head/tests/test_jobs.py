import json
import subprocess
import sys
import time

import pytest

from po3bt import jobs
from po3bt.jobs import JobBusy, JobReporter, JobState, list_jobs, pid_alive, read_job, start_job, stop_job

REPORTING_SCRIPT = (
    "import sys; from po3bt.jobs import JobReporter; "
    "r = JobReporter(__import__('pathlib').Path(sys.argv[-1])); "
    "r.progress(1, 2, 'half'); r.finish()"
)


def wait_for(predicate, timeout=30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return False


def job_path(jobs_dir, state):
    return jobs_dir / f"{state.id}.json"


def write_job(jobs_dir, **fields):
    values = {
        "id": "20260101-000000-abcdef",
        "kind": "t",
        "argv": [],
        "state": "running",
        "done": 0,
        "total": 0,
        "message": "",
        "pid": 0,
        "started": "2026-01-01T00:00:00Z",
        "finished": None,
        "error": None,
        "lock": None,
    }
    values.update(fields)
    jobs_dir.mkdir(parents=True, exist_ok=True)
    path = jobs_dir / f"{values['id']}.json"
    path.write_text(json.dumps(values))
    return path


def exited_pid():
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return process.pid


def test_default_jobs_dir_uses_env_then_repo_runs(monkeypatch, tmp_path):
    monkeypatch.setenv(jobs.JOBS_ENV, str(tmp_path / "env-jobs"))
    assert jobs.default_jobs_dir() == tmp_path / "env-jobs"

    monkeypatch.delenv(jobs.JOBS_ENV)
    assert jobs.default_jobs_dir() == jobs.REPO_DIR / "runs" / "jobs"
    assert (jobs.REPO_DIR / "pyproject.toml").exists()


def test_job_reports_progress_and_finishes(tmp_path):
    state = start_job("t", ["-c", REPORTING_SCRIPT], tmp_path)
    try:
        assert wait_for(lambda: read_job(job_path(tmp_path, state)).state == "done")
        final = read_job(job_path(tmp_path, state))
    finally:
        stop_job_quietly(state, tmp_path)

    assert (final.done, final.total, final.message) == (1, 2, "half")
    assert final.finished is not None
    assert final.kind == "t"
    assert final.argv[0] == "-c"
    assert (tmp_path / f"{state.id}.log").exists()


def stop_job_quietly(state, jobs_dir):
    if pid_alive(state.pid):
        stop_job(state, jobs_dir)


def test_dead_running_job_reads_stopped_and_frees_its_lock(tmp_path):
    path = write_job(tmp_path, pid=exited_pid(), lock="sync-btc-5m")

    assert read_job(path).state == "stopped"
    state = start_job("t", ["-c", "pass"], tmp_path, lock="sync-btc-5m")
    wait_for(lambda: not pid_alive(state.pid))

    assert state.lock == "sync-btc-5m"


def test_live_lock_raises_job_busy_and_stop_job_ends_it(tmp_path):
    state = start_job("t", ["-c", "import time; time.sleep(60)"], tmp_path, lock="L")
    try:
        assert pid_alive(state.pid)
        with pytest.raises(JobBusy):
            start_job("t", ["-c", "pass"], tmp_path, lock="L")
        start_job("t", ["-c", "pass"], tmp_path, lock="other")

        stop_job(state, tmp_path)

        assert wait_for(lambda: not pid_alive(state.pid))
        assert read_job(job_path(tmp_path, state)).state == "stopped"
    finally:
        stop_job_quietly(state, tmp_path)


def test_unreadable_job_file_reads_failed(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not json")

    state = read_job(path)

    assert state.state == "failed"
    assert state.error == "unreadable job file"


def test_list_jobs_is_newest_first(tmp_path):
    write_job(tmp_path, id="20260101-000000-aaaaaa", state="done")
    write_job(tmp_path, id="20260102-000000-bbbbbb", state="done")

    assert [job.id for job in list_jobs(tmp_path)] == [
        "20260102-000000-bbbbbb",
        "20260101-000000-aaaaaa",
    ]
    assert list_jobs(tmp_path / "missing") == []


def test_reporter_fail_records_the_error_and_keeps_the_rest(tmp_path):
    path = write_job(tmp_path, pid=exited_pid(), kind="sync", lock="x")

    JobReporter(path).progress(3, 9, "m")
    JobReporter(path).fail("boom")

    state = read_job(path)
    assert (state.state, state.error, state.done, state.total) == ("failed", "boom", 3, 9)
    assert (state.kind, state.lock) == ("sync", "x")
    assert state.finished is not None
    assert not list(tmp_path.glob("*.tmp"))


def test_pid_alive_for_self_and_an_exited_process():
    import os

    assert pid_alive(os.getpid())
    assert not pid_alive(exited_pid())


def test_job_state_is_a_dataclass_of_the_documented_fields():
    fields = list(JobState.__dataclass_fields__)

    assert fields == [
        "id", "kind", "argv", "state", "done", "total", "message", "pid",
        "started", "finished", "error", "lock",
    ]  # fmt: skip


def test_starting_job_without_a_pid_holds_its_lock_and_reads_running(tmp_path):
    path = write_job(tmp_path, pid=0, lock="L", started=jobs._now())

    assert read_job(path).state == "running"
    with pytest.raises(JobBusy):
        start_job("t", ["-c", "pass"], tmp_path, lock="L")


def test_job_without_a_pid_for_longer_than_the_grace_reads_stopped(tmp_path):
    old = jobs.datetime.fromtimestamp(time.time() - 60, tz=jobs.timezone.utc)
    path = write_job(tmp_path, pid=0, started=old.strftime("%Y-%m-%dT%H:%M:%SZ"))

    assert read_job(path).state == "stopped"


def test_stop_job_with_pid_zero_sends_no_signal_and_marks_stopped(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(jobs, "_kill_tree", lambda pid: calls.append(pid))
    path = write_job(tmp_path, pid=0)

    stop_job(read_job(path), tmp_path)

    assert calls == []
    assert json.loads(path.read_text())["state"] == "stopped"


def test_kill_tree_ignores_missing_and_foreign_processes(monkeypatch):
    def refuse(pid, sig):
        raise PermissionError

    monkeypatch.setattr(jobs, "WINDOWS", False)
    monkeypatch.setattr(jobs.os, "killpg", refuse, raising=False)

    jobs._kill_tree(12345)


def test_running_holder_finds_the_running_job_of_any_of_the_locks():
    def job(lock, state="running"):
        return JobState(
            id=lock or "x", kind="k", argv=[], state=state, done=0, total=0, message="", pid=1,
            started="", finished=None, error=None, lock=lock,
        )  # fmt: skip

    finder = job(jobs.market_lock("finder", "btc", "5m"))
    all_jobs = [job("sync-btc-5m", state="done"), job("trades-eth-5m"), finder, job(None)]

    assert jobs.running_holder(all_jobs, {"finder-btc-5m", "sync-sol-1h"}) is finder
    assert jobs.running_holder(all_jobs, {"sync-btc-5m", "trades-btc-5m"}) is None
    assert jobs.running_holder([], {"finder-btc-5m"}) is None


def test_a_transient_read_error_keeps_a_running_job_running_and_locked(tmp_path, monkeypatch):
    path = write_job(tmp_path, pid=0, lock="L", started=jobs._now())
    real_read = type(path).read_text
    failures = []

    def flaky(self, *args, **kwargs):
        if self == path and len(failures) < 2:
            failures.append(self)
            raise PermissionError("[WinError 5] Access is denied")
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(type(path), "read_text", flaky)
    monkeypatch.setattr(jobs.time, "sleep", lambda seconds: None)

    state = read_job(path)

    assert len(failures) == 2
    assert (state.state, state.lock, state.error) == ("running", "L", None)
    failures.clear()
    with pytest.raises(JobBusy):
        start_job("t", ["-c", "pass"], tmp_path, lock="L")


def test_a_job_file_that_stays_unreadable_reads_failed(tmp_path, monkeypatch):
    path = write_job(tmp_path)

    def denied(self, *args, **kwargs):
        raise PermissionError("[WinError 5] Access is denied")

    monkeypatch.setattr(type(path), "read_text", denied)
    monkeypatch.setattr(jobs.time, "sleep", lambda seconds: None)

    assert read_job(path).state == "failed"


def test_reporter_note_changes_only_the_message(tmp_path):
    path = write_job(tmp_path, pid=exited_pid())
    JobReporter(path).progress(3, 9, "m")

    JobReporter(path).note("phase two")

    state = read_job(path)
    assert (state.done, state.total, state.message) == (3, 9, "phase two")


def test_reporter_write_errors_are_logged_not_raised(tmp_path, monkeypatch, capsys):
    path = write_job(tmp_path, pid=exited_pid())

    def locked(target, values):
        raise PermissionError("[WinError 5] Access is denied")

    monkeypatch.setattr(jobs, "_write", locked)

    JobReporter(path).progress(1, 2, "half")
    JobReporter(path).finish()

    assert "could not update the job file" in capsys.readouterr().err
