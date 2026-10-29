import math
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from po3bt.search.evaluate import (
    Z_AGGRESSIVE,
    Candidates,
    Z_ONE_SIDED_95,
    Z_ONE_SIDED_99,
    WalkForward,
    apply_filter,
    baseline_candidates,
    candidates,
    fold_pnls,
    holm,
    make_folds,
    min_bets_factor,
    recommend,
    score,
    walk_forward,
)
from po3bt.search.space import FILTERS, Filter, filters_for
from po3bt.search.spec import PROFILES
from po3bt.settings import BacktestSettings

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
            "pnl": [r[4] if len(r) > 4 else (0.5 if r[1] else -0.5) for r in rows],
        }
    ).astype({"start_ts": "int64"})


def _per_fold(wins_per_fold, n=10, start=MONDAY, shift=0):
    rows = []
    for k, wins in enumerate(wins_per_fold):
        for j in range(n if wins is not None else 0):
            rows.append((start + k * WEEK + j * 60 + shift, j < wins))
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
    b = _per_fold([6, 6, 10, 10, 10], shift=1)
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
        ],
        ignore_index=True,
    )
    pd.testing.assert_frame_equal(result.oos_bets, expected)


def test_walk_forward_never_picks_candidate_below_minimum():
    good = _per_fold([6, 6, 6, 6, 6])
    thin = _bets([(MONDAY + k * WEEK, True) for k in range(5)])

    result = walk_forward({"good": good, "thin": thin}, _weekly_folds(), 5)

    assert [key for _, _, key in result.picks] == ["good"] * 3


def test_walk_forward_all_ineligible_gives_none_and_empty():
    result = walk_forward({"A": _per_fold([5] * 5)}, _weekly_folds(), 100)

    assert [key for _, _, key in result.picks] == [None, None, None]
    assert len(result.oos_bets) == 0
    assert list(result.oos_bets.columns) == list(_per_fold([5]).columns)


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


def test_make_folds_threshold_is_months_at_183_days_and_weeks_below():
    at = make_folds(MONDAY, MONDAY + 183 * DAY)
    below = make_folds(MONDAY, MONDAY + 183 * DAY - 1)

    assert len(at) == 7
    assert at[1][0] == int(datetime(2024, 2, 1, tzinfo=timezone.utc).timestamp())
    assert len(below) == 27
    assert below[1][0] == MONDAY + WEEK


def _spread_candidate(win_pnl, loss_pnl, entries, per_fold=10):
    rows = []
    for k in range(5):
        for j in range(per_fold):
            won = j < 5
            rows.append(
                (MONDAY + k * WEEK + j * 60, won, entries[j % 2], "NY", win_pnl if won else loss_pnl)
            )
    return _bets(rows)


def test_walk_forward_tie_on_score_prefers_higher_pnl_over_smaller_key():
    low = _spread_candidate(0.5, -0.5, (0.5, 0.5))
    high = _spread_candidate(1.0, -0.5, (0.25, 0.75))

    result = walk_forward({"a": low, "z": high}, _weekly_folds(), 1)

    assert score(low) == score(high)
    assert [key for _, _, key in result.picks] == ["z"] * 3


def test_recommend_tie_on_score_prefers_higher_pnl_over_smaller_key():
    low = _spread_candidate(0.5, -0.5, (0.5, 0.5))
    high = _spread_candidate(1.0, -0.5, (0.25, 0.75))

    assert recommend({"a": low, "z": high}, 5, 1) == "z"


def test_walk_forward_bet_at_fold_start_is_not_training_data():
    folds = _weekly_folds()
    a = _per_fold([8, 8, 0, 0, 0])
    b = _per_fold([6, 6, 0, 0, 0])
    decisive = _bets([(folds[2][0], True)] * 100)
    b = pd.concat([b, decisive], ignore_index=True)

    result = walk_forward({"A": a, "B": b}, folds, 1)

    assert result.picks[0] == (folds[2][0], folds[2][1], "A")


def test_walk_forward_eligibility_is_inclusive_of_exactly_min_times_fold_bets():
    folds = _weekly_folds()
    exact = _bets([(MONDAY + k * WEEK + j, True) for k in range(2) for j in range(3)])
    short = _bets([(MONDAY + k * WEEK + j, True) for k in range(2) for j in range(3)][:5])

    result = walk_forward({"exact": exact, "short": short}, folds, 3)
    only_short = walk_forward({"short": short}, folds, 3)

    assert [key for _, _, key in result.picks] == ["exact", None, None]
    assert [key for _, _, key in only_short.picks] == [None, None, None]


def test_holm_nan_does_not_count_towards_m():
    result = holm([0.01, float("nan"), 0.02])

    assert result[0] == pytest.approx(0.02)
    assert math.isnan(result[1])
    assert result[2] == pytest.approx(0.02)


def _random_candidates(rng, count, rows, weeks):
    cands = {}
    for c in range(count):
        ts = np.sort(rng.integers(MONDAY - 3 * DAY, MONDAY + weeks * WEEK + 3 * DAY, rows))
        entry = rng.choice([0.4, 0.5, 0.55, 0.6], rows)
        won = rng.random(rows) < rng.uniform(0.4, 0.6)
        cands[f"c{c:03d}"] = pd.DataFrame(
            {
                "start_ts": ts.astype("int64"),
                "session": "NY",
                "entry": entry,
                "fee_ps": 0.01,
                "won": won,
                "pnl": np.where(won, 1 - entry, -entry),
            }
        )
    return cands


def _reference_walk_forward(cands, folds, min_bets, profile="balanced"):
    picks, parts = [], []
    for i in range(2, len(folds)):
        lo, hi = folds[i]
        best = None
        for key, bets in cands.items():
            train = bets[bets["start_ts"] < lo]
            if len(train) < min_bets * min_bets_factor(profile) * i or len(train) == 0:
                continue
            if score(train, profile) == -math.inf:
                continue
            rank = (-score(train, profile), -float(train["pnl"].sum()), key)
            if best is None or rank < best[0]:
                best = (rank, key)
        key = None if best is None else best[1]
        picks.append((lo, hi, key))
        if key is not None:
            bets = cands[key]
            parts.append(bets[(bets["start_ts"] >= lo) & (bets["start_ts"] < hi)])
    return picks, pd.concat(parts, ignore_index=True)


@pytest.mark.parametrize("profile", PROFILES)
def test_walk_forward_matches_reference_loop_on_random_candidates(profile):
    cands = _random_candidates(np.random.default_rng(7), 25, 300, 8)
    folds = _weekly_folds(8)

    result = walk_forward(cands, folds, 5, profile)
    picks, oos = _reference_walk_forward(cands, folds, 5, profile)

    assert result.picks == picks
    assert len({key for _, _, key in picks if key is not None}) > 1
    pd.testing.assert_frame_equal(result.oos_bets, oos)


@pytest.mark.parametrize("profile", PROFILES)
def test_walk_forward_is_fast_on_many_candidates(profile):
    cands = _random_candidates(np.random.default_rng(1), 600, 5000, 10)
    folds = _weekly_folds(10)

    started = time.perf_counter()
    walk_forward(cands, folds, 5, profile)

    assert time.perf_counter() - started < 3.0


def _wilson(wins, n, z):
    p = wins / n
    return (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (
        1 + z * z / n
    )


def test_score_profiles_on_hand_made_bets():
    bets = _bets([(i, i < 60, 0.5) for i in range(100)])  # pnl +0.5 / -0.5: total +10

    assert score(bets, "conservative") == pytest.approx(_wilson(60, 100, Z_ONE_SIDED_99) - 0.5)
    assert score(bets, "balanced") == pytest.approx(_wilson(60, 100, Z_ONE_SIDED_95) - 0.5)
    assert score(bets, "balanced") == score(bets)
    assert score(bets, "aggressive") == pytest.approx(10.0)
    assert _wilson(60, 100, Z_AGGRESSIVE) > 0.5
    assert score(bets, "conservative") < score(bets, "balanced")


def test_score_aggressive_is_minus_infinity_below_the_bound():
    losing = _bets([(i, i < 50, 0.5) for i in range(100)])

    assert _wilson(50, 100, Z_AGGRESSIVE) < 0.5
    assert score(losing, "aggressive") == -math.inf
    assert score(_bets([]), "aggressive") == -math.inf


def test_score_rejects_an_unknown_profile():
    with pytest.raises(ValueError, match="unknown profile"):
        score(_bets([(1, True)]), "reckless")


def test_min_bets_factor_doubles_only_for_conservative():
    assert [min_bets_factor(p) for p in PROFILES] == [2, 1, 1]


def test_conservative_needs_twice_the_bets_in_walk_forward_and_recommend():
    cands = {"A": _per_fold([6] * 5)}  # 10 bets a fold

    assert walk_forward(cands, _weekly_folds(), 6, "balanced").picks[0][2] == "A"
    conservative = walk_forward(cands, _weekly_folds(), 6, "conservative")
    assert [k for _, _, k in conservative.picks] == [None] * 3
    assert recommend(cands, 5, 10, "balanced") == "A"
    assert recommend(cands, 5, 10, "conservative") is None
    assert recommend(cands, 5, 5, "conservative") == "A"


def test_aggressive_never_picks_a_candidate_below_the_bound_in_every_fold():
    cands = {"A": _per_fold([4] * 5), "B": _per_fold([3] * 5, shift=1)}  # win rate 0.4, 0.3

    result = walk_forward(cands, _weekly_folds(), 1, "aggressive")

    assert [k for _, _, k in result.picks] == [None, None, None]
    assert len(result.oos_bets) == 0
    assert recommend(cands, 5, 1, "aggressive") is None


def _fat(wins, win_pnl):
    return _bets(
        [
            (MONDAY + k * WEEK + j, j < wins, 0.5, "NY", win_pnl if j < wins else -0.5)
            for k in range(5)
            for j in range(10)
        ]
    )


def test_aggressive_picks_the_highest_pnl_among_eligible_candidates():
    small, big = _fat(9, 0.1), _fat(8, 0.9)  # both clear break-even; big earns more

    assert recommend({"small": small, "big": big}, 5, 1, "aggressive") == "big"
    assert recommend({"small": small, "big": big}, 5, 1, "balanced") == "small"


def test_candidates_use_the_profile_filters_by_default():
    bets = _bets([(1, 1)])

    assert len(candidates({"h": bets}, 10)) == 20
    assert len(candidates({"h": bets}, 10, profile="conservative")) == 10
    assert {k.split("|", 1)[1] for k in candidates({"h": bets}, 10, profile="aggressive")} == {
        f.id for f in filters_for("aggressive")
    }


def test_baseline_candidates_are_unfiltered_baselines_whatever_the_profile():
    common = dict(asset="btc", duration="5m", start_ts=0, end_ts=10)
    base = BacktestSettings(signal="baseline", baseline="up", baseline_n=1, **common)
    mid = BacktestSettings(signal="mid", **common)
    bets = _bets([(1, 1, 0.58), (5, 1, 0.5), (10, 1)])
    by_hash = {base.settings_hash(): base, mid.settings_hash(): mid}

    cands = baseline_candidates({base.settings_hash(): bets, mid.settings_hash(): bets}, by_hash, 6)

    assert list(cands) == [f"{base.settings_hash()}|all|0.99"]
    assert cands[f"{base.settings_hash()}|all|0.99"]["start_ts"].tolist() == [1, 5]


def test_candidates_hold_row_positions_and_build_the_filtered_frames_on_access():
    rng = np.random.default_rng(3)
    frames = {
        key: bets.assign(session=rng.choice(["Asia", "London", "NY", "none"], len(bets)))
        for key, bets in _random_candidates(rng, 3, 400, 4).items()
    }
    holdout = MONDAY + 3 * WEEK

    cands = candidates(frames, holdout)

    assert isinstance(cands, Candidates)
    assert len(cands) == 3 * len(FILTERS)
    assert all(isinstance(positions, np.ndarray) for _, positions in cands._rows.values())
    assert all(cands._frames[key] is frames[key] for key in frames)
    expected = {
        f"{key}|{f.id}": apply_filter(bets[bets["start_ts"] < holdout], f)
        for key, bets in frames.items()
        for f in FILTERS
    }
    assert list(cands) == list(expected)
    for key, bets in expected.items():
        pd.testing.assert_frame_equal(cands[key], bets)
    assert "c000|all|0.99" in cands and "c000|nope" not in cands
    with pytest.raises(KeyError):
        cands["c000|nope"]
