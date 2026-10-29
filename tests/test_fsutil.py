import os
import threading

import pytest

from po3bt import fsutil
from po3bt.fsutil import atomic_write_bytes, atomic_write_text, atomic_write_via, temp_path


def test_repo_dir_is_the_repository():
    assert (fsutil.REPO_DIR / "pyproject.toml").exists()


def test_atomic_write_text_writes_utf8_with_lf_line_ends(tmp_path):
    path = tmp_path / "a.md"

    atomic_write_text(path, "é\nline\n")

    assert path.read_bytes() == "é\nline\n".encode("utf-8")
    assert list(tmp_path.iterdir()) == [path]


def test_atomic_write_bytes_replaces_an_existing_file(tmp_path):
    path = tmp_path / "a.bin"
    path.write_bytes(b"old")

    atomic_write_bytes(path, b"new")

    assert path.read_bytes() == b"new"
    assert list(tmp_path.iterdir()) == [path]


def test_the_temp_name_is_per_process_and_thread(tmp_path):
    names = []
    thread = threading.Thread(target=lambda: names.append(temp_path(tmp_path / "x.parquet")))
    thread.start()
    thread.join()

    mine = temp_path(tmp_path / "x.parquet")

    assert mine.name == f"x.parquet.{os.getpid()}.{threading.get_ident()}.tmp"
    assert names[0] != mine and names[0].suffix == ".tmp"


def test_a_denied_replace_is_retried_until_it_succeeds(tmp_path, monkeypatch):
    real_replace = os.replace
    calls = []

    def denied_twice(source, destination):
        calls.append(source)
        if len(calls) <= 2:
            raise PermissionError("[WinError 5] Access is denied")
        real_replace(source, destination)

    monkeypatch.setattr(os, "replace", denied_twice)
    monkeypatch.setattr(fsutil.time, "sleep", lambda seconds: None)

    atomic_write_text(tmp_path / "a.json", "{}")

    assert len(calls) == 3
    assert (tmp_path / "a.json").read_text() == "{}"
    assert list(tmp_path.glob("*.tmp")) == []


def test_a_replace_denied_every_time_raises_and_removes_the_temp(tmp_path, monkeypatch):
    calls = []

    def denied(source, destination):
        calls.append(source)
        raise PermissionError("[WinError 5] Access is denied")

    monkeypatch.setattr(os, "replace", denied)
    monkeypatch.setattr(fsutil.time, "sleep", lambda seconds: None)

    with pytest.raises(PermissionError):
        atomic_write_text(tmp_path / "a.json", "{}")

    assert len(calls) == fsutil.REPLACE_ATTEMPTS
    assert list(tmp_path.iterdir()) == []


def test_another_os_error_is_not_retried(tmp_path, monkeypatch):
    calls = []

    def broken(source, destination):
        calls.append(source)
        raise OSError("disk gone")

    monkeypatch.setattr(os, "replace", broken)

    with pytest.raises(OSError, match="disk gone"):
        atomic_write_text(tmp_path / "a.json", "{}")

    assert len(calls) == 1
    assert list(tmp_path.iterdir()) == []


def test_a_failing_write_keeps_the_old_file_and_removes_the_partial_temp(tmp_path):
    path = tmp_path / "a.parquet"
    path.write_bytes(b"old")

    def half_then_crash(temp):
        temp.write_bytes(b"PAR1 half")
        raise OSError("disk full")

    with pytest.raises(OSError, match="disk full"):
        atomic_write_via(path, half_then_crash)

    assert path.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [path]


def test_no_module_keeps_its_own_repo_dir_or_replace_loop():
    from po3bt import jobs, presets
    from po3bt.search import paths, report
    from po3bt.stats import run_report, runlog

    for module in (jobs, presets, paths, report, run_report, runlog):
        assert module.REPO_DIR is fsutil.REPO_DIR
    source = (fsutil.REPO_DIR / "src" / "po3bt").rglob("*.py")
    replacing = sorted(
        path.name for path in source if "os.replace(" in path.read_text(encoding="utf-8")
    )
    assert replacing == ["fsutil.py"]
