import json
import re
import shutil
from dataclasses import asdict
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from fixtures.finder_cache import build_finder_cache
from streamlit.testing.v1 import AppTest

from po3bt.jobs import JobBusy, JobState
from po3bt.presets import STRATEGIES_ENV, list_presets
from po3bt.search.job import run_finder
from po3bt.search.report import REVEALS_ENV
from po3bt.sim.backtest import BET_DTYPES

PAGE = str(Path(__file__).resolve().parents[2] / "app" / "finder_page.py")
RUN_NAME = "20260101-000000-abc123"


@pytest.fixture(scope="module")
def finished(tmp_path_factory):
    root = tmp_path_factory.mktemp("page")
    spec = build_finder_cache(root / "cache", edge="momentum", seed=0)
    run_finder(spec, root / "cache", root / "run", root / "runs")
    return root


@pytest.fixture
def env(monkeypatch, tmp_path):
    for name in ("runs", "jobs", "strategies"):
        (tmp_path / name).mkdir()
    monkeypatch.setenv("PO3BT_RUNS", str(tmp_path / "runs"))
    monkeypatch.setenv("PO3BT_JOBS", str(tmp_path / "jobs"))
    monkeypatch.setenv(STRATEGIES_ENV, str(tmp_path / "strategies"))
    monkeypatch.setenv(REVEALS_ENV, str(tmp_path / "reveals.jsonl"))
    monkeypatch.setenv("PO3BT_CACHE", str(tmp_path / "cache"))
    return tmp_path


@pytest.fixture
def with_run(env, finished):
    shutil.copytree(finished / "run", env / "runs" / "search" / RUN_NAME)
    return env


def open_page() -> AppTest:
    return AppTest.from_file(PAGE, default_timeout=120).run()


def texts(elements) -> list[str]:
    return [element.value for element in elements]


def job_state(kind="finder", **changes) -> JobState:
    values = {
        "id": "20261028-100000-abc123", "kind": kind, "argv": [], "state": "running",
        "done": 0, "total": 0, "message": "", "pid": 1, "started": "2026-10-28T10:00:00Z",
        "finished": None, "error": None, "lock": None,
    }  # fmt: skip
    return JobState(**{**values, **changes})


def report_of(root: Path) -> dict:
    return json.loads((root / "runs" / "search" / RUN_NAME / "report.json").read_text())


def test_page_without_runs_invites_a_search(env):
    at = open_page()

    assert not at.exception
    assert any("No finder runs yet" in text for text in texts(at.info))
    assert at.selectbox(key="f_profile").value == "balanced"
    assert at.slider(key="f_holdout").value == 20
    assert at.number_input(key="f_budget").value == 300


def test_start_calls_start_job_with_the_documented_argv_and_lock(env, monkeypatch):
    started = []

    def fake_start_job(kind, argv, jobs_dir, lock=None):
        started.append((kind, list(argv), jobs_dir, lock))
        return job_state()

    monkeypatch.setattr("po3bt.jobs.start_job", fake_start_job)
    at = open_page()
    at.date_input(key="f_start").set_value(date(2026, 1, 1))
    at.date_input(key="f_end").set_value(date(2026, 2, 1))

    at.button(key="f_start_button").click().run()

    assert not at.exception
    ((kind, argv, jobs_dir, lock),) = started
    assert kind == "finder"
    assert jobs_dir == env / "jobs"
    assert lock == "finder-btc-5m"
    run_dir = Path(argv[argv.index("--run-dir") + 1])
    assert run_dir.parent == env / "runs" / "search"
    assert argv == [
        "-m", "po3bt.search",
        "--spec", str(run_dir / "spec.json"),
        "--run-dir", str(run_dir),
        "--cache-dir", str(env / "cache"),
    ]  # fmt: skip
    assert re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}", run_dir.name)
    spec = json.loads((run_dir / "spec.json").read_text())
    assert spec["asset"] == "btc" and spec["budget"] == 300 and spec["profile"] == "balanced"
    assert spec["holdout_frac"] == pytest.approx(0.2)


def test_start_says_so_when_the_market_is_already_searching(env, monkeypatch):
    def busy(*args, **kwargs):
        raise JobBusy("finder-btc-5m")

    monkeypatch.setattr("po3bt.jobs.start_job", busy)
    at = open_page()

    at.button(key="f_start_button").click().run()

    assert not at.exception
    assert "A finder run of this market is already running." in texts(at.warning)
    assert not list((env / "runs" / "search").glob("*"))


def test_start_is_disabled_for_an_empty_range(env):
    at = open_page()
    at.date_input(key="f_end").set_value(at.date_input(key="f_start").value)

    at.run()

    assert at.button(key="f_start_button").disabled


def test_run_without_a_report_shows_its_job_progress(env):
    run_dir = env / "runs" / "search" / RUN_NAME
    run_dir.mkdir(parents=True)
    job = job_state(
        argv=["-m", "po3bt.search", "--run-dir", str(run_dir)], message="backtests 3/10"
    )
    (env / "jobs" / f"{job.id}.json").write_text(json.dumps(asdict(job)))

    at = open_page()

    assert not at.exception
    assert any("backtests 3/10" in text for text in texts(at.caption))


def test_a_fixture_run_renders_the_banner_and_the_leaderboard(with_run):
    at = open_page()

    assert not at.exception
    banners = texts(at.success) + texts(at.warning) + texts(at.error)
    assert any(
        text.startswith(("Tradeable candidate", "Passed pre-holdout", "No proven edge"))
        for text in banners
    )
    frames = [element.value for element in at.dataframe]
    leaderboard = next(frame for frame in frames if "Strategy" in frame.columns)
    assert len(leaderboard) == len(report_of(with_run)["leaderboard"])
    assert any("Pre-holdout (all, cap 0.99)" in frame.columns for frame in frames)


def test_reveal_is_disabled_until_the_checkbox_is_ticked(with_run):
    at = open_page()
    assert at.button(key="f_reveal").disabled

    at.checkbox(key="f_confirm_reveal").check().run()

    assert not at.button(key="f_reveal").disabled


def test_reveal_shows_the_holdout_and_counts_the_reveal(with_run):
    at = open_page()
    at.checkbox(key="f_confirm_reveal").check().run()

    at.button(key="f_reveal").click().run()

    assert not at.exception
    assert any("Holdout revealed 1 time on this range" in t for t in texts(at.caption))
    assert not [button for button in at.button if button.key == "f_reveal"]
    assert report_of(with_run)["holdout"] is not None


def test_a_second_reveal_says_the_holdout_is_no_longer_clean(with_run):
    spec = report_of(with_run)["spec"]
    entry = {
        "kind": "holdout_reveal", "asset": spec["asset"], "duration": spec["duration"],
        "start_ts": spec["start_ts"], "end_ts": spec["end_ts"], "key": "x", "timestamp": "t",
    }  # fmt: skip
    (with_run / "reveals.jsonl").write_text(json.dumps(entry) + "\n")
    at = open_page()
    at.checkbox(key="f_confirm_reveal").check().run()

    at.button(key="f_reveal").click().run()

    assert "revealed 2 times — no longer clean" in texts(at.warning)


def test_open_in_backtester_hands_the_settings_over(with_run, monkeypatch):
    switched = []
    monkeypatch.setattr("streamlit.switch_page", lambda page: switched.append(page))
    at = open_page()

    at.button(key="f_open").click().run()

    assert not at.exception
    assert switched == ["backtest_page.py"]
    row = report_of(with_run)["recommendation_row"]
    pending = at.session_state["pending_settings"]
    assert pending["asset"] == "btc"
    assert pending["signal"] == row["settings"]["signal"]
    assert pending["price_cap"] == float(row["filter"].split("|")[1])


def test_save_as_preset_writes_a_finder_preset(with_run):
    at = open_page()
    at.text_input(key="f_preset_name").set_value("Found it")

    at.button(key="f_save_preset").click().run()

    assert not at.exception
    saved, _ = list_presets(with_run / "strategies")
    assert [(p.name, p.source) for p in saved] == [("Found it", "finder")]


def test_save_as_preset_shows_a_slug_collision(with_run):
    at = open_page()
    at.text_input(key="f_preset_name").set_value("Found it")
    at.button(key="f_save_preset").click().run()
    at.text_input(key="f_preset_name").set_value("Found-it")

    at.button(key="f_save_preset").click().run()

    assert any("Could not save 'Found-it'" in text for text in texts(at.error))


def test_verify_starts_a_trades_job_for_the_recommendations_slugs(with_run, monkeypatch):
    started = []

    def fake_start_job(kind, argv, jobs_dir, lock=None):
        started.append((kind, list(argv), jobs_dir, lock))
        return job_state("trades")

    monkeypatch.setattr("po3bt.jobs.start_job", fake_start_job)
    at = open_page()

    at.button(key="f_verify").click().run()

    assert not at.exception
    ((kind, argv, jobs_dir, lock),) = started
    assert kind == "trades" and lock == "trades-btc-5m" and jobs_dir == with_run / "jobs"
    assert argv[:7] == [
        "-m", "po3bt.data.sync_trades", "--asset", "btc", "--duration", "5m", "--slugs-file"
    ]
    slugs = Path(argv[7]).read_text().split()
    assert slugs and slugs == sorted(set(slugs))
    assert slugs[0].startswith("btc-updown-5m-")


def test_rerun_with_real_trades_shows_pre_holdout_tiles_only_before_the_reveal(
    with_run, monkeypatch
):
    calls = []

    class Result:
        bets = pd.DataFrame({name: pd.Series(dtype=dtype) for name, dtype in BET_DTYPES.items()})

    def fake_run_backtest(settings, cache_dir):
        calls.append(settings)
        return Result()

    monkeypatch.setattr("po3bt.sim.backtest.run_backtest", fake_run_backtest)
    at = open_page()

    at.button(key="f_rerun_trades").click().run()

    assert not at.exception
    assert [s.fill for s in calls] == ["trades"]
    labels = [metric.label for metric in at.metric]
    assert any(label.startswith("Pre-holdout (real trades)") for label in labels)
    assert not any(label.startswith("Holdout (real trades)") for label in labels)
