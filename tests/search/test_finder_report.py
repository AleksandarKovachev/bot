import copy
import dataclasses
import json
import re
from datetime import datetime, timezone

import pandas as pd
import pytest

from po3bt.search.evaluate import WalkForward, recommend, score, walk_forward
from po3bt.search.report import (
    LEADERBOARD_SIZE,
    NO_ELIGIBLE,
    REVEALS_ENV,
    build_report,
    count_reveals,
    default_reveals_path,
    holdout_note,
    reveal_holdout,
    verdict,
    verdict_banner,
    write_finder_markdown,
)
from po3bt.search.spec import FinderError, FinderSpec, holdout_start
from po3bt.settings import BacktestSettings

DAY = 86_400
WEEK = 7 * DAY
MONDAY = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp())
SPEC = FinderSpec(
    asset="btc",
    duration="5m",
    start_ts=MONDAY,
    end_ts=MONDAY + 10 * WEEK,
    regime="all",
    min_bets_per_fold=5,
)
FOLDS = [(MONDAY + k * WEEK, MONDAY + (k + 1) * WEEK) for k in range(8)]


def _settings(**overrides) -> BacktestSettings:
    return BacktestSettings(
        asset="btc", duration="5m", start_ts=MONDAY, end_ts=MONDAY + 10 * WEEK, **overrides
    )


def _bets(rows) -> pd.DataFrame:
    """rows: (start_ts, won, entry)"""
    return pd.DataFrame(
        {
            "start_ts": pd.Series([r[0] for r in rows], dtype="int64"),
            "session": ["NY"] * len(rows),
            "entry": [r[2] for r in rows],
            "fee_ps": [0.0] * len(rows),
            "fee_rate": [0.0] * len(rows),
            "fee_exponent": [1.0] * len(rows),
            "stake": [1.0] * len(rows),
            "won": [bool(r[1]) for r in rows],
            "pnl": [0.5 if r[1] else -0.5 for r in rows],
        }
    )


def _weeks(weeks, per_week, win_every, entry=0.5) -> pd.DataFrame:
    """per_week bets a week over several days, losing every win_every-th."""
    rows = []
    for week in weeks:
        for j in range(per_week):
            ts = MONDAY + week * WEEK + (j % 7) * DAY + j * 10
            rows.append((ts, j % win_every != 0, entry))
    return _bets(rows)


def _key(settings: BacktestSettings, filter_id: str = "all|0.99") -> str:
    return f"{settings.settings_hash()}|{filter_id}"


def _strong_world():
    strong = _settings(signal="mid")
    baseline = _settings(signal="baseline", baseline="up", baseline_n=1)
    cands = {
        _key(strong): _weeks(range(8), 40, 5),
        _key(baseline): _weeks(range(8), 40, 2),
    }
    by_hash = {strong.settings_hash(): strong, baseline.settings_hash(): baseline}
    return strong, baseline, by_hash, cands


def _baselines_of(cands):
    return {key: bets for key, bets in cands.items() if key.endswith("|all|0.99")}


def _report(cands, by_hash, folds=FOLDS):
    wf = walk_forward(cands, folds, SPEC.min_bets_per_fold)
    rec = recommend(cands, len(folds), SPEC.min_bets_per_fold)
    return build_report(SPEC, by_hash, cands, folds, wf, rec, _baselines_of(cands))


def _handmade(**changes) -> dict:
    row = {"key": "h|all|0.99", "folds_positive": 5, "folds_total": 6, "edge_plus_1c": 0.01}
    report = {
        "recommendation": "h|all|0.99",
        "leaderboard": [row],
        "walk_forward": {
            "summary": {"n": 300, "edge": 0.05, "p_boot": 0.01, "pnl": 10.0},
            "picks": [[0, 1, "h|all|0.99", "d"]],
        },
        "baselines": [{"key": "b|all|0.99", "description": "BL", "oos": {"pnl": 1.0}}],
    }
    for name, value in changes.items():
        section, _, field = name.partition("__")
        if section == "picks":
            report["walk_forward"]["picks"] = value
        elif field:
            target = report["leaderboard"][0] if section == "row" else report["walk_forward"][section]
            target[field] = value
        else:
            report[section] = value
    return report


def test_verdict_clean_report_is_pre_holdout_pass():
    assert verdict(_handmade(), None) == {"status": "pre_holdout_pass", "failed": []}


def test_verdict_clean_report_with_good_holdout_is_tradeable():
    assert verdict(_handmade(), {"edge": 0.02}) == {"status": "tradeable", "failed": []}


@pytest.mark.parametrize(
    ("changes", "holdout", "message"),
    [
        ({"recommendation": None}, None, NO_ELIGIBLE),
        ({"summary__edge": 0.0}, None, "walk-forward OOS edge ≤ 0"),
        ({"summary__p_boot": 0.05}, None, "walk-forward p_boot ≥ 0.05"),
        ({"summary__n": 199}, None, "fewer than 200 walk-forward bets"),
        ({"row__edge_plus_1c": 0.0}, None, "edge at +1¢ ≤ 0"),
        ({"row__folds_positive": 3}, None, "positive in fewer than 60% of folds"),
        ({}, {"edge": 0.0}, "holdout edge ≤ 0"),
        ({}, {"edge": None}, "holdout edge ≤ 0"),
    ],
)
def test_verdict_each_failure_gives_no_edge_with_its_message(changes, holdout, message):
    result = verdict(_handmade(**changes), holdout)

    assert result == {"status": "no_edge", "failed": [message]}


@pytest.mark.parametrize("bad", [float("nan"), None])
@pytest.mark.parametrize(
    ("changes", "holdout", "message"),
    [
        ({"summary__edge": 1}, None, "walk-forward OOS edge ≤ 0"),
        ({"summary__p_boot": 1}, None, "walk-forward p_boot ≥ 0.05"),
        ({"summary__n": 1}, None, "fewer than 200 walk-forward bets"),
        ({"row__edge_plus_1c": 1}, None, "edge at +1¢ ≤ 0"),
        ({"row__folds_positive": 1}, None, "positive in fewer than 60% of folds"),
        ({}, {"edge": 1}, "holdout edge ≤ 0"),
    ],
)
def test_verdict_nan_or_missing_numbers_never_pass(changes, holdout, message, bad):
    changes = {name: bad for name in changes}
    holdout = None if holdout is None else {"edge": bad}

    result = verdict(_handmade(**changes), holdout)

    assert result == {"status": "no_edge", "failed": [message]}


def test_verdict_without_baselines_fails():
    result = verdict(_handmade(baselines=[]), None)

    assert result == {"status": "no_edge", "failed": ["no baselines to compare against"]}


def test_verdict_baseline_picked_in_only_some_folds_still_counts():
    picks = [[0, 1, "b|NY|0.55", "d"], [1, 2, "h|all|0.99", "d"], [2, 3, "h|all|0.99", "d"]]
    baselines = [{"key": "b|all|0.99", "description": "BL", "oos": {"pnl": 999.0}}]

    result = verdict(_handmade(picks=picks, baselines=baselines), None)

    assert result == {"status": "no_edge", "failed": ["a baseline beat the walk-forward: BL"]}


def test_verdict_baseline_picked_in_every_fold_is_exempt_whatever_the_filter():
    picks = [[0, 1, "b|NY|0.55", "d"], [1, 2, "b|all|0.99", "d"], [2, 3, None, None]]
    baselines = [{"key": "b|all|0.99", "description": "BL", "oos": {"pnl": 999.0}}]
    report = _handmade(picks=picks, baselines=baselines, recommendation="b|NY|0.55")
    report["leaderboard"][0]["key"] = "b|NY|0.55"

    assert verdict(report, None)["failed"] == []


def test_verdict_baseline_picked_in_every_fold_counts_when_another_is_recommended():
    picks = [[0, 1, "b|all|0.99", "d"], [1, 2, "b|all|0.99", "d"]]
    baselines = [{"key": "b|all|0.99", "description": "BL", "oos": {"pnl": 999.0}}]

    result = verdict(_handmade(picks=picks, baselines=baselines), None)

    assert result == {"status": "no_edge", "failed": ["a baseline beat the walk-forward: BL"]}


def test_verdict_all_picks_none_exempts_no_baseline():
    picks = [[0, 1, None, None], [1, 2, None, None]]

    result = verdict(_handmade(picks=picks, summary__pnl=0.5), None)

    assert "a baseline beat the walk-forward: BL" in result["failed"]


def test_verdict_missing_walk_forward_pnl_counts_as_beaten():
    result = verdict(_handmade(summary__pnl=None), None)

    assert "a baseline beat the walk-forward: BL" in result["failed"]


def test_verdict_zero_folds_fails_without_dividing():
    result = verdict(_handmade(row__folds_total=0, row__folds_positive=0), None)

    assert result == {
        "status": "no_edge",
        "failed": ["positive in fewer than 60% of folds"],
    }


def test_verdict_reads_the_recommendation_row_when_it_is_not_on_the_leaderboard():
    report = _handmade()
    report["recommendation_row"] = report["leaderboard"][0]
    report["leaderboard"] = []

    assert verdict(report, None) == {"status": "pre_holdout_pass", "failed": []}


def test_verdict_exactly_sixty_percent_of_folds_passes():
    result = verdict(_handmade(row__folds_positive=3, row__folds_total=5), None)

    assert result["status"] == "pre_holdout_pass"


def test_verdict_baseline_with_greater_or_equal_pnl_beats_the_walk_forward():
    baselines = [{"key": "b|all|0.99", "description": "BL", "oos": {"pnl": 10.0}}]

    result = verdict(_handmade(baselines=baselines), None)

    assert result == {"status": "no_edge", "failed": ["a baseline beat the walk-forward: BL"]}


def test_verdict_baseline_with_lower_pnl_does_not_beat():
    baselines = [{"key": "b|all|0.99", "description": "BL", "oos": {"pnl": 9.99}}]

    assert verdict(_handmade(baselines=baselines), None)["failed"] == []


def test_verdict_picked_baseline_is_not_a_beating_baseline():
    baselines = [{"key": "h|all|0.99", "description": "BL", "oos": {"pnl": 99.0}}]

    assert verdict(_handmade(baselines=baselines), None)["failed"] == []


def test_build_report_is_json_dumpable_and_has_the_documented_shape():
    _, baseline, by_hash, cands = _strong_world()

    report = _report(cands, by_hash)

    restored = json.loads(json.dumps(report, allow_nan=False))
    assert restored["spec"]["asset"] == "btc"
    assert restored["folds"] == [[lo, hi] for lo, hi in FOLDS]
    assert restored["holdout"] is None
    assert restored["verdict"] == {"status": "pre_holdout_pass", "failed": []}
    assert restored["recommendation"] == _key(_settings(signal="mid"))
    assert [b["key"] for b in restored["baselines"]] == [_key(baseline)]
    assert restored["baselines"][0]["oos"]["n"] == 6 * 40


def test_build_report_leaderboard_row_fields():
    _, _, by_hash, cands = _strong_world()

    top = _report(cands, by_hash)["leaderboard"][0]

    assert top["key"] == _key(_settings(signal="mid"))
    assert top["filter"] == "all|0.99"
    assert top["description"].endswith(" · all|0.99")
    assert top["settings"]["signal"] == "mid"
    assert top["n"] == 320
    assert top["win_rate"] == pytest.approx(0.8)
    assert top["edge"] == pytest.approx(0.3)
    assert top["folds_positive"] == top["folds_total"] == 8
    assert top["edge_plus_1c"] == pytest.approx(0.29)


def test_build_report_caps_leaderboard_orders_by_score_and_holm_is_not_smaller():
    by_hash, cands = {}, {}
    for i in range(30):
        settings = _settings(signal="mid", stake=float(i + 1))
        by_hash[settings.settings_hash()] = settings
        cands[_key(settings)] = _weeks(range(8), 20, 3 + i % 4)

    report = _report(cands, by_hash)

    rows = report["leaderboard"]
    assert len(rows) == LEADERBOARD_SIZE
    scores = [r["score"] for r in rows]
    assert scores == sorted(scores, reverse=True)
    assert all(r["p_holm"] >= r["p_value"] for r in rows)
    assert any(r["p_holm"] > r["p_value"] for r in rows)


def _weekly_wins(wins_per_week, per_week=40) -> pd.DataFrame:
    rows = []
    for week, wins in enumerate(wins_per_week):
        for j in range(per_week):
            rows.append((MONDAY + week * WEEK + (j % 7) * DAY + j * 10, j < wins, 0.5))
    return _bets(rows)


def test_build_report_stability_compares_hashes_not_keys():
    first = _settings(signal="mid")
    second = _settings(signal="mid", stake=7.0)
    by_hash = {first.settings_hash(): first, second.settings_hash(): second}
    # picks for folds 2..7: second x4 (strong early, then fading), first|all x1, first|NY x1
    cands = {
        _key(second): _weekly_wins([40, 40, 40, 40, 0, 0, 0, 0]),
        _key(first, "all|0.99"): _weekly_wins([28] * 8),
        _key(first, "NY|0.99"): _weekly_wins([20, 20, 20, 20, 40, 40, 40, 40]),
    }

    report = _report(cands, by_hash)

    picked = [p[2] for p in report["walk_forward"]["picks"]]
    assert picked == [
        _key(second), _key(second), _key(second), _key(second),
        _key(first, "all|0.99"), _key(first, "NY|0.99"),
    ]  # fmt: skip
    assert report["recommendation"] == _key(first, "NY|0.99")
    assert report["walk_forward"]["stability"] == pytest.approx(2 / 6)


def test_build_report_equity_is_cumulative_oos_pnl_in_time_order():
    _, _, by_hash, cands = _strong_world()

    equity = _report(cands, by_hash)["walk_forward"]["equity"]

    assert len(equity) == 240
    assert [e[0] for e in equity] == sorted(e[0] for e in equity)
    assert equity[-1][1] == pytest.approx(240 * 0.8 * 0.5 - 240 * 0.2 * 0.5)


def test_build_report_baseline_that_was_picked_does_not_beat_the_walk_forward():
    baseline = _settings(signal="baseline", baseline="up", baseline_n=1)
    by_hash = {baseline.settings_hash(): baseline}
    cands = {_key(baseline): _weeks(range(8), 40, 5)}

    report = _report(cands, by_hash)

    assert report["baselines"][0]["oos"]["pnl"] == report["walk_forward"]["summary"]["pnl"]
    assert report["verdict"] == {"status": "pre_holdout_pass", "failed": []}


def test_build_report_unpicked_baseline_with_more_pnl_gives_no_edge():
    strong, baseline, by_hash, cands = _strong_world()
    rows = []
    for week in range(8):
        for j in range(400):
            rows.append((MONDAY + week * WEEK + (j % 7) * DAY + j, j % 20 < 11, 0.5))
    cands[_key(baseline)] = _bets(rows)

    report = _report(cands, by_hash)

    assert report["recommendation"] == _key(strong)
    assert report["verdict"]["status"] == "no_edge"
    assert report["verdict"]["failed"] == [f"a baseline beat the walk-forward: {report['baselines'][0]['description']}"]


def _in_session(bets: pd.DataFrame, session: str) -> pd.DataFrame:
    return bets.assign(session=session)


def _like_for_like_world(baseline_ny: pd.DataFrame, baseline_asia: pd.DataFrame):
    strong = _settings(signal="mid")
    baseline = _settings(signal="baseline", baseline="up", baseline_n=1)
    cands = {
        _key(strong, "NY|0.99"): _in_session(_weeks(range(8), 40, 5), "NY"),
        _key(baseline): pd.concat(
            [_in_session(baseline_ny, "NY"), _in_session(baseline_asia, "Asia")],
            ignore_index=True,
        ),
    }
    by_hash = {strong.settings_hash(): strong, baseline.settings_hash(): baseline}
    return strong, baseline, by_hash, cands


def test_build_report_baseline_is_compared_on_the_picked_filter_not_unfiltered():
    # unfiltered the baseline earns more than the walk-forward, but only on Asia windows
    ny = _weeks(range(8), 40, 2)
    asia = _weeks(range(8), 2000, 2)
    asia["won"] = [j % 20 < 11 for j in range(len(asia))]
    asia["pnl"] = [0.5 if w else -0.5 for w in asia["won"]]
    strong, baseline, by_hash, cands = _like_for_like_world(ny, asia)

    report = _report(cands, by_hash)

    assert report["recommendation"] == _key(strong, "NY|0.99")
    assert cands[_key(baseline)]["pnl"][cands[_key(baseline)]["start_ts"] >= FOLDS[2][0]].sum() > (
        report["walk_forward"]["summary"]["pnl"]
    )
    assert report["baselines"][0]["oos"]["n"] == 6 * 40
    assert report["verdict"]["status"] == "pre_holdout_pass"


def test_build_report_baseline_that_beats_on_the_picked_filter_fails():
    ny = _bets(
        [(MONDAY + w * WEEK + (j % 7) * DAY + j, j % 20 < 11, 0.5) for w in range(8) for j in range(400)]
    )
    strong, baseline, by_hash, cands = _like_for_like_world(ny, _weeks([], 0, 2))

    report = _report(cands, by_hash)

    assert report["recommendation"] == _key(strong, "NY|0.99")
    assert report["verdict"]["failed"] == [
        f"a baseline beat the walk-forward: {report['baselines'][0]['description']}"
    ]


def test_build_report_baseline_counts_only_the_folds_with_a_pick():
    strong, baseline, by_hash, cands = _like_for_like_world(_weeks(range(8), 40, 2), _weeks([], 0, 2))
    wf = walk_forward(cands, FOLDS, SPEC.min_bets_per_fold)
    lo, hi, _ = wf.picks[2]
    picks = [*wf.picks[:2], (lo, hi, None), *wf.picks[3:]]
    rec = recommend(cands, len(FOLDS), SPEC.min_bets_per_fold)

    report = build_report(
        SPEC, by_hash, cands, FOLDS, WalkForward(picks, wf.oos_bets), rec, _baselines_of(cands)
    )

    assert report["baselines"][0]["oos"]["n"] == (len(picks) - 1) * 40


def test_build_report_ties_on_score_break_by_pnl_then_key():
    low, high = _settings(signal="mid"), _settings(signal="mid", stake=7.0)
    by_hash = {x.settings_hash(): x for x in (low, high)}
    frame = _weeks(range(8), 20, 5)
    rich = frame.assign(pnl=frame["pnl"] * 2)
    # the richer candidate has the later key, so a plain key tie-break would put it second
    first, second = sorted([_key(low), _key(high)])
    cands = {first: frame, second: rich}

    rows = _report(cands, by_hash)["leaderboard"]

    assert [r["key"] for r in rows] == [second, first]


def test_build_report_rejects_candidates_with_holdout_bets():
    strong, _, by_hash, cands = _strong_world()
    leak = _bets([(holdout_start(SPEC), True, 0.5)])
    cands[_key(strong)] = pd.concat([cands[_key(strong)], leak])

    with pytest.raises(ValueError, match="holdout"):
        _report(cands, by_hash)


def test_build_report_keeps_the_recommendation_row_when_it_ranks_below_the_leaderboard():
    by_hash, cands = {}, {}
    for i in range(30):
        settings = _settings(signal="mid", stake=float(i + 1))
        by_hash[settings.settings_hash()] = settings
        cands[_key(settings)] = _weeks(range(8), 20, 3 + i % 4)
    wf = walk_forward(cands, FOLDS, SPEC.min_bets_per_fold)
    last = max(cands, key=lambda k: (-score(cands[k]), -cands[k]["pnl"].sum(), k))

    report = build_report(SPEC, by_hash, cands, FOLDS, wf, last, _baselines_of(cands))

    assert last not in [r["key"] for r in report["leaderboard"]]
    assert report["recommendation_row"]["key"] == last


def test_build_report_with_no_candidates_has_empty_equity():
    report = build_report(SPEC, {}, {}, FOLDS, walk_forward({}, FOLDS, 5), None, {})

    assert report["walk_forward"]["equity"] == []
    assert report["verdict"]["status"] == "no_edge"
    json.dumps(report, allow_nan=False)


def test_build_report_without_enough_bets_has_no_recommendation():
    strong, _, by_hash, _ = _strong_world()
    cands = {_key(strong): _weeks(range(8), 1, 5)}

    report = _report(cands, by_hash)

    assert report["recommendation"] is None
    assert report["verdict"] == {"status": "no_edge", "failed": [NO_ELIGIBLE]}
    json.dumps(report, allow_nan=False)


def _run_dir(tmp_path, report):
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True)
    (run_dir / "report.json").write_text(json.dumps(report))
    return run_dir


def _holdout_world(tmp_path, holdout_win_every=5, extra_pre_holdout=None):
    strong, _, by_hash, cands = _strong_world()
    report = _report(cands, by_hash)
    bets_dir = tmp_path / "bets"
    bets_dir.mkdir(parents=True)
    start = holdout_start(SPEC)
    rows = [(start + j * 60, j % holdout_win_every != 0, 0.5) for j in range(50)]
    bets = pd.concat([_weeks(range(8), 40, 5), _bets(rows)] + (
        [extra_pre_holdout] if extra_pre_holdout is not None else []
    ))
    bets.to_parquet(bets_dir / f"{strong.settings_hash()}.parquet", index=False)
    return report, _run_dir(tmp_path, report), bets_dir


def test_reveal_holdout_summarises_only_holdout_bets_and_sets_verdict(tmp_path):
    report, run_dir, bets_dir = _holdout_world(tmp_path)

    result = reveal_holdout(run_dir, bets_dir, tmp_path / "reveals.jsonl")

    assert result["summary"]["n"] == 50
    assert result["summary"]["edge"] == pytest.approx(0.3)
    stored = json.loads((run_dir / "report.json").read_text())
    assert stored["holdout"]["n"] == 50
    assert stored["verdict"] == {"status": "tradeable", "failed": []}
    assert not list(run_dir.glob("*.tmp"))


def test_reveal_holdout_ignores_pre_holdout_bets(tmp_path):
    extreme = _bets([(holdout_start(SPEC) - 1, False, 0.5)])
    extreme["pnl"] = -1e9
    _, run_a, bets_a = _holdout_world(tmp_path / "a")
    _, run_b, bets_b = _holdout_world(tmp_path / "b", extra_pre_holdout=extreme)

    a = reveal_holdout(run_a, bets_a, tmp_path / "ra.jsonl")
    b = reveal_holdout(run_b, bets_b, tmp_path / "rb.jsonl")

    assert a["summary"] == b["summary"]


def test_reveal_holdout_losing_holdout_gives_no_edge(tmp_path):
    _, run_dir, bets_dir = _holdout_world(tmp_path, holdout_win_every=1)

    reveal_holdout(run_dir, bets_dir, tmp_path / "reveals.jsonl")

    stored = json.loads((run_dir / "report.json").read_text())
    assert stored["verdict"]["status"] == "no_edge"
    assert "holdout edge ≤ 0" in stored["verdict"]["failed"]


def test_reveal_holdout_counts_reveals_and_logs_them(tmp_path):
    _, run_dir, bets_dir = _holdout_world(tmp_path)
    reveals = tmp_path / "logs" / "reveals.jsonl"

    first = reveal_holdout(run_dir, bets_dir, reveals)
    second = reveal_holdout(run_dir, bets_dir, reveals)

    assert (first["reveals"], second["reveals"]) == (1, 2)
    lines = [json.loads(line) for line in reveals.read_text().splitlines()]
    assert lines[0]["kind"] == "holdout_reveal"
    assert lines[0]["asset"] == "btc"
    assert lines[0]["duration"] == "5m"
    assert lines[0]["key"] == _key(_settings(signal="mid"))
    assert set(lines[0]) == {"kind", "asset", "duration", "start_ts", "end_ts", "key", "timestamp"}
    assert (lines[0]["start_ts"], lines[0]["end_ts"]) == (SPEC.start_ts, SPEC.end_ts)


def test_reveal_holdout_leaves_the_report_alone_when_the_log_cannot_be_written(tmp_path):
    _, run_dir, bets_dir = _holdout_world(tmp_path)
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a directory")
    before = (run_dir / "report.json").read_text()

    with pytest.raises(OSError):
        reveal_holdout(run_dir, bets_dir, blocker / "reveals.jsonl")

    assert (run_dir / "report.json").read_text() == before


def test_reveal_holdout_without_recommendation_raises(tmp_path):
    strong, _, by_hash, _ = _strong_world()
    report = _report({_key(strong): _weeks(range(8), 1, 5)}, by_hash)
    run_dir = _run_dir(tmp_path, report)

    with pytest.raises(FinderError, match="nothing to reveal: no recommendation"):
        reveal_holdout(run_dir, tmp_path, tmp_path / "reveals.jsonl")

    assert not (tmp_path / "reveals.jsonl").exists()


def test_count_reveals_matches_asset_duration_and_overlapping_range(tmp_path):
    path = tmp_path / "reveals.jsonl"
    base = {"kind": "holdout_reveal", "key": "k", "timestamp": "t"}
    entries = [
        {**base, "asset": "btc", "duration": "5m", "start_ts": 100, "end_ts": 200},
        {**base, "asset": "eth", "duration": "5m", "start_ts": 100, "end_ts": 200},
        {**base, "asset": "btc", "duration": "15m", "start_ts": 100, "end_ts": 200},
        {**base, "asset": "btc", "duration": "5m", "start_ts": 200, "end_ts": 300},
        {**base, "asset": "btc", "duration": "5m", "start_ts": 150, "end_ts": 250},
    ]
    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n\nnot json\n")

    assert count_reveals(path, "btc", "5m", 100, 200) == 2
    assert count_reveals(tmp_path / "missing.jsonl", "btc", "5m", 100, 200) == 0


def test_default_reveals_path_uses_the_environment_variable(monkeypatch, tmp_path):
    monkeypatch.setenv(REVEALS_ENV, str(tmp_path / "x.jsonl"))
    assert default_reveals_path() == tmp_path / "x.jsonl"

    monkeypatch.delenv(REVEALS_ENV)
    assert default_reveals_path().parts[-2:] == ("runs", "reveals.jsonl")


def test_verdict_does_not_mutate_the_report():
    report = _handmade()
    before = copy.deepcopy(report)

    verdict(report, {"edge": 1.0})

    assert report == before


# ---- profiles


def _profile_report(profile, cands, by_hash, baseline_cands=None, folds=FOLDS):
    spec = dataclasses.replace(SPEC, profile=profile)
    wf = walk_forward(cands, folds, spec.min_bets_per_fold, profile)
    rec = recommend(cands, len(folds), spec.min_bets_per_fold, profile)
    if baseline_cands is None:
        baseline_cands = _baselines_of(cands)
    return build_report(spec, by_hash, cands, folds, wf, rec, baseline_cands)


def test_build_report_names_the_profile():
    _, _, by_hash, cands = _strong_world()

    assert _report(cands, by_hash)["profile"] == "balanced"
    assert _profile_report("aggressive", cands, by_hash)["profile"] == "aggressive"


def test_aggressive_with_every_candidate_below_the_bound_is_no_edge_not_a_pick():
    losing = _settings(signal="mid")
    by_hash = {losing.settings_hash(): losing}
    cands = {_key(losing): _weeks(range(8), 40, 2)}  # wins half the time at 0.5: below break-even
    cands[_key(losing)]["won"] = [i % 5 == 0 for i in range(len(cands[_key(losing)]))]

    report = _profile_report("aggressive", cands, by_hash)

    assert report["recommendation"] is None
    assert [pick[2] for pick in report["walk_forward"]["picks"]] == [None] * 6
    assert report["leaderboard"] == []
    assert report["verdict"] == {"status": "no_edge", "failed": [NO_ELIGIBLE]}
    json.dumps(report, allow_nan=False)


def test_conservative_run_still_has_its_baselines_on_all_099():
    strong = _settings(signal="mid")
    baseline = _settings(signal="baseline", baseline="up", baseline_n=1)
    by_hash = {strong.settings_hash(): strong, baseline.settings_hash(): baseline}
    cands = {_key(strong, "NY|0.55"): _weeks(range(8), 40, 5)}
    baseline_cands = {_key(baseline): _weeks(range(8), 40, 2)}

    report = _profile_report("conservative", cands, by_hash, baseline_cands)

    assert report["recommendation"] == _key(strong, "NY|0.55")
    assert [b["key"] for b in report["baselines"]] == [_key(baseline)]
    assert report["baselines"][0]["pre"]["n"] == 8 * 40
    assert report["baselines"][0]["oos"]["n"] == 6 * 40
    assert report["verdict"]["status"] == "pre_holdout_pass"


def test_conservative_baseline_that_beats_the_walk_forward_on_the_same_filter_fails():
    strong = _settings(signal="mid")
    baseline = _settings(signal="baseline", baseline="up", baseline_n=1)
    by_hash = {strong.settings_hash(): strong, baseline.settings_hash(): baseline}
    cands = {_key(strong, "NY|0.55"): _weeks(range(8), 40, 5)}
    rows = [
        (MONDAY + w * WEEK + (j % 7) * DAY + j, j % 20 < 11, 0.5)
        for w in range(8)
        for j in range(400)
    ]
    baseline_cands = {_key(baseline): _bets(rows)}

    report = _profile_report("conservative", cands, by_hash, baseline_cands)

    assert report["verdict"]["failed"] == [
        f"a baseline beat the walk-forward: {report['baselines'][0]['description']}"
    ]


def test_build_report_rejects_baseline_candidates_with_holdout_bets():
    strong, baseline, by_hash, cands = _strong_world()
    late = {_key(baseline): _bets([(holdout_start(SPEC), True, 0.5)])}

    with pytest.raises(ValueError, match="holdout"):
        _profile_report("balanced", cands, by_hash, late)


def test_every_profile_filter_id_is_known_to_the_baseline_comparison():
    from po3bt.search.space import FILTERS_BY_ID, filters_for
    from po3bt.search.spec import PROFILES

    assert all(f.id in FILTERS_BY_ID for p in PROFILES for f in filters_for(p))


# ---- report.md

HEADINGS = [
    "## Verdict",
    "## Profile",
    "## Walk-forward",
    "## Picks",
    "## Leaderboard (top 25)",
    "## Baselines",
    "## Holdout",
]


def _headings(text):
    return [line for line in text.splitlines() if line.startswith("## ")]


def test_verdict_banner_texts():
    assert verdict_banner({"status": "tradeable", "failed": []}) == (
        "success",
        "Tradeable candidate: passed walk-forward, baselines, +1¢, fold and holdout checks.",
    )
    assert verdict_banner({"status": "pre_holdout_pass", "failed": []}) == (
        "warning",
        "Passed pre-holdout checks — reveal the holdout to confirm.",
    )
    assert verdict_banner({"status": "no_edge", "failed": ["a", "b"]}) == (
        "error",
        "No proven edge: a; b",
    )


def test_finder_markdown_has_the_sections_in_order_and_the_verdict_text(tmp_path):
    _, _, by_hash, cands = _strong_world()
    report = _report(cands, by_hash)

    path = write_finder_markdown(tmp_path, report)

    text = path.read_text(encoding="utf-8")
    assert path == tmp_path / "report.md"
    assert _headings(text) == HEADINGS
    assert "Passed pre-holdout checks — reveal the holdout to confirm." in text
    assert "Not revealed yet." in text
    assert (
        "`balanced`. Selects on the Wilson lower bound at z = 1.645; searches price caps "
        "0.99, 0.60, 0.55, 0.52. The verdict checks are the same for every profile."
    ) in text
    assert "Baseline: Always Up" in text
    assert not list(tmp_path.glob("*.tmp"))


def test_finder_markdown_keeps_pipes_in_filter_ids_inside_their_cells(tmp_path):
    _, _, by_hash, cands = _strong_world()

    text = write_finder_markdown(tmp_path, _report(cands, by_hash)).read_text(encoding="utf-8")

    row = next(line for line in text.splitlines() if line.startswith("| 1 |"))
    assert "all\\|0.99" in row
    assert len(re.split(r"(?<!\\)\|", row)) == 13  # eleven columns between the outer pipes


def test_finder_markdown_for_no_edge_lists_the_failures(tmp_path):
    report = _report({}, {}, FOLDS)

    text = write_finder_markdown(tmp_path, report).read_text(encoding="utf-8")

    assert _headings(text) == HEADINGS
    assert f"No proven edge: {NO_ELIGIBLE}" in text


def test_finder_markdown_goes_into_a_run_dir_with_spaces(tmp_path):
    _, _, by_hash, cands = _strong_world()
    run_dir = tmp_path / "my runs" / "run one"

    path = write_finder_markdown(run_dir, _report(cands, by_hash))

    assert path == run_dir / "report.md"
    assert path.exists()


def test_reveal_holdout_rewrites_the_markdown(tmp_path):
    report, run_dir, bets_dir = _holdout_world(tmp_path / "with space")
    write_finder_markdown(run_dir, report)
    before = (run_dir / "report.md").read_text(encoding="utf-8")

    reveal_holdout(run_dir, bets_dir, tmp_path / "reveals.jsonl")

    after = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "Passed pre-holdout checks" in before
    assert "Not revealed yet." in before
    tradeable = verdict_banner({"status": "tradeable", "failed": []})[1]
    assert tradeable in after
    assert "Not revealed yet." not in after
    assert _headings(after) == HEADINGS


def test_aggressive_p_holm_is_corrected_over_the_same_family_as_balanced():
    strong, _, by_hash, cands = _strong_world()
    losing = _settings(signal="smt")
    by_hash[losing.settings_hash()] = losing
    for name in ("NY|0.99", "NY|0.60"):
        bets = _weeks(range(8), 40, 2)
        bets["won"] = [i % 5 == 0 for i in range(len(bets))]
        cands[_key(losing, name)] = bets

    balanced = _profile_report("balanced", cands, by_hash)
    aggressive = _profile_report("aggressive", cands, by_hash)

    shared = {r["key"]: r["p_holm"] for r in aggressive["leaderboard"]}
    other = {r["key"]: r["p_holm"] for r in balanced["leaderboard"]}
    assert _key(strong) in shared
    assert len(aggressive["leaderboard"]) < len(balanced["leaderboard"])
    assert shared and all(other[key] == p for key, p in shared.items())


def test_baselines_take_each_fold_on_that_folds_own_pick_filter():
    from po3bt.search.report import _baselines

    baseline = _settings(signal="baseline", baseline="up", baseline_n=1)
    by_hash = {baseline.settings_hash(): baseline}
    rows = []
    for week in range(8):
        start = MONDAY + week * WEEK
        rows += [(start + 1, True, 0.50, "Asia"), (start + 2, True, 0.58, "NY")]
        rows += [(start + 3, False, 0.50, "NY")]
    bets = _bets([row[:3] for row in rows]).assign(session=[row[3] for row in rows])
    # even folds pick on Asia windows at any price, odd folds on NY windows up to 0.55
    picks = [
        (lo, hi, "s|Asia|0.99" if k % 2 == 0 else "s|NY|0.55")
        for k, (lo, hi) in enumerate(FOLDS[2:], start=2)
    ]

    (row,) = _baselines(by_hash, {_key(baseline): bets}, WalkForward(picks, bets.iloc[0:0]))

    # Asia folds 2, 4, 6 keep their winning Asia bet; NY folds 3, 5, 7 their losing 0.50 bet.
    # The first pick's filter everywhere would give 6 wins, the last one's 6 losses.
    assert (row["oos"]["n"], row["oos"]["wins"], row["oos"]["pnl"]) == (6, 3, 0.0)
    assert row["pre"]["n"] == 24


def test_rows_describe_the_filtered_strategy_with_the_specs_holdout():
    spec = dataclasses.replace(SPEC, holdout_frac=0.3)
    strong = _settings(signal="mid", holdout_frac=0.2)
    baseline = _settings(signal="baseline", baseline="up", baseline_n=1, holdout_frac=0.2)
    bets = _weeks(range(7), 40, 5)
    cands = {_key(strong, "NY|0.55"): bets, _key(baseline): _weeks(range(7), 40, 2)}
    by_hash = {strong.settings_hash(): strong, baseline.settings_hash(): baseline}
    folds = FOLDS[:6]
    wf = walk_forward(cands, folds, spec.min_bets_per_fold)
    rec = recommend(cands, len(folds), spec.min_bets_per_fold)

    report = build_report(spec, by_hash, cands, folds, wf, rec, _baselines_of(cands))

    row = next(row for row in report["leaderboard"] if row["key"] == _key(strong, "NY|0.55"))
    assert "price cap 0.55" in row["description"]
    assert "filters: sessions NY" in row["description"]
    assert row["description"].endswith(" · NY|0.55")
    assert "holdout 30%" in row["description"]
    assert row["settings"]["holdout_frac"] == 0.3
    assert row["settings"]["price_cap"] == 0.99  # the configuration; the filter is its own field


def test_rows_say_whether_they_are_eligible_and_recommended(tmp_path):
    strong, baseline, by_hash, cands = _strong_world()
    few = _settings(signal="mid", stake=3.0)
    cands = {**cands, _key(few): _weeks(range(8), 2, 5)}  # 16 bets: under 5 x 8 = 40
    by_hash = {**by_hash, few.settings_hash(): few}

    report = _report(cands, by_hash)

    rows = {row["key"]: row for row in report["leaderboard"]}
    assert rows[_key(strong)]["eligible"] and rows[_key(strong)]["recommended"]
    assert rows[_key(baseline)]["eligible"] and not rows[_key(baseline)]["recommended"]
    if _key(few) in rows:
        assert not rows[_key(few)]["eligible"]
    assert report["recommendation_row"]["recommended"]
    text = write_finder_markdown(tmp_path, report).read_text(encoding="utf-8")
    assert "| folds + | eligible | recommended |" in text
    assert sum(line.endswith("| yes | yes |") for line in text.splitlines()) == 1


def test_holdout_note_only_beside_a_tradeable_verdict():
    tradeable = {"verdict": {"status": "tradeable"}, "holdout": {"n": 1234, "edge": 0.0312}}

    assert holdout_note(tradeable) == "Holdout: 1,234 bets, edge +3.12 pp."
    assert holdout_note({**tradeable, "verdict": {"status": "no_edge"}}) is None
    assert holdout_note({"verdict": {"status": "pre_holdout_pass"}, "holdout": None}) is None
