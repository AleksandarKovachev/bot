import dataclasses
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fixtures.finder_cache import START_TS, build_finder_cache

from po3bt.data.store import load_markets, save_markets, save_trade_slugs
from po3bt.jobs import JOBS_ENV, read_job
from po3bt.search import __main__ as cli
from po3bt.search import job, runner
from po3bt.search.evaluate import (
    Candidates,
    apply_filter,
    make_folds,
    recommend,
    walk_forward,
)
from po3bt.search.job import run_finder
from po3bt.search.report import REVEALS_ENV, build_report, reveal_holdout
from po3bt.search.space import BASELINE_FILTER, filters_for, sample_configs
from po3bt.search.spec import FinderError, FinderSpec, effective_start, holdout_start
from po3bt.settings import BacktestSettings
from po3bt.sim.backtest import run_backtest
from po3bt.stats import runlog

DAY_S = 86_400


class Recorder:
    def __init__(self):
        self.calls = []

    def progress(self, done, total, message=""):
        self.calls.append(("progress", message))

    def finish(self, message=""):
        self.calls.append(("finish", message))

    def fail(self, error):
        self.calls.append(("fail", error))


@pytest.fixture(scope="module", params=[0, 1])
def noise(request, tmp_path_factory):
    root = tmp_path_factory.mktemp("noise")
    spec = build_finder_cache(root / "cache", seed=request.param)
    report = run_finder(spec, root / "cache", root / "run", root / "runs")
    return spec, report, root


@pytest.fixture(scope="module", params=[0, 1, 2, 3])
def momentum(request, tmp_path_factory):
    root = tmp_path_factory.mktemp("momentum")
    spec = build_finder_cache(root / "cache", edge="momentum", seed=request.param)
    report = run_finder(spec, root / "cache", root / "run", root / "runs")
    return spec, report, root


@pytest.fixture(scope="module", params=["conservative", "aggressive"])
def momentum_profile(request, tmp_path_factory):
    root = tmp_path_factory.mktemp(f"momentum-{request.param}")
    base = build_finder_cache(root / "cache", edge="momentum", seed=0)
    spec = dataclasses.replace(base, profile=request.param)
    return spec, run_finder(spec, root / "cache", root / "run", root / "runs"), root


def test_run_finder_with_a_profile_still_recommends_momentum_with_all_baselines(momentum_profile):
    spec, report, root = momentum_profile

    settings = report["recommendation_row"]["settings"]
    assert report["profile"] == spec.profile
    assert (settings["signal"], settings["baseline"], settings["baseline_n"]) == (
        "baseline", "momentum", 1,
    )  # fmt: skip
    assert report["verdict"] == {"status": "pre_holdout_pass", "failed": []}
    assert len(report["baselines"]) == 9
    caps = {"conservative": {"0.55", "0.52"}, "aggressive": {"0.99", "0.60"}}[spec.profile]
    assert {row["filter"].split("|")[1] for row in report["leaderboard"]} <= caps
    assert {pick[2].split("|")[2] for pick in report["walk_forward"]["picks"] if pick[2]} <= caps
    assert (root / "run" / "report.md").exists()


def test_run_finder_on_a_random_walk_finds_no_edge(noise):
    _, report, root = noise

    assert json.loads((root / "run" / "report.json").read_text()) == report
    assert report["verdict"]["status"] == "no_edge"
    assert len(report["folds"]) == 4
    assert [pick[:2] for pick in report["walk_forward"]["picks"]] == report["folds"][2:]
    assert len(report["baselines"]) == 9
    assert report["bets_dir"].startswith(str(root / "runs" / "search" / "cache"))
    assert (root / "run" / "spec.json").exists()
    assert "## Verdict" in (root / "run" / "report.md").read_text(encoding="utf-8")


def test_run_finder_on_a_momentum_walk_passes_and_is_tradeable_after_the_reveal(
    momentum, tmp_path
):
    _, report, root = momentum

    settings = report["recommendation_row"]["settings"]
    assert settings["signal"] == "baseline"
    assert settings["baseline"] == "momentum"
    assert settings["baseline_n"] == 1
    assert report["verdict"] == {"status": "pre_holdout_pass", "failed": []}

    shutil.copytree(root / "run", tmp_path / "run")
    result = reveal_holdout(tmp_path / "run", Path(report["bets_dir"]), tmp_path / "reveals.jsonl")
    revealed = json.loads((tmp_path / "run" / "report.json").read_text())
    assert result["reveals"] == 1
    assert revealed["verdict"]["status"] == "tradeable"


def test_run_finder_logs_every_sampled_configuration_as_tried(tmp_path, monkeypatch):
    log = tmp_path / "runs.jsonl"
    monkeypatch.setenv("PO3BT_RUNLOG", str(log))
    spec = build_finder_cache(tmp_path / "cache")

    report = run_finder(spec, tmp_path / "cache", tmp_path / "run", tmp_path / "runs")

    configs = sample_configs(spec)
    entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [entry["hash"] for entry in entries] == [s.settings_hash() for s in configs]
    assert {entry["report"] for entry in entries} == {str(tmp_path / "run" / "report.md")}
    assert report["scored"] == {"configs": len(configs), "filters": 20}
    tried = runlog.count_tried(log, spec.asset, spec.duration, spec.start_ts, spec.end_ts)
    assert tried == len(configs)

    run_finder(spec, tmp_path / "cache", tmp_path / "run2", tmp_path / "runs")

    assert runlog.count_tried(log, spec.asset, spec.duration, spec.start_ts, spec.end_ts) == tried


def test_run_finder_reads_only_the_finder_columns_and_keeps_no_filtered_copies(
    tmp_path, monkeypatch
):
    spec = build_finder_cache(tmp_path / "cache")
    seen = {}
    real_candidates = job.candidates

    def spy(bets_by_hash, holdout, **kwargs):
        seen["frames"] = bets_by_hash
        seen["cands"] = real_candidates(bets_by_hash, holdout, **kwargs)
        return seen["cands"]

    monkeypatch.setattr(job, "candidates", spy)

    run_finder(spec, tmp_path / "cache", tmp_path / "run", tmp_path / "runs")

    assert seen["frames"]
    assert {tuple(frame.columns) for frame in seen["frames"].values()} == {job.FINDER_COLUMNS}
    cached = next((tmp_path / "runs" / "search" / "cache").rglob("*.parquet"))
    stored = pd.read_parquet(cached)
    assert set(job.FINDER_COLUMNS) < set(stored.columns)  # the bets cache keeps every column
    assert isinstance(seen["cands"], Candidates)
    assert all(isinstance(rows, np.ndarray) for _, rows in seen["cands"]._rows.values())


def test_lean_lazy_candidates_give_the_report_of_full_eager_frames(momentum):
    spec, report, _ = momentum
    settings_by_hash = {s.settings_hash(): s for s in sample_configs(spec)}
    bets_dir = Path(report["bets_dir"])
    full = {digest: pd.read_parquet(bets_dir / f"{digest}.parquet") for digest in settings_by_hash}
    edge = holdout_start(spec)
    pre = {digest: bets[bets["start_ts"] < edge] for digest, bets in full.items()}
    eager = {
        f"{digest}|{f.id}": apply_filter(bets, f)
        for digest, bets in pre.items()
        for f in filters_for(spec.profile)
    }
    eager_baselines = {
        f"{digest}|{BASELINE_FILTER.id}": apply_filter(bets, BASELINE_FILTER)
        for digest, bets in pre.items()
        if settings_by_hash[digest].signal == "baseline"
    }
    folds = make_folds(effective_start(spec), edge)
    wf = walk_forward(eager, folds, spec.min_bets_per_fold, spec.profile)
    pick = recommend(eager, len(folds), spec.min_bets_per_fold, spec.profile)

    again = build_report(spec, settings_by_hash, eager, folds, wf, pick, eager_baselines)

    assert again == {key: value for key, value in report.items() if key != "bets_dir"}


def test_run_finder_rejects_a_half_synced_range(tmp_path):
    spec = build_finder_cache(tmp_path / "cache")
    markets = load_markets(tmp_path / "cache", spec.asset, spec.duration)
    save_markets(tmp_path / "cache", spec.asset, spec.duration, markets.iloc[::2])

    with pytest.raises(FinderError, match="sync it first"):
        run_finder(spec, tmp_path / "cache", tmp_path / "run", tmp_path / "runs")

    assert not (tmp_path / "runs").exists()


def test_run_finder_with_real_trades_refuses_a_range_without_synced_trades(tmp_path):
    spec = dataclasses.replace(build_finder_cache(tmp_path / "cache"), fill="trades")

    with pytest.raises(FinderError) as caught:
        run_finder(spec, tmp_path / "cache", tmp_path / "run", tmp_path / "runs")

    assert str(caught.value) == (
        "Only 0.0% of the range's markets have synced trades (minimum 95%). Sync real trades "
        "first (Verify with real trades, or the trades sync CLI)."
    )
    assert not (tmp_path / "runs").exists()
    assert not (tmp_path / "run").exists()


def test_run_finder_with_real_trades_needs_95_percent_of_the_markets_synced(
    tmp_path, monkeypatch
):
    spec = dataclasses.replace(build_finder_cache(tmp_path / "cache"), fill="trades")
    slugs = list(load_markets(tmp_path / "cache", spec.asset, spec.duration)["slug"])
    synced = set(slugs[: int(len(slugs) * 0.9496)])
    save_trade_slugs(tmp_path / "cache", spec.asset, spec.duration, synced)

    with pytest.raises(FinderError, match=r"Only 94\.9% of the range's markets have synced"):
        run_finder(spec, tmp_path / "cache", tmp_path / "run", tmp_path / "runs")

    class PastTheCheck(Exception):
        pass

    def stop(*args, **kwargs):
        raise PastTheCheck

    monkeypatch.setattr(job, "run_configs", stop)
    save_trade_slugs(tmp_path / "cache", spec.asset, spec.duration, set(slugs))
    with pytest.raises(PastTheCheck):
        run_finder(spec, tmp_path / "cache", tmp_path / "run", tmp_path / "runs")


def test_run_finder_on_quotes_does_not_need_synced_trades(tmp_path, monkeypatch):
    spec = build_finder_cache(tmp_path / "cache")

    class PastTheCheck(Exception):
        pass

    def stop(*args, **kwargs):
        raise PastTheCheck

    monkeypatch.setattr(job, "run_configs", stop)
    with pytest.raises(PastTheCheck):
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


def test_a_new_holdout_or_a_trades_sync_reuses_the_quote_fill_bets(tmp_path, monkeypatch):
    spec = build_finder_cache(tmp_path / "cache")
    first = run_finder(spec, tmp_path / "cache", tmp_path / "run", tmp_path / "runs")
    slugs = set(load_markets(tmp_path / "cache", spec.asset, spec.duration)["slug"])
    save_trade_slugs(tmp_path / "cache", spec.asset, spec.duration, slugs)
    chunks = []
    monkeypatch.setattr(runner, "_run_chunk", lambda *args: chunks.append(args) or [])

    again = run_finder(
        dataclasses.replace(spec, holdout_frac=0.3), tmp_path / "cache", tmp_path / "run2",
        tmp_path / "runs",
    )  # fmt: skip

    assert chunks == []
    assert again["bets_dir"] == first["bets_dir"]
    assert again["spec"]["holdout_frac"] == 0.3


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


def test_main_without_runs_root_puts_the_bets_cache_under_the_env_root(tmp_path, monkeypatch):
    spec = build_finder_cache(tmp_path / "cache")
    monkeypatch.setenv("PO3BT_RUNS", str(tmp_path / "env-runs"))
    args = _cli_args(tmp_path, spec, tmp_path / "job.json")
    del args[args.index("--runs-root") : args.index("--runs-root") + 2]

    code = cli.main(args)

    assert code == 0
    assert list((tmp_path / "env-runs" / "search" / "cache").glob("btc_5m_*"))


def test_run_finder_reports_its_steps_in_order(tmp_path):
    spec = build_finder_cache(tmp_path / "cache")
    recorder = Recorder()

    run_finder(spec, tmp_path / "cache", tmp_path / "run", tmp_path / "runs", reporter=recorder)

    messages = [message for _, message in recorder.calls]
    backtests = [m for m in messages if m.startswith("backtests ")]
    total = backtests[-1].split("/")[1]
    assert backtests[-1] == f"backtests {total}/{total}"
    assert [m for m in messages if not m.startswith("backtests ")] == [
        "coverage", "sampling", "walk-forward", "report", "done",
    ]  # fmt: skip
    assert messages.index("sampling") < messages.index(backtests[0]) < messages.index("walk-forward")
    assert recorder.calls[-1][0] == "finish"


def test_run_finder_floors_the_coverage_percentage(tmp_path):
    spec = build_finder_cache(tmp_path / "cache")
    markets = load_markets(tmp_path / "cache", spec.asset, spec.duration)
    keep = int(len(markets) * 0.9496)
    save_markets(tmp_path / "cache", spec.asset, spec.duration, markets.iloc[:keep])

    with pytest.raises(FinderError, match=r"Only 94\.9% of the range"):
        run_finder(spec, tmp_path / "cache", tmp_path / "run", tmp_path / "runs")


def test_run_finder_on_a_range_with_no_closed_window_says_so(tmp_path):
    future = FinderSpec(
        asset="btc", duration="5m", start_ts=4_000_000_000, end_ts=4_000_000_000 + 28 * DAY_S,
        regime="all",
    )  # fmt: skip

    with pytest.raises(FinderError, match=r"^No window of this range has closed yet\.$"):
        run_finder(future, tmp_path / "cache", tmp_path / "run", tmp_path / "runs")


def test_run_finder_turns_a_range_without_current_regime_data_into_a_finder_error(tmp_path):
    spec = dataclasses.replace(build_finder_cache(tmp_path / "cache"), regime="current")

    with pytest.raises(FinderError, match="no data in the current regime"):
        run_finder(spec, tmp_path / "cache", tmp_path / "run", tmp_path / "runs")


def _cli_args(tmp_path, spec, job_file):
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(spec.to_json())
    job_file.write_text(json.dumps(_JOB))
    return [
        "--spec", str(spec_path), "--run-dir", str(tmp_path / "run"),
        "--cache-dir", str(tmp_path / "cache"), "--runs-root", str(tmp_path / "runs"),
        "--workers", "1", "--job-file", str(job_file),
    ]  # fmt: skip


_JOB = dict(
    id="j", kind="finder", argv=[], state="running", done=0, total=0, message="",
    pid=0, started="", finished=None, error=None, lock=None,
)  # fmt: skip


def test_main_exits_1_and_fails_the_job_on_a_finder_error(tmp_path, capsys):
    spec = build_finder_cache(tmp_path / "cache")
    markets = load_markets(tmp_path / "cache", spec.asset, spec.duration)
    save_markets(tmp_path / "cache", spec.asset, spec.duration, markets.iloc[::2])
    job_file = tmp_path / "job.json"

    code = cli.main(_cli_args(tmp_path, spec, job_file))

    job = read_job(job_file)
    assert code == 1
    assert "sync it first" in capsys.readouterr().err
    assert job.state == "failed"
    assert "sync it first" in job.error


def test_main_exits_2_and_fails_the_job_on_an_unexpected_error(tmp_path, monkeypatch, capsys):
    spec = build_finder_cache(tmp_path / "cache")
    job_file = tmp_path / "job.json"

    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(cli, "run_finder", boom)

    code = cli.main(_cli_args(tmp_path, spec, job_file))

    job = read_job(job_file)
    assert code == 2
    assert "boom" in capsys.readouterr().err
    assert job.state == "failed"
    assert "boom" in job.error


@pytest.mark.parametrize(
    "gates",
    [
        {"trend_filter": "with"},
        {"trend_filter": "against"},
        {"vol_filter": "mid"},
        {"vol_filter": "low", "trend_filter": "with", "min_strength": 0.25},
    ],
)
@pytest.mark.parametrize("signal", ["baseline", "mid"])
def test_gated_configs_find_their_warm_up_in_the_fixture_cache(tmp_path, signal, gates):
    spec = build_finder_cache(tmp_path / "cache")
    extra = {"baseline": "momentum", "baseline_n": 1} if signal == "baseline" else {}
    config = BacktestSettings(
        asset=spec.asset, duration=spec.duration, start_ts=spec.start_ts, end_ts=spec.end_ts,
        signal=signal, **extra, **gates,
    )  # fmt: skip

    result = run_backtest(config, tmp_path / "cache")

    assert len(result.bets) > 0
