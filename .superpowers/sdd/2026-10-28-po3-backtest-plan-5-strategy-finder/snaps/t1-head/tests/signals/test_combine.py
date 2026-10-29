from itertools import product

import numpy as np
import pandas as pd
import pytest

from po3bt.signals.combine import CONFLICT_DIR, combine_dirs, decide, decide_arrays, prepare

DECISION_TS = 900
WINDOW_SECS = 300


def frame(*rows):
    """Build a per-TF frame like mid_reaction_series from (close_ts, dir) rows."""
    return pd.DataFrame(
        {
            "close_ts": pd.Series([close_ts for close_ts, _ in rows], dtype="int64"),
            "dir": pd.Series([direction for _, direction in rows], dtype="int64"),
            "kind": pd.Series([None] * len(rows), dtype=object),
            "mid": pd.Series([float("nan")] * len(rows), dtype="float64"),
            "reason": pd.Series(["none"] * len(rows), dtype=object),
        }
    )


def reasoned_frame(*rows):
    """A frame like frame() from (close_ts, dir, reason) rows."""
    built = frame(*((close_ts, direction) for close_ts, direction, _ in rows))
    built["reason"] = pd.Series([reason for _, _, reason in rows], dtype=object)
    return built


def decide_at_900(per_tf, rule="any", n=1):
    return decide(per_tf, DECISION_TS, WINDOW_SECS, rule, n)


def brief_frames():
    return {
        "1m": frame((900, 0)),
        "3m": frame((900, 1)),
        "5m": frame((900, 1)),
    }


def test_decide_any_with_two_of_three_fired_returns_signal_with_sorted_tfs():
    result = decide_at_900(brief_frames(), "any")

    assert result == (1, ["3m", "5m"], "signal")


def test_decide_all_with_a_silent_tf_returns_none():
    result = decide_at_900(brief_frames(), "all")

    assert result == (0, [], "none")


def test_decide_all_with_every_tf_agreeing_returns_signal():
    per_tf = {"1m": frame((900, -1)), "3m": frame((900, -1)), "5m": frame((900, -1))}

    result = decide_at_900(per_tf, "all")

    assert result == (-1, ["1m", "3m", "5m"], "signal")


def test_decide_atleast_two_with_two_agreeing_returns_signal():
    result = decide_at_900(brief_frames(), "atleast", 2)

    assert result == (1, ["3m", "5m"], "signal")


def test_decide_atleast_three_with_two_agreeing_returns_none():
    result = decide_at_900(brief_frames(), "atleast", 3)

    assert result == (0, [], "none")


def test_decide_atleast_two_with_only_one_fired_returns_none():
    per_tf = {"1m": frame((900, 0)), "3m": frame((900, 0)), "5m": frame((900, 1))}

    result = decide_at_900(per_tf, "atleast", 2)

    assert result == (0, [], "none")


def test_decide_atleast_two_with_a_disagreeing_tf_returns_conflict():
    per_tf = {"1m": frame((900, -1)), "3m": frame((900, 1)), "5m": frame((900, 1))}

    result = decide_at_900(per_tf, "atleast", 2)

    assert result == (0, [], "conflict")


def test_decide_any_with_opposite_directions_returns_conflict():
    per_tf = {"1m": frame((900, -1)), "5m": frame((900, 1))}

    result = decide_at_900(per_tf, "any")

    assert result == (0, [], "conflict")


def test_decide_all_with_opposite_directions_returns_conflict():
    per_tf = {"1m": frame((900, -1)), "5m": frame((900, 1))}

    result = decide_at_900(per_tf, "all")

    assert result == (0, [], "conflict")


def test_decide_conflict_wins_over_a_stale_tf_under_all():
    per_tf = {"1m": frame((900, -1)), "3m": frame((540, 1)), "5m": frame((900, 1))}

    result = decide_at_900(per_tf, "all")

    assert result == (0, [], "conflict")


def test_decide_bar_closing_inside_the_window_is_fresh():
    per_tf = {"3m": frame((720, 1))}

    result = decide_at_900(per_tf)

    assert result == (1, ["3m"], "signal")


def test_decide_bar_closing_at_the_window_edge_is_stale():
    per_tf = {"3m": frame((600, 1))}

    result = decide_at_900(per_tf)

    assert result == (0, [], "none")


def test_decide_bar_closing_before_the_window_edge_is_stale_and_ignored():
    per_tf = {"3m": frame((540, 1))}

    result = decide_at_900(per_tf)

    assert result == (0, [], "none")


def test_decide_stale_tf_does_not_conflict_with_a_fresh_one():
    per_tf = {"3m": frame((540, -1)), "5m": frame((900, 1))}

    result = decide_at_900(per_tf)

    assert result == (1, ["5m"], "signal")


def test_decide_all_with_one_tf_stale_returns_none():
    per_tf = {"1m": frame((900, 1)), "3m": frame((540, 1)), "5m": frame((900, 1))}

    result = decide_at_900(per_tf, "all")

    assert result == (0, [], "none")


def test_decide_bar_one_tf_beyond_the_window_is_missing_not_stale():
    per_tf = {"3m": frame((420, 1))}

    result = decide_at_900(per_tf)

    assert result == (0, [], "no_data")


def test_decide_bar_just_inside_the_missing_edge_is_stale_so_not_no_data():
    per_tf = {"3m": frame((480, 1))}

    result = decide_at_900(per_tf)

    assert result == (0, [], "none")


def test_decide_with_every_frame_empty_returns_no_data():
    per_tf = {"1m": frame(), "3m": frame(), "5m": frame()}

    result = decide_at_900(per_tf)

    assert result == (0, [], "no_data")


def test_decide_with_every_tf_missing_returns_no_data_for_every_rule():
    per_tf = {"1m": frame(), "5m": frame((300, 1))}

    results = [decide_at_900(per_tf, rule) for rule in ("any", "all", "atleast")]

    assert results == [(0, [], "no_data")] * 3


def test_decide_with_no_timeframes_returns_no_data():
    result = decide_at_900({})

    assert result == (0, [], "no_data")


def test_decide_missing_tf_does_not_block_any_but_blocks_all():
    per_tf = {"1m": frame(), "5m": frame((900, 1))}

    any_result = decide_at_900(per_tf, "any")
    all_result = decide_at_900(per_tf, "all")

    assert any_result == (1, ["5m"], "signal")
    assert all_result == (0, [], "none")


def test_decide_partial_bar_after_the_decision_is_ignored():
    per_tf = {"5m": frame((900, 0), (1200, 1))}

    result = decide_at_900(per_tf)

    assert result == (0, [], "none")


def test_decide_frame_with_only_a_partial_bar_is_missing():
    per_tf = {"5m": frame((1200, 1))}

    result = decide_at_900(per_tf)

    assert result == (0, [], "no_data")


def test_decide_uses_only_the_last_closed_bar_not_an_earlier_signal():
    per_tf = {"5m": frame((600, 1), (900, 0), (1200, 1))}

    result = decide_at_900(per_tf)

    assert result == (0, [], "none")


def test_decide_bar_closing_exactly_at_the_decision_counts():
    per_tf = {"1m": frame((840, 0), (900, -1))}

    result = decide_at_900(per_tf)

    assert result == (-1, ["1m"], "signal")


def test_decide_sorts_fired_tfs_by_seconds_not_by_name():
    per_tf = {"15m": frame((900, 1)), "5m": frame((900, 1)), "1m": frame((900, 1))}

    result = decide_at_900(per_tf)

    assert result == (1, ["1m", "5m", "15m"], "signal")


def test_decide_returns_plain_python_types():
    direction, tfs_fired, reason = decide_at_900({"5m": frame((900, 1))})

    assert type(direction) is int
    assert type(tfs_fired) is list
    assert type(reason) is str


def test_decide_unknown_rule_raises_value_error():
    with pytest.raises(ValueError, match="rule"):
        decide_at_900(brief_frames(), "majority")


@pytest.mark.parametrize("n", [0, -1])
def test_decide_n_below_one_raises_value_error(n):
    with pytest.raises(ValueError, match="n"):
        decide_at_900(brief_frames(), "atleast", n)


def test_decide_unknown_timeframe_raises_value_error():
    with pytest.raises(ValueError, match="2m"):
        decide_at_900({"2m": frame((900, 1))})


def test_prepare_extracts_int64_close_ts_and_dir_arrays_per_tf():
    per_tf = {"3m": frame((720, 1), (900, -1)), "5m": frame()}

    arrays = prepare(per_tf)

    assert list(arrays) == ["3m", "5m"]
    close_ts, directions = arrays["3m"]
    assert close_ts.dtype == np.int64 and close_ts.tolist() == [720, 900]
    assert directions.dtype == np.int64 and directions.tolist() == [1, -1]
    assert len(arrays["5m"][0]) == 0 and len(arrays["5m"][1]) == 0


def test_prepare_frame_without_columns_becomes_empty_arrays():
    arrays = prepare({"5m": pd.DataFrame()})

    assert len(arrays["5m"][0]) == 0 and len(arrays["5m"][1]) == 0


def test_prepare_unknown_timeframe_raises_value_error():
    with pytest.raises(ValueError, match="2m"):
        prepare({"2m": frame((900, 1))})


def test_decide_arrays_unknown_rule_raises_value_error():
    with pytest.raises(ValueError, match="rule"):
        decide_arrays(prepare(brief_frames()), DECISION_TS, WINDOW_SECS, "majority")


def test_decide_arrays_n_below_one_raises_value_error():
    with pytest.raises(ValueError, match="n"):
        decide_arrays(prepare(brief_frames()), DECISION_TS, WINDOW_SECS, "atleast", 0)


def test_decide_arrays_unknown_timeframe_raises_value_error():
    arrays = {"2m": (np.array([900], dtype="int64"), np.array([1], dtype="int64"))}

    with pytest.raises(ValueError, match="2m"):
        decide_arrays(arrays, DECISION_TS, WINDOW_SECS)


AGREEMENT_CASES = {
    "signal": (brief_frames(), "any", 1, (1, ["3m", "5m"], "signal")),
    "silent_tf_under_all": (brief_frames(), "all", 1, (0, [], "none")),
    "atleast_two": (brief_frames(), "atleast", 2, (1, ["3m", "5m"], "signal")),
    "conflict": ({"1m": frame((900, -1)), "5m": frame((900, 1))}, "any", 1, (0, [], "conflict")),
    "no_data": ({"1m": frame(), "3m": frame(), "5m": frame()}, "any", 1, (0, [], "no_data")),
    "stale": ({"3m": frame((540, 1))}, "any", 1, (0, [], "none")),
    "partial_bar": ({"5m": frame((900, 0), (1200, 1))}, "any", 1, (0, [], "none")),
    "conflicting_bar": (
        {"1m": reasoned_frame((900, 0, "conflict")), "5m": frame((900, 1))},
        "any",
        1,
        (0, [], "conflict"),
    ),
}


@pytest.mark.parametrize("case", AGREEMENT_CASES)
def test_decide_arrays_after_prepare_agrees_with_decide(case):
    per_tf, rule, n, expected = AGREEMENT_CASES[case]

    from_frames = decide(per_tf, DECISION_TS, WINDOW_SECS, rule, n)
    from_arrays = decide_arrays(prepare(per_tf), DECISION_TS, WINDOW_SECS, rule, n)

    assert from_arrays == from_frames == expected


def test_decide_arrays_reuses_one_prepare_across_many_decision_times():
    per_tf = {"1m": frame((60, 1), (120, 0), (180, -1)), "5m": frame((300, 1))}
    arrays = prepare(per_tf)

    results = [decide_arrays(arrays, ts, 60) for ts in (60, 120, 180, 300)]

    assert results == [decide(per_tf, ts, 60) for ts in (60, 120, 180, 300)]


def arrays_for_dirs(dirs):
    """Per-TF arrays whose last bar closes at the decision with the given dir; None = no bars."""
    empty = np.empty(0, dtype="int64")
    return {
        tf: (empty, empty)
        if direction is None
        else (np.array([DECISION_TS], dtype="int64"), np.array([direction], dtype="int64"))
        for tf, direction in dirs.items()
    }


@pytest.mark.parametrize(("rule", "n"), [("any", 1), ("all", 1), ("atleast", 2)])
def test_combine_dirs_matches_decide_arrays(rule, n):
    for directions in product((None, 0, 1, -1, CONFLICT_DIR), repeat=3):
        dirs = dict(zip(("1m", "3m", "5m"), directions))

        combined = combine_dirs(dirs, rule, n)
        from_arrays = decide_arrays(arrays_for_dirs(dirs), DECISION_TS, WINDOW_SECS, rule, n)

        assert combined == from_arrays, directions
        assert combined[0] in (-1, 0, 1)  # the sentinel never leaves combine


def test_combine_dirs_with_every_tf_missing_returns_no_data_for_every_rule():
    dirs = {"1m": None, "5m": None}

    results = [combine_dirs(dirs, rule, 1) for rule in ("any", "all", "atleast")]

    assert results == [(0, [], "no_data")] * 3
    assert combine_dirs({}, "any", 1) == (0, [], "no_data")


def test_combine_dirs_sorts_fired_tfs_by_seconds_not_by_name():
    result = combine_dirs({"15m": 1, "5m": 1, "1h": 0, "1m": 1}, "any", 1)

    assert result == (1, ["1m", "5m", "15m"], "signal")


def test_combine_dirs_missing_tf_does_not_block_any_but_blocks_all():
    dirs = {"1m": None, "5m": -1}

    assert combine_dirs(dirs, "any", 1) == (-1, ["5m"], "signal")
    assert combine_dirs(dirs, "all", 1) == (0, [], "none")


def test_combine_dirs_opposite_directions_conflict_under_every_rule():
    dirs = {"1m": -1, "3m": 1, "5m": 1}

    results = [combine_dirs(dirs, rule, 2) for rule in ("any", "all", "atleast")]

    assert results == [(0, [], "conflict")] * 3


# --- a bar whose own reason is "conflict" (it fired both ways) ---------------------------


def test_conflict_sentinel_is_no_direction():
    assert CONFLICT_DIR not in (-1, 0, 1)


def test_prepare_marks_the_conflicting_bars_with_the_sentinel():
    per_tf = {
        "5m": reasoned_frame((300, 1, "signal"), (600, 0, "conflict"), (900, 0, "none")),
        "15m": reasoned_frame(),
    }

    arrays = prepare(per_tf)

    close_ts, directions = arrays["5m"]
    assert close_ts.tolist() == [300, 600, 900]
    assert directions.dtype == np.int64 and directions.tolist() == [1, CONFLICT_DIR, 0]
    assert len(arrays["15m"][1]) == 0


def test_prepare_keeps_the_dirs_of_a_frame_without_reasons():
    plain = pd.DataFrame(
        {"close_ts": pd.Series([600, 900], dtype="int64"), "dir": pd.Series([0, -1], dtype="int64")}
    )

    assert prepare({"5m": plain})["5m"][1].tolist() == [0, -1]


@pytest.mark.parametrize(("rule", "n"), [("any", 1), ("all", 1), ("atleast", 1), ("atleast", 2)])
def test_a_fresh_conflicting_bar_makes_the_decision_a_conflict_under_every_rule(rule, n):
    per_tf = {"1m": reasoned_frame((900, 0, "conflict")), "5m": frame((900, 1)), "15m": frame()}

    assert decide_at_900(per_tf, rule, n) == (0, [], "conflict")


def test_a_stale_conflicting_bar_is_silent():
    per_tf = {"5m": reasoned_frame((600, 0, "conflict")), "1m": frame((900, 1))}

    assert decide_at_900(per_tf) == (1, ["1m"], "signal")


@pytest.mark.parametrize("rule", ["any", "all", "atleast"])
def test_combine_dirs_conflict_sentinel_conflicts_under_every_rule(rule):
    assert combine_dirs({"1m": CONFLICT_DIR, "5m": 1}, rule, 1) == (0, [], "conflict")
    assert combine_dirs({"1m": CONFLICT_DIR}, rule, 1) == (0, [], "conflict")


def test_combine_dirs_conflict_sentinel_beats_missing_timeframes():
    assert combine_dirs({"1m": CONFLICT_DIR, "5m": None}, "all", 1) == (0, [], "conflict")
    assert combine_dirs({"1m": None, "5m": None}, "all", 1) == (0, [], "no_data")


def test_combine_dirs_unknown_rule_raises_value_error():
    with pytest.raises(ValueError, match="rule"):
        combine_dirs({"5m": 1}, "majority", 1)


def test_combine_dirs_n_below_one_raises_value_error():
    with pytest.raises(ValueError, match="n"):
        combine_dirs({"5m": 1}, "atleast", 0)


def test_combine_dirs_unknown_timeframe_raises_value_error():
    with pytest.raises(ValueError, match="2m"):
        combine_dirs({"2m": 1}, "any", 1)
