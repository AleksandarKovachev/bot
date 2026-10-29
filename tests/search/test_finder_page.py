import json
import os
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
from po3bt.search.spec import FinderSpec, holdout_start
from po3bt.search.view import SAVE_LOCKED
from po3bt.sim.backtest import BET_DTYPES

PAGE = str(Path(__file__).resolve().parents[2] / "app" / "finder_page.py")
APP = str(Path(PAGE).parent / "streamlit_app.py")
SAVE_LOCKED = (
    "Saving is locked until the holdout is revealed — a preset has no date range, so it could "
    "run on the holdout."
)
RUN_NAME = "20260101-000000-abc123"


@pytest.fixture(scope="module")
def finished(tmp_path_factory):
    root = tmp_path_factory.mktemp("page")
    spec = build_finder_cache(root / "cache", edge="momentum", seed=0)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("PO3BT_RUNLOG", str(root / "runs.jsonl"))  # the configurations it tried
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
        "--workers", str(max(1, (os.cpu_count() or 2) - 1)),
    ]  # fmt: skip
    assert re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}", run_dir.name)
    spec = json.loads((run_dir / "spec.json").read_text())
    assert spec["asset"] == "btc" and spec["budget"] == 300 and spec["profile"] == "balanced"
    assert spec["holdout_frac"] == pytest.approx(0.2)


def test_the_workers_input_reaches_the_job(env, monkeypatch):
    started = []

    def fake_start_job(kind, argv, jobs_dir, lock=None):
        started.append(list(argv))
        return job_state()

    monkeypatch.setattr("po3bt.jobs.start_job", fake_start_job)
    at = open_page()
    workers = at.number_input(key="f_workers")
    assert (workers.min, workers.max, workers.value) == (
        1, os.cpu_count() or 2, max(1, (os.cpu_count() or 2) - 1),
    )  # fmt: skip

    workers.set_value(1).run()
    at.button(key="f_start_button").click().run()

    assert not at.exception
    ((argv,),) = [(a,) for a in started]
    assert argv[argv.index("--workers") + 1] == "1"


def test_start_says_so_when_the_market_is_already_searching(env, monkeypatch):
    def busy(*args, **kwargs):
        raise JobBusy("finder-btc-5m")

    monkeypatch.setattr("po3bt.jobs.start_job", busy)
    at = open_page()

    at.button(key="f_start_button").click().run()

    assert not at.exception
    assert "A finder run of this market is already running." in texts(at.warning)
    assert not list((env / "runs" / "search").glob("*"))


@pytest.mark.parametrize("kind", ["sync", "trades"])
def test_start_refuses_while_a_sync_of_the_market_runs(env, monkeypatch, kind):
    started = []
    monkeypatch.setattr("po3bt.jobs.start_job", lambda *args, **kwargs: started.append(args))
    job = job_state(kind, lock=f"{kind}-btc-5m", pid=os.getpid())
    (env / "jobs" / f"{job.id}.json").write_text(json.dumps(asdict(job)))
    at = open_page()

    at.button(key="f_start_button").click().run()

    assert not at.exception
    assert started == []
    assert any("A sync of this market is running" in text for text in texts(at.warning))
    assert not list((env / "runs" / "search").glob("*"))

    at.selectbox(key="f_duration").select("15m").run()
    at.button(key="f_start_button").click().run()

    assert len(started) == 1


def test_the_regime_explains_itself_and_names_the_effective_start(env):
    at = open_page()
    at.date_input(key="f_start").set_value(date(2026, 1, 1))
    at.date_input(key="f_end").set_value(date(2026, 10, 1))
    at.run()

    assert "TWAP rule" in at.selectbox(key="f_regime").help
    assert "5m markets from 2026-08-14" in at.selectbox(key="f_regime").help
    assert (
        "The search starts on 2026-08-14 UTC: Regime current skips the 5m windows before the "
        "TWAP rule." in texts(at.caption)
    )

    at.selectbox(key="f_regime").select("all").run()

    assert "The search starts on 2026-01-01 UTC." in texts(at.caption)

    at.selectbox(key="f_regime").select("current").run()
    at.date_input(key="f_end").set_value(date(2026, 8, 1)).run()

    assert "The range has no data in the current regime." in texts(at.caption)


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
    assert "Passed pre-holdout checks — reveal the holdout to confirm." in texts(at.warning)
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
    revealed = report_of(with_run)
    assert revealed["holdout"] is not None
    assert revealed["verdict"]["status"] == "tradeable"
    note = (
        f"Holdout: {revealed['holdout']['n']:,} bets, "
        f"edge {revealed['holdout']['edge'] * 100:+.2f} pp."
    )
    assert note in texts(at.caption)
    md = (with_run / "runs" / "search" / RUN_NAME / "report.md").read_text(encoding="utf-8")
    assert note in md.split("## Profile")[0]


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
    report = report_of(with_run)
    row = report["recommendation_row"]
    pending = at.session_state["pending_settings"]
    assert pending["asset"] == "btc"
    assert pending["signal"] == row["settings"]["signal"]
    assert pending["price_cap"] == float(row["filter"].split("|")[1])
    spec = FinderSpec.from_json(json.dumps(report["spec"]))
    assert at.session_state["pending_origin"] == {
        "run": RUN_NAME,
        "holdout_start": holdout_start(spec),
        "revealed": False,
        "n_configs": report["scored"]["configs"],
        "n_filters": 20,
    }


def open_app_on_the_run(with_run, finished, monkeypatch) -> AppTest:
    monkeypatch.setenv("PO3BT_CACHE", str(finished / "cache"))
    monkeypatch.setenv("PO3BT_REPORTS", str(with_run / "reports"))
    shutil.copy(finished / "runs.jsonl", with_run / "runs.jsonl")  # the finder's own tries
    monkeypatch.setenv("PO3BT_RUNLOG", str(with_run / "runs.jsonl"))
    at = AppTest.from_file(APP, default_timeout=120).run()
    at.switch_page("finder_page.py").run()
    assert not at.exception
    return at


def run_the_backtest(at: AppTest) -> AppTest:
    at.sidebar.checkbox(key="allow_partial").set_value(True)
    at.sidebar.button(key="run").click().run()
    assert not at.exception
    return at


def test_open_in_backtester_warns_that_the_holdout_column_is_in_sample_for_the_search(
    with_run, finished, monkeypatch
):
    report = report_of(with_run)
    at = open_app_on_the_run(with_run, finished, monkeypatch)

    at.button(key="f_open").click().run()
    at.switch_page("backtest_page.py").run()  # where st.switch_page took the browser
    run_the_backtest(at)

    assert "PO3 Polymarket backtest" in [title.value for title in at.title]
    edge = holdout_start(FinderSpec.from_json(json.dumps(report["spec"])))
    since = pd.Timestamp(edge, unit="s", tz="UTC").strftime("%Y-%m-%d %H:%M UTC")
    note = (
        "Selected by the strategy finder on this range: the Holdout column here is in-sample "
        f"for that search (the finder scored {report['scored']['configs']} configurations × "
        f"20 filters). The finder's own holdout from {since} is locked."
    )
    assert note in texts(at.warning)
    assert any(metric.label.startswith("Holdout ") for metric in at.metric)
    tried = next(t for t in texts(at.info) if t.startswith("configurations tried"))
    assert int(tried.rsplit(" ", 1)[1]) >= report["scored"]["configs"]

    at.sidebar.number_input(key="premium").set_value(0.02).run()

    assert note not in texts(at.warning)
    assert "finder_origin" not in at.session_state
    at.sidebar.number_input(key="premium").set_value(0.01).run()
    assert note not in texts(at.warning)  # the marker is gone for good once the settings moved


def test_backtest_page_locks_save_as_preset_for_an_unrevealed_finder_pick(
    with_run, finished, monkeypatch
):
    at = open_app_on_the_run(with_run, finished, monkeypatch)

    at.button(key="f_open").click().run()
    at.switch_page("backtest_page.py").run()

    assert at.sidebar.button(key="save_preset").disabled
    assert SAVE_LOCKED in [caption.value for caption in at.sidebar.caption]
    at.sidebar.number_input(key="premium").set_value(0.02).run()  # no longer the finder's pick
    assert not at.sidebar.button(key="save_preset").disabled


def test_open_in_backtester_ends_the_range_before_the_holdout_until_it_is_revealed(
    with_run, monkeypatch
):
    monkeypatch.setattr("streamlit.switch_page", lambda page: None)
    spec = FinderSpec.from_json(json.dumps(report_of(with_run)["spec"]))
    at = open_page()
    assert any("holdout stays locked" in text for text in texts(at.caption))

    at.button(key="f_open").click().run()

    locked = at.session_state["pending_settings"]["end_ts"]
    assert locked <= holdout_start(spec) and locked % 86_400 == 0
    at.checkbox(key="f_confirm_reveal").check().run()
    at.button(key="f_reveal").click().run()

    at.button(key="f_open").click().run()

    assert at.session_state["pending_settings"]["end_ts"] == spec.end_ts


def reveal(at: AppTest) -> AppTest:
    at.checkbox(key="f_confirm_reveal").check().run()
    at.button(key="f_reveal").click().run()
    assert not at.exception
    return at


def test_save_as_preset_is_locked_until_the_holdout_is_revealed(with_run):
    at = open_page()

    assert at.button(key="f_save_preset").disabled
    assert SAVE_LOCKED in texts(at.caption)

    reveal(at)
    at.text_input(key="f_preset_name").set_value("Found it")
    at.button(key="f_save_preset").click().run()

    assert not at.button(key="f_save_preset").disabled
    assert SAVE_LOCKED not in texts(at.caption)
    saved, _ = list_presets(with_run / "strategies")
    assert [(p.name, p.source) for p in saved] == [("Found it", "finder")]


def test_save_as_preset_hands_over_nothing_about_the_holdout_range(with_run):
    at = reveal(open_page())
    at.text_input(key="f_preset_name").set_value("Found it")

    at.button(key="f_save_preset").click().run()

    saved, _ = list_presets(with_run / "strategies")
    assert "end_ts" not in saved[0].settings


def test_the_finder_holdout_slider_matches_the_backtest_slider(env):
    at = open_page()

    slider = at.slider(key="f_holdout")

    assert (slider.min, slider.max, slider.step) == (10, 50, 5)


def test_a_start_job_error_shows_it_and_removes_the_empty_run(env, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("po3bt.jobs.start_job", broken)
    at = open_page()

    at.button(key="f_start_button").click().run()

    assert not at.exception
    assert any("disk full" in text for text in texts(at.error))
    assert not list((env / "runs" / "search").glob("*"))


def test_the_leaderboard_selection_is_keyed_by_run(with_run):
    shutil.copytree(
        with_run / "runs" / "search" / RUN_NAME, with_run / "runs" / "search" / "20260202-000000-def456"
    )

    at = open_page()

    keys = {element.key for element in at.dataframe}
    assert f"f_leaderboard_{at.selectbox(key='f_run').value}" in keys


def test_save_as_preset_writes_a_finder_preset(with_run):
    at = reveal(open_page())
    at.text_input(key="f_preset_name").set_value("Found it")

    at.button(key="f_save_preset").click().run()

    assert not at.exception
    saved, _ = list_presets(with_run / "strategies")
    assert [(p.name, p.source) for p in saved] == [("Found it", "finder")]


def test_save_as_preset_shows_a_slug_collision(with_run):
    at = reveal(open_page())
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
    edge = holdout_start(FinderSpec.from_json(json.dumps(report_of(with_run)["spec"])))
    assert all(int(slug.rsplit("-", 1)[1]) < edge for slug in slugs)
    assert slugs[0].startswith("btc-updown-5m-")


def test_rerun_with_real_trades_shows_a_backtest_error(with_run, monkeypatch):
    def broken(settings, cache_dir):
        raise ValueError("no trades cache")

    monkeypatch.setattr("po3bt.sim.backtest.run_backtest", broken)
    at = open_page()

    at.button(key="f_rerun_trades").click().run()

    assert not at.exception
    assert any("no trades cache" in text for text in texts(at.error))


def test_rerun_with_real_trades_shows_pre_holdout_tiles_only_before_the_reveal(
    with_run, monkeypatch
):
    calls = []

    class Result:
        bets = pd.DataFrame({name: pd.Series(dtype=dtype) for name, dtype in BET_DTYPES.items()})
        counts = {"no_trades": 3}

    def fake_run_backtest(settings, cache_dir):
        calls.append(settings)
        return Result()

    monkeypatch.setattr("po3bt.sim.backtest.run_backtest", fake_run_backtest)
    at = open_page()

    at.button(key="f_rerun_trades").click().run()

    assert not at.exception
    assert [s.fill for s in calls] == ["trades"]
    spec = FinderSpec.from_json(json.dumps(report_of(with_run)["spec"]))
    assert calls[0].end_ts <= holdout_start(spec)
    assert any("3 windows had no synced trades" in text for text in texts(at.caption))
    labels = [metric.label for metric in at.metric]
    assert any(label.startswith("Pre-holdout (real trades)") for label in labels)
    assert not any(label.startswith("Holdout (real trades)") for label in labels)


def test_real_trades_tiles_belong_to_their_run(with_run, monkeypatch):
    other = "20260202-000000-def456"
    shutil.copytree(with_run / "runs" / "search" / RUN_NAME, with_run / "runs" / "search" / other)

    class Result:
        bets = pd.DataFrame({name: pd.Series(dtype=dtype) for name, dtype in BET_DTYPES.items()})
        counts = {"no_trades": 0}

    monkeypatch.setattr("po3bt.sim.backtest.run_backtest", lambda s, cache_dir: Result())
    at = open_page()
    at.selectbox(key="f_run").select(RUN_NAME).run()
    at.button(key="f_rerun_trades").click().run()
    assert any("real trades)" in metric.label for metric in at.metric)

    at.selectbox(key="f_run").select(other).run()

    assert not any("real trades)" in metric.label for metric in at.metric)


def test_start_writes_the_chosen_profile_into_the_spec_file(env, monkeypatch):
    started = []

    def fake_start_job(kind, argv, jobs_dir, lock=None):
        started.append(list(argv))
        return job_state()

    monkeypatch.setattr("po3bt.jobs.start_job", fake_start_job)
    at = open_page()
    at.selectbox(key="f_profile").select("aggressive").run()

    at.button(key="f_start_button").click().run()

    assert not at.exception
    ((argv,),) = [(a,) for a in started]
    spec = json.loads(Path(argv[argv.index("--spec") + 1]).read_text())
    assert spec["profile"] == "aggressive"


def test_the_profile_select_offers_every_profile_and_defaults_to_balanced(env):
    at = open_page()

    assert at.selectbox(key="f_profile").options == ["conservative", "balanced", "aggressive"]
    assert at.selectbox(key="f_profile").value == "balanced"


def test_a_report_offers_its_markdown_as_a_download(with_run):
    at = open_page()

    path = with_run / "runs" / "search" / RUN_NAME / "report.md"
    assert not at.exception
    assert path.exists()
    assert any(f"Report: {path}" in text for text in texts(at.caption))
    assert [b.proto.label for b in at.get("download_button")] == ["Download report"]


def test_acting_on_describes_the_settings_handed_over_before_the_reveal(with_run):
    report = report_of(with_run)
    spec = FinderSpec.from_json(json.dumps(report["spec"]))
    edge = holdout_start(spec)
    locked_end = pd.Timestamp(edge - edge % 86_400, unit="s", tz="UTC").strftime("%Y-%m-%d")
    full_end = pd.Timestamp(spec.end_ts, unit="s", tz="UTC").strftime("%Y-%m-%d")
    at = open_page()

    acting = next(text for text in texts(at.caption) if text.startswith("Acting on:"))

    assert f"to {locked_end} UTC" in acting
    assert f"to {full_end} UTC" not in acting
    at.checkbox(key="f_confirm_reveal").check().run()
    at.button(key="f_reveal").click().run()
    acting = next(text for text in texts(at.caption) if text.startswith("Acting on:"))
    assert f"to {full_end} UTC" in acting


def test_a_report_without_its_markdown_shows_no_download(with_run):
    (with_run / "runs" / "search" / RUN_NAME / "report.md").unlink()

    at = open_page()

    assert not at.exception
    assert not at.get("download_button")
    assert not any(text.startswith("Report: ") for text in texts(at.caption))
