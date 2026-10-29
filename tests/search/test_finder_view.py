import json
import shutil
from pathlib import Path

import pandas as pd
import pytest
from fixtures.finder_cache import build_finder_cache

from po3bt.search import report as report_module
from po3bt.search import view
from po3bt.search.job import run_finder
from po3bt.search.space import FILTERS
from po3bt.search.spec import FinderSpec, holdout_start


@pytest.fixture(scope="module")
def finder_report(tmp_path_factory):
    root = tmp_path_factory.mktemp("view")
    spec = build_finder_cache(root / "cache", edge="momentum", seed=0)
    return run_finder(spec, root / "cache", root / "run", root / "runs")


def test_leaderboard_frame_has_the_documented_columns(finder_report):
    frame = view.leaderboard_frame(finder_report)

    assert list(frame.columns) == [
        "Strategy", "Bets", "Win rate", "Break-even", "Edge (pp)", "PnL", "ROI",
        "p (boot)", "p (Holm)", "Folds +", "Edge +1¢ (pp)", "Eligible", "Recommended", "key",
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


def test_strategy_settings_applies_the_rows_filter(finder_report):
    row = finder_report["leaderboard"][0]
    session, cap = row["filter"].split("|")

    s = view.strategy_settings(row)

    assert s.price_cap == float(cap)
    expected = {f.id: f for f in FILTERS}[row["filter"]].sessions
    assert s.sessions == expected


def test_strategy_settings_maps_no_none_to_the_three_sessions(finder_report):
    row = {**finder_report["leaderboard"][0], "filter": "no-none|0.55"}

    s = view.strategy_settings(row)

    assert s.sessions == frozenset({"Asia", "London", "NY"})
    assert s.price_cap == 0.55


def test_recommended_slugs_split_at_the_holdout(finder_report):
    edge = holdout_start(FinderSpec.from_json(json.dumps(finder_report["spec"])))

    before = view.recommended_slugs(finder_report, holdout=False)
    after = view.recommended_slugs(finder_report, holdout=True)

    assert before and after
    assert not set(before) & set(after)
    assert all(int(slug.rsplit("-", 1)[1]) < edge for slug in before)
    assert all(int(slug.rsplit("-", 1)[1]) >= edge for slug in after)


def test_handover_settings_ends_before_the_holdout_until_it_is_revealed(finder_report):
    spec = FinderSpec.from_json(json.dumps(finder_report["spec"]))
    row = view.recommendation_row(finder_report)

    locked = view.handover_settings(finder_report, row)
    revealed = view.handover_settings({**finder_report, "holdout": {"n": 1}}, row)

    assert locked.end_ts <= holdout_start(spec) and locked.end_ts % 86_400 == 0
    assert revealed.end_ts == spec.end_ts


def test_selected_row_ignores_a_selection_beyond_the_table(finder_report):
    rows = finder_report["leaderboard"]

    assert view.selected_row(finder_report, [2]) == rows[2]
    assert view.selected_row(finder_report, [len(rows)]) == view.recommendation_row(finder_report)
    assert view.selected_row(finder_report, [-1]) == view.recommendation_row(finder_report)
    assert view.selected_row(finder_report, []) == view.recommendation_row(finder_report)


def test_default_runs_root_follows_the_env(monkeypatch, tmp_path):
    monkeypatch.setenv("PO3BT_RUNS", str(tmp_path))

    assert view.default_runs_root() == tmp_path


def test_finder_origin_carries_the_run_the_holdout_and_what_was_scored(finder_report):
    spec = FinderSpec.from_json(json.dumps(finder_report["spec"]))
    without_scored = {key: value for key, value in finder_report.items() if key != "scored"}

    origin = view.finder_origin(finder_report, "20260101-000000-abc123")

    assert origin == {
        "run": "20260101-000000-abc123",
        "holdout_start": holdout_start(spec),
        "revealed": False,
        "n_configs": finder_report["scored"]["configs"],
        "n_filters": len(FILTERS),
    }
    assert view.finder_origin(without_scored, "r") == {**origin, "run": "r"}
    assert view.finder_origin({**finder_report, "holdout": {"n": 1}}, "r")["revealed"]


def test_finder_origin_note_says_which_column_is_in_sample_for_the_search():
    origin = {
        "run": "r", "holdout_start": 1_738_000_000, "revealed": False,
        "n_configs": 300, "n_filters": 20,
    }  # fmt: skip

    assert view.finder_origin_note(origin) == (
        "Selected by the strategy finder on this range: the Holdout column here is in-sample "
        "for that search (the finder scored 300 configurations × 20 filters). The finder's own "
        "holdout from 2025-01-27 17:46 UTC is locked."
    )
    assert view.finder_origin_note({**origin, "revealed": True}) == (
        "Selected by the strategy finder on this range: the In-sample column here is in-sample "
        "for that search (the finder scored 300 configurations × 20 filters). The finder's own "
        "holdout from 2025-01-27 17:46 UTC is revealed."
    )
    assert "from 2025-01-27 UTC" in view.finder_origin_note({**origin, "holdout_start": 1_737_936_000})


def test_leaderboard_frame_marks_the_eligible_rows_and_the_recommendation(finder_report):
    frame = view.leaderboard_frame(finder_report)
    spec = FinderSpec.from_json(json.dumps(finder_report["spec"]))
    need = spec.min_bets_per_fold * len(finder_report["folds"])  # balanced: factor 1

    assert list(frame["Eligible"]) == [row["n"] >= need for row in finder_report["leaderboard"]]
    assert list(frame["Recommended"]) == [
        row["key"] == finder_report["recommendation"] for row in finder_report["leaderboard"]
    ]
    assert frame["Recommended"].sum() == 1
    old = {
        **finder_report,
        "leaderboard": [
            {k: v for k, v in row.items() if k not in ("eligible", "recommended")}
            for row in finder_report["leaderboard"]
        ],
    }
    pd.testing.assert_frame_equal(view.leaderboard_frame(old), frame)
