import json
import shutil
from pathlib import Path

import pytest
from fixtures.finder_cache import build_finder_cache

from po3bt.search import report as report_module
from po3bt.search import view
from po3bt.search.job import run_finder


@pytest.fixture(scope="module")
def finder_report(tmp_path_factory):
    root = tmp_path_factory.mktemp("view")
    spec = build_finder_cache(root / "cache", edge="momentum", seed=0)
    return run_finder(spec, root / "cache", root / "run", root / "runs")


def test_leaderboard_frame_has_the_documented_columns(finder_report):
    frame = view.leaderboard_frame(finder_report)

    assert list(frame.columns) == [
        "Strategy", "Bets", "Win rate", "Break-even", "Edge (pp)", "PnL", "ROI",
        "p (boot)", "p (Holm)", "Folds +", "Edge +1¢ (pp)", "key",
    ]  # fmt: skip
    assert len(frame) == len(finder_report["leaderboard"])
    first = finder_report["leaderboard"][0]
    assert frame.loc[0, "key"] == first["key"]
    assert frame.loc[0, "Edge (pp)"] == pytest.approx(first["edge"] * 100)
    assert frame.loc[0, "Folds +"] == f"{first['folds_positive']}/{first['folds_total']}"


def test_leaderboard_frame_of_an_empty_leaderboard_has_the_columns():
    frame = view.leaderboard_frame({"leaderboard": []})

    assert frame.empty
    assert "key" in frame.columns


def test_baselines_frame_labels_the_pre_and_oos_columns(finder_report):
    frame = view.baselines_frame(finder_report)

    assert list(frame.columns) == [
        "Baseline", "Pre-holdout (all, cap 0.99)", "OOS (on the picks' filters)"
    ]
    assert len(frame) == len(finder_report["baselines"])


def test_picks_frame_lists_every_fold(finder_report):
    frame = view.picks_frame(finder_report)

    assert len(frame) == len(finder_report["walk_forward"]["picks"])
    assert list(frame.columns) == ["From (UTC)", "To (UTC)", "Pick"]


def test_picks_frame_marks_a_fold_without_a_pick():
    report = {"walk_forward": {"picks": [[0, 86_400, None, None]]}}

    assert view.picks_frame(report).loc[0, "Pick"] == "no pick"


def test_verdict_banner_is_the_report_modules():
    assert view.verdict_banner is report_module.verdict_banner
    assert view.verdict_banner({"status": "pre_holdout_pass", "failed": []}) == (
        "warning",
        "Passed pre-holdout checks — reveal the holdout to confirm.",
    )


def test_walk_forward_figure_plots_the_oos_equity(finder_report):
    figure = view.walk_forward_figure(finder_report)

    equity = finder_report["walk_forward"]["equity"]
    assert list(figure.data[0].y) == [point[1] for point in equity]


def test_summary_tiles_of_handles_missing_numbers():
    tiles = dict(view.summary_tiles_of({"n": 0, "win_rate": None, "pnl": 0.0}))

    assert tiles["n"] == "0"
    assert tiles["win rate"] == "n/a"
    assert tiles["PnL"] == "$0.00"
    assert view.summary_tiles_of(None) == []


def test_list_runs_skips_the_cache_and_sorts_newest_first(tmp_path):
    search = tmp_path / "search"
    for name in ("20260101-000000-aaaaaa", "20260301-000000-bbbbbb", "cache"):
        (search / name).mkdir(parents=True)
    (search / "stray.txt").write_text("x")

    runs = view.list_runs(tmp_path)

    assert [run.name for run in runs] == ["20260301-000000-bbbbbb", "20260101-000000-aaaaaa"]


def test_list_runs_without_a_search_folder_is_empty(tmp_path):
    assert view.list_runs(tmp_path) == []


def test_reveal_notes():
    assert "revealed 1 time on this range or an overlapping one" in view.reveal_note(1)
    assert "revealed 3 times on this range or an overlapping one" in view.reveal_note(3)
    assert view.unclean_note(1) is None
    assert view.unclean_note(2) == "revealed 2 times — no longer clean"
