import numpy as np
import pytest

from po3bt.signals.baseline import baseline_dir

T0 = 1200
WINDOW_S = 300


def candles(rows):
    """rows are (ts, open, high, low, close); returns the five arrays baseline_dir takes."""
    ts, open_, high, low, close = (np.array(column, dtype="float64") for column in zip(*rows))
    return ts.astype("int64"), open_, high, low, close


def run(rows, kind, n=1, t0=T0):
    return baseline_dir(*candles(rows), t0, WINDOW_S, kind, n)


STAMPS = [T0 - WINDOW_S + 60 * i for i in range(5)]  # the five minutes before T0
RISING = [(ts, 100 + i, 101 + i, 100 + i, 101 + i) for i, ts in enumerate(STAMPS)]
FALLING = [(ts, 100 - i, 100 - i, 99 - i, 99 - i) for i, ts in enumerate(STAMPS)]
FLAT = [(ts, 100, 100, 100, 100) for ts in STAMPS]


@pytest.mark.parametrize(("kind", "expected"), [("up", 1), ("down", -1)])
def test_constant_kinds_ignore_the_candles(kind, expected):
    assert run(FALLING, kind) == (expected, "signal")
    assert run([(0, 1, 1, 1, 1)], kind, t0=10**9) == (expected, "signal")


def test_momentum_follows_the_last_close_against_the_first_open():
    assert run(RISING, "momentum") == (1, "signal")
    assert run(FALLING, "momentum") == (-1, "signal")


def test_mean_reversion_is_the_negated_momentum():
    assert run(RISING, "mean_reversion") == (-1, "signal")
    assert run(FALLING, "mean_reversion") == (1, "signal")


@pytest.mark.parametrize("kind", ["momentum", "mean_reversion"])
def test_flat_momentum_is_none(kind):
    assert run(FLAT, kind) == (0, "none")


@pytest.mark.parametrize("kind", ["momentum", "mean_reversion"])
def test_momentum_without_a_candle_in_the_lookback_is_no_data(kind):
    assert run(RISING, kind, t0=T0 + 10 * WINDOW_S) == (0, "no_data")
    assert run(RISING, kind, t0=RISING[0][0]) == (0, "no_data")


def test_momentum_uses_the_first_candle_at_or_after_the_lookback_start():
    late = RISING[2:]  # starts at t0 - 180, so its open is 102

    assert run(late, "momentum") == (1, "signal")
    assert run([(T0 - 180, 200, 200, 200, 200), (T0 - 60, 150, 150, 150, 150)], "momentum") == (
        -1,
        "signal",
    )


def test_momentum_look_back_is_n_windows():
    older = [(T0 - 2 * WINDOW_S, 90, 90, 90, 90), *RISING]

    assert run(older, "momentum", n=1) == (1, "signal")
    assert run([(T0 - 2 * WINDOW_S, 500, 500, 500, 500), *FLAT], "momentum", n=2) == (
        -1,
        "signal",
    )
    assert run(RISING, "momentum", n=2) == (1, "signal")


def test_drift_reads_the_close_against_the_candle_mean():
    up = [(T0 - 60, 100, 110, 99, 109)]  # mean 104.5, close above
    down = [(T0 - 60, 100, 101, 90, 91)]  # mean 95.5, close below

    assert run(up, "drift") == (1, "signal")
    assert run(down, "drift") == (-1, "signal")


def test_drift_with_close_at_the_mean_is_none():
    assert run([(T0 - 60, 100, 104, 96, 100)], "drift") == (0, "none")


def test_drift_needs_the_candle_just_before_the_open():
    assert run([(T0 - 120, 100, 110, 99, 109)], "drift") == (0, "no_data")
    assert run([(T0 - 120, 100, 110, 99, 109), (T0, 1, 1, 1, 1)], "drift") == (0, "no_data")


@pytest.mark.parametrize("kind", ["momentum", "mean_reversion", "drift"])
def test_only_candles_before_t0_are_read(kind):
    extreme = [(T0, 100, 10**6, -(10**6), 10**6), (T0 + 60, 1, 1, 1, -(10**6))]

    for base in (RISING, FALLING, FLAT):
        assert run([*base, *extreme], kind) == run(base, kind)
    assert run(extreme, kind) == (0, "no_data")


def test_unknown_kind_raises():
    with pytest.raises(ValueError, match="unknown baseline"):
        run(RISING, "nope")
