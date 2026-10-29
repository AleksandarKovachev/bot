import pandas as pd
import pytest

from po3bt.signals.combine import prepare
from po3bt.signals.confluence import confluence_decide

T0 = 900
WINDOW_SECS = 300


def frame(*rows):
    """Build a per-TF frame like mid_reaction_series from (close_ts, dir) rows."""
    return pd.DataFrame(
        {
            "close_ts": pd.Series([close_ts for close_ts, _ in rows], dtype="int64"),
            "dir": pd.Series([direction for _, direction in rows], dtype="int64"),
        }
    )


def a_arrays(*rows):
    return prepare({"1m": frame(*rows)})


def b_arrays(*rows):
    return prepare({"5m": frame(*rows)})


def confluence(a, b, k=2, a_rule="any", a_n=1, b_rule="any", b_n=1):
    return confluence_decide(a, b, T0, WINDOW_SECS, a_rule, a_n, b_rule, b_n, k)


def test_a_and_b_agree_same_window():
    result = confluence(a_arrays((900, 1)), b_arrays((900, 1)))

    assert result == (1, ["1m"], ["5m"], "signal", 900)


def test_b_from_k_windows_back_counts():
    result = confluence(a_arrays((900, -1)), b_arrays((300, -1)), k=2)

    assert result == (-1, ["1m"], ["5m"], "signal", 300)  # B agreed two windows back


def test_b_from_k_plus_1_back_does_not():
    result = confluence(a_arrays((900, -1)), b_arrays((300, -1)), k=1)

    assert result == (0, [], [], "none", T0)


def test_opposite_b_is_conflict():
    result = confluence(a_arrays((900, 1)), b_arrays((900, -1)))

    assert result == (0, [], [], "conflict", T0)


def test_opposite_b_in_an_older_window_is_conflict():
    result = confluence(a_arrays((900, 1)), b_arrays((600, -1)))

    assert result == (0, [], [], "conflict", T0)


def test_agreeing_b_older_than_an_opposite_b_still_wins():
    result = confluence(a_arrays((900, 1)), b_arrays((600, 1), (900, -1)))

    assert result == (1, ["1m"], ["5m"], "signal", 600)


def test_silent_b_is_none():
    result = confluence(a_arrays((900, 1)), b_arrays((900, 0)))

    assert result == (0, [], [], "none", T0)


@pytest.mark.parametrize(
    ("a", "reason"),
    [
        (prepare({"1m": frame((900, 0))}), "none"),
        (prepare({"1m": frame((900, 1)), "3m": frame((900, -1))}), "conflict"),
        (prepare({"1m": frame()}), "no_data"),
    ],
)
def test_a_reason_passes_through(a, reason):
    result = confluence(a, b_arrays((900, 1)))

    assert result == (0, [], [], reason, T0)


def test_newest_agreeing_b_is_reported():
    b = prepare({"3m": frame((900, 1)), "5m": frame((600, 1))})

    result = confluence(a_arrays((900, 1)), b, k=2)

    assert result == (1, ["1m"], ["3m"], "signal", 900)


def test_older_agreeing_b_is_reported_when_the_newest_is_silent():
    b = prepare({"3m": frame((900, 0)), "5m": frame((600, 1))})

    result = confluence(a_arrays((900, 1)), b, k=2)

    assert result == (1, ["1m"], ["5m"], "signal", 600)  # the 3m bar after 600 is not read


def test_k_zero_reads_only_the_a_window():
    result = confluence(a_arrays((900, 1)), b_arrays((600, 1)), k=0)

    assert result == (0, [], [], "none", T0)


def test_b_rule_and_n_are_forwarded():
    b = prepare({"3m": frame((900, 1)), "5m": frame((900, 0))})

    result = confluence(a_arrays((900, 1)), b, k=0, b_rule="atleast", b_n=2)

    assert result == (0, [], [], "none", T0)


def test_a_rule_and_n_are_forwarded():
    a = prepare({"1m": frame((900, 1)), "3m": frame((900, 0))})

    result = confluence(a, b_arrays((900, 1)), a_rule="all")

    assert result == (0, [], [], "none", T0)


@pytest.mark.parametrize(("b_close_ts", "k"), [(900, 0), (600, 1), (300, 2)])
def test_b_decision_ts_is_the_window_whose_b_agreed(b_close_ts, k):
    # the only B bar is fresh k windows back and nowhere newer
    result = confluence(a_arrays((900, 1)), b_arrays((b_close_ts, 1)), k=k)

    assert result == (1, ["1m"], ["5m"], "signal", T0 - k * WINDOW_SECS)


def test_negative_k_raises():
    with pytest.raises(ValueError, match="k must be at least 0"):
        confluence(a_arrays((900, 1)), b_arrays((900, 1)), k=-1)
