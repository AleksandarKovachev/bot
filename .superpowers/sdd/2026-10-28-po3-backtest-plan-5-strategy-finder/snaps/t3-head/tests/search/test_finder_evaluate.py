import math
from datetime import datetime, timezone

import pandas as pd
import pytest

from po3bt.search.evaluate import (
    Z_ONE_SIDED_95,
    WalkForward,
    apply_filter,
    candidates,
    fold_pnls,
    holm,
    make_folds,
    recommend,
    score,
    walk_forward,
)
from po3bt.search.space import FILTERS, Filter

DAY = 86_400
MONDAY = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp())
WEEK = 7 * DAY


def _bets(rows):
    """rows: (start_ts, won, entry, session)"""
    return pd.DataFrame(
        {
            "start_ts": [r[0] for r in rows],
            "session": [r[3] if len(r) > 3 else "NY" for r in rows],
            "entry": [r[2] if len(r) > 2 else 0.5 for r in rows],
            "fee_ps": [0.0] * len(rows),
            "won": [bool(r[1]) for r in rows],
            "pnl": [0.5 if r[1] else -0.5 for r in rows],
        }
    ).astype({"start_ts": "int64"})


def _per_fold(wins_per_fold, n=10, start=MONDAY):
    rows = []
    for k, wins in enumerate(wins_per_fold):
        for j in range(n if wins is not None else 0):
            rows.append((start + k * WEEK + j * 60, j < wins))
    return _bets(rows)


def _weekly_folds(count=5):
    return [(MONDAY + k * WEEK, MONDAY + (k + 1) * WEEK) for k in range(count)]


def test_apply_filter_keeps_sessions_and_cap():
    bets = _bets(
        [(1, 1, 0.50, "Asia"), (2, 1, 0.58, "Asia"), (3, 1, 0.50, "NY"), (4, 1, 0.50, "none")]
    )

    asia = apply_filter(bets, Filter("x", frozenset({"Asia"}), 0.55))
    everything = apply_filter(bets, Filter("y", None, 0.99))

    assert asia["start_ts"].tolist() == [1]
    assert everything["start_ts"].tolist() == [1, 2, 3, 4]


def test_candidates_keys_and_pre_holdout_only():
    bets = _bets([(1, 1), (5, 1), (10, 1)])

    cands = candidates({"h1": bets}, 6, FILTERS[:2])

    assert list(cands) == [f"h1|{FILTERS[0].id}", f"h1|{FILTERS[1].id}"]
    assert cands[f"h1|{FILTERS[0].id}"]["start_ts"].tolist() == [1, 5]


def test_score_empty_is_minus_infinity():
    assert score(_bets([])) == -math.inf


def test_score_matches_wilson_formula():
    bets = _bets([(i, i < 60, 0.5) for i in range(100)])
    z, n, p = Z_ONE_SIDED_95, 100, 0.6
    wilson = (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (
        1 + z * z / n
    )

    assert score(bets) == pytest.approx(wilson - 0.5)


def test_make_folds_weeks_for_short_range():
    folds = make_folds(MONDAY, MONDAY + 30 * DAY)

    assert len(folds) == 5
    assert folds[0] == (MONDAY, MONDAY + WEEK)
    assert folds[-1] == (MONDAY + 4 * WEEK, MONDAY + 30 * DAY)


def test_make_folds_months_for_long_range():
    start = int(datetime(2024, 1, 10, tzinfo=timezone.utc).timestamp())
    stop = start + 200 * DAY

    folds = make_folds(start, stop)

    feb1 = int(datetime(2024, 2, 1, tzinfo=timezone.utc).timestamp())
    assert folds[0] == (start, feb1)
    assert folds[1][0] == feb1
    assert folds[-1][1] == stop
    assert len(folds) == 7  # Jan..Jul


def test_make_folds_weeks_start_on_monday_and_clip():
    start = MONDAY + 3 * DAY + 100  # a Thursday

    folds = make_folds(start, MONDAY + 15 * DAY)

    assert folds[0] == (start, MONDAY + WEEK)
    assert folds[1] == (MONDAY + WEEK, MONDAY + 2 * WEEK)
    assert folds[2] == (MONDAY + 2 * WEEK, MONDAY + 15 * DAY)


def test_make_folds_drops_empty_fold():
    assert make_folds(MONDAY, MONDAY + WEEK) == [(MONDAY, MONDAY + WEEK)]


def test_walk_forward_picks_best_on_unseen_training_data():
    a = _per_fold([8, 8, 0, 0, 0])
    b = _per_fold([6, 6, 10, 10, 10])
    folds = _weekly_folds()

    result = walk_forward({"A": a, "B": b}, folds, 1)

    assert isinstance(result, WalkForward)
    assert result.picks == [
        (folds[2][0], folds[2][1], "A"),
        (folds[3][0], folds[3][1], "B"),
        (folds[4][0], folds[4][1], "B"),
    ]
    expected = pd.concat(
        [
            a[(a.start_ts >= folds[2][0]) & (a.start_ts < folds[2][1])],
            b[(b.start_ts >= folds[3][0]) & (b.start_ts < folds[4][1])],
        ]
    )
    assert result.oos_bets["start_ts"].tolist() == expected["start_ts"].tolist()
    assert result.oos_bets["pnl"].sum() == pytest.approx(expected["pnl"].sum())


def test_walk_forward_never_picks_candidate_below_minimum():
    good = _per_fold([6, 6, 6, 6, 6])
    thin = _bets([(MONDAY + k * WEEK, True) for k in range(5)])

    result = walk_forward({"good": good, "thin": thin}, _weekly_folds(), 5)

    assert [key for _, _, key in result.picks] == ["good"] * 3


def test_walk_forward_all_ineligible_gives_none_and_empty():
    result = walk_forward({"A": _per_fold([5] * 5)}, _weekly_folds(), 100)

    assert [key for _, _, key in result.picks] == [None, None, None]
    assert len(result.oos_bets) == 0


def test_walk_forward_tie_prefers_smaller_key():
    same = _per_fold([5] * 5)

    result = walk_forward({"b": same, "a": same.copy()}, _weekly_folds(), 1)

    assert [key for _, _, key in result.picks] == ["a"] * 3


def test_walk_forward_needs_three_folds():
    with pytest.raises(ValueError, match="need at least 3 folds before the holdout, got 2"):
        walk_forward({"A": _per_fold([5, 5])}, _weekly_folds(2), 1)


def test_recommend_requires_minimum_bets_across_folds():
    good = _per_fold([6] * 5)
    thin = _bets([(MONDAY + k * WEEK, True) for k in range(5)])

    assert recommend({"good": good, "thin": thin}, 5, 5) == "good"
    assert recommend({"thin": thin}, 5, 5) is None


def test_recommend_tie_prefers_higher_pnl_then_smaller_key():
    base = _per_fold([5] * 5)

    assert recommend({"b": base, "a": base.copy()}, 5, 1) == "a"


def test_fold_pnls_sums_half_open_and_zero_when_empty():
    bets = _bets([(10, True), (19, False), (20, True)])

    assert fold_pnls(bets, [(0, 20), (20, 30), (30, 40)]) == [0.0, 0.5, 0.0]


def test_holm_step_down():
    assert holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])


def test_holm_caps_at_one_and_keeps_nan():
    result = holm([0.9, float("nan"), 0.5])

    assert result[0] == pytest.approx(1.0)
    assert math.isnan(result[1])
    assert result[2] == pytest.approx(1.0)
