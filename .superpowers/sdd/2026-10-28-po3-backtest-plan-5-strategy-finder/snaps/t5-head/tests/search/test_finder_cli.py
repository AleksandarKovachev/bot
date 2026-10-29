import dataclasses
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fixtures.finder_cache import START_TS, build_finder_cache

from po3bt.data.store import load_markets, save_markets
from po3bt.jobs import JOBS_ENV, read_job
from po3bt.search import runner
from po3bt.search.job import run_finder
from po3bt.search.report import REVEALS_ENV, reveal_holdout
from po3bt.search.spec import FinderError

DAY_S = 86_400


@pytest.fixture(scope="module")
def noise(tmp_path_factory):
    root = tmp_path_factory.mktemp("noise")
    spec = build_finder_cache(root / "cache")
    report = run_finder(spec, root / "cache", root / "run", root / "runs")
    return spec, report, root


@pytest.fixture(scope="module")
def momentum(tmp_path_factory):
    root = tmp_path_factory.mktemp("momentum")
    spec = build_finder_cache(root / "cache", edge="momentum")
    report = run_finder(spec, root / "cache", root / "run", root / "runs")
    return spec, report, root


def test_run_finder_on_a_random_walk_finds_no_edge(noise):
    _, report, root = noise

    assert json.loads((root / "run" / "report.json").read_text()) == report
    assert report["verdict"]["status"] == "no_edge"
    assert len(report["folds"]) == 4
    assert [pick[:2] for pick in report["walk_forward"]["picks"]] == report["folds"][2:]
    assert len(report["baselines"]) == 9
    assert report["bets_dir"].startswith(str(root / "runs" / "search" / "cache"))
    assert (root / "run" / "spec.json").exists()


def test_run_finder_on_a_momentum_walk_recommends_the_momentum_baseline(momentum):
    _, report, _ = momentum

    row = next(r for r in report["leaderboard"] if r["key"] == report["recommendation"])
    assert row["settings"]["signal"] == "baseline"
    assert row["settings"]["baseline"] == "momentum"
    assert row["settings"]["baseline_n"] == 1
    assert report["verdict"] == {"status": "pre_holdout_pass", "failed": []}


def test_reveal_holdout_makes_the_momentum_walk_tradeable(momentum, tmp_path):
    _, report, root = momentum

    result = reveal_holdout(root / "run", Path(report["bets_dir"]), tmp_path / "reveals.jsonl")

    revealed = json.loads((root / "run" / "report.json").read_text())
    assert result["reveals"] == 1
    assert revealed["verdict"]["status"] == "tradeable"


def test_run_finder_rejects_a_half_synced_range(tmp_path):
    spec = build_finder_cache(tmp_path / "cache")
    markets = load_markets(tmp_path / "cache", spec.asset, spec.duration)
    save_markets(tmp_path / "cache", spec.asset, spec.duration, markets.iloc[::2])

    with pytest.raises(FinderError, match="sync it first"):
        run_finder(spec, tmp_path / "cache", tmp_path / "run", tmp_path / "runs")


def test_run_finder_rejects_a_range_with_fewer_than_three_folds(tmp_path):
    spec = build_finder_cache(tmp_path / "cache")
    short = dataclasses.replace(spec, end_ts=START_TS + 10 * DAY_S)

    with pytest.raises(FinderError, match="need at least 3 folds"):
        run_finder(short, tmp_path / "cache", tmp_path / "run", tmp_path / "runs")


def test_run_finder_rerun_computes_no_new_backtests(noise, monkeypatch):
    spec, report, root = noise
    chunks = []
    monkeypatch.setattr(runner, "_run_chunk", lambda *args: chunks.append(args) or [])

    again = run_finder(spec, root / "cache", root / "run2", root / "runs")

    assert chunks == []
    assert again == report


def test_cli_ends_the_job_done(tmp_path):
    spec = build_finder_cache(tmp_path / "cache")
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(spec.to_json())
    job_file = tmp_path / "job.json"
    job_file.write_text(
        json.dumps(
            dict(id="j", kind="finder", argv=[], state="running", done=0, total=0, message="",
                 pid=0, started="", finished=None, error=None, lock=None)
        )
    )
    env = {
        **os.environ,
        JOBS_ENV: str(tmp_path / "jobs"),
        REVEALS_ENV: str(tmp_path / "reveals.jsonl"),
    }

    done = subprocess.run(
        [sys.executable, "-m", "po3bt.search", "--spec", str(spec_path),
         "--run-dir", str(tmp_path / "run"), "--cache-dir", str(tmp_path / "cache"),
         "--runs-root", str(tmp_path / "runs"), "--workers", "1", "--job-file", str(job_file)],
        capture_output=True, text=True, env=env, timeout=600,
    )  # fmt: skip

    assert done.returncode == 0, done.stderr
    assert read_job(job_file).state == "done"
    assert (tmp_path / "run" / "report.json").exists()
