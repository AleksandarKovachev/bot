import copy
import json
from datetime import datetime, timezone

import pandas as pd
import pytest

from po3bt.search.evaluate import recommend, walk_forward
from po3bt.search.report import (
    LEADERBOARD_SIZE,
    REVEALS_ENV,
    build_report,
    count_reveals,
    default_reveals_path,
    reveal_holdout,
    verdict,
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


def _report(cands, by_hash, folds=FOLDS):
    wf = walk_forward(cands, folds, SPEC.min_bets_per_fold)
    rec = recommend(cands, len(folds), SPEC.min_bets_per_fold)
    return build_report(SPEC, by_hash, cands, folds, wf, rec)


def _handmade(**changes) -> dict:
    row = {"key": "h|all|0.99", "folds_positive": 5, "folds_total": 6, "edge_plus_1c": 0.01}
    report = {
        "recommendation": "h|all|0.99",
        "leaderboard": [row],
        "walk_forward": {
            "summary": {"n": 300, "edge": 0.05, "p_boot": 0.01, "pnl": 10.0},
            "picks": [[0, 1, "h|all|0.99", "d"]],
        },
        "baselines": [],
    }
    for name, value in changes.items():
        section, _, field = name.partition("__")
        if field:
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
        ({"recommendation": None}, None, "no candidate had enough bets"),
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

    assert result["status"] == "no_edge"
    assert message in result["failed"]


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


def test_build_report_stability_is_share_of_picks_with_the_recommended_hash():
    strong, _, by_hash, cands = _strong_world()
    other = _settings(signal="mid", stake=7.0)
    by_hash[other.settings_hash()] = other
    # strong in weeks 0-4 only; the other one is better from week 5 on
    cands[_key(strong)] = _weeks(range(8), 40, 5)
    cands[_key(other)] = _weeks(range(8), 40, 5, entry=0.45)

    report = _report(cands, by_hash)

    recommended = report["recommendation"].split("|")[0]
    picks = report["walk_forward"]["picks"]
    expected = sum(p[2].split("|")[0] == recommended for p in picks) / len(picks)
    assert report["walk_forward"]["stability"] == pytest.approx(expected)
    assert 0 < len(picks) == 6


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


def test_build_report_without_enough_bets_has_no_recommendation():
    strong, _, by_hash, _ = _strong_world()
    cands = {_key(strong): _weeks(range(8), 1, 5)}

    report = _report(cands, by_hash)

    assert report["recommendation"] is None
    assert report["verdict"] == {"status": "no_edge", "failed": ["no candidate had enough bets"]}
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
    assert {"start_ts", "end_ts", "timestamp"} <= set(lines[0])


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
