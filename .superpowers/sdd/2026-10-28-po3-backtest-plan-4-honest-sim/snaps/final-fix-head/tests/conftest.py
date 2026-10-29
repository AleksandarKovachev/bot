"""Every test session writes its logs, reports, jobs and runs below a temp folder, never into the
repository's runs/: a test that forgets to point one of them elsewhere still cannot write there.
Tests that set these variables themselves (monkeypatch.setenv) override this."""

import os

import pytest

DEFAULT_DIRS = {
    "PO3BT_RUNLOG": "runs.jsonl",
    "PO3BT_REPORTS": "reports",
    "PO3BT_JOBS": "jobs",
    "PO3BT_RUNS": "runs",
    "PO3BT_REVEALS": "reveals.jsonl",
}


@pytest.fixture(scope="session", autouse=True)
def _outside_the_repository(tmp_path_factory):
    root = tmp_path_factory.mktemp("po3bt-env")
    saved = {name: os.environ.get(name) for name in DEFAULT_DIRS}
    for name, leaf in DEFAULT_DIRS.items():
        os.environ[name] = str(root / leaf)
    yield
    for name, value in saved.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
