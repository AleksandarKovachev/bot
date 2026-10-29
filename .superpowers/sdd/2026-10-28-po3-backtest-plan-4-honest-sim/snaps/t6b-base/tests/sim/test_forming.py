import numpy as np
import pandas as pd
import pytest

from po3bt.data.bars import TF_SECONDS, resample
from po3bt.sim.forming import MinuteArrays, PartialBar, forming_bar

BASE = 1_699_920_000  # a UTC midnight, so it is aligned to every timeframe in TF_SECONDS
N_MINUTES = 181


def make_1m(minutes, seed=7):
    """One 1m row per minute index (minutes after BASE) with a random-walk OHLC."""
    rng = np.random.default_rng(seed)
    close = 100.0 + np.cumsum(rng.normal(0.0, 1.0, len(minutes)))
    open_ = np.concatenate(([100.0], close))[: len(minutes)]
    spread = rng.uniform(0.1, 1.0, len(minutes))
    return pd.DataFrame(
        {
            "ts": pd.Series([BASE + 60 * m for m in minutes], dtype="int64"),
            "open": open_,
            "high": np.maximum(open_, close) + spread,
            "low": np.minimum(open_, close) - spread,
            "close": close,
            "volume": rng.uniform(1.0, 10.0, len(minutes)),
        }
    )


def bar_at(frame, tf, decision_ts):
    return forming_bar(MinuteArrays.from_frame(frame), TF_SECONDS[tf], decision_ts)


@pytest.mark.parametrize("tf", list(TF_SECONDS))
@pytest.mark.parametrize("k", [1, 2, 3, 4, 5, 6, 15, 16, 59, 60, 61, 90, 150])
def test_partial_bar_equals_resample_of_truncated_minutes(tf, k):
    frame = make_1m(range(N_MINUTES))
    decision_ts = BASE + 60 * k
    expected = resample(frame[frame["ts"] < decision_ts], tf).iloc[-1]

    bar = bar_at(frame, tf, decision_ts)

    assert bar is not None
    assert bar.ts == expected["ts"]
    assert bar.open == expected["open"]
    assert bar.high == expected["high"]
    assert bar.low == expected["low"]
    assert bar.close == expected["close"]
    assert bar.n_minutes == expected["n_minutes"]
    assert bar.closed == (decision_ts == expected["close_ts"])


def test_closed_flag_only_at_bar_end():
    frame = make_1m(range(N_MINUTES))

    flags = {k: bar_at(frame, "5m", BASE + 60 * k).closed for k in range(1, 11)}

    assert [k for k, closed in flags.items() if closed] == [5, 10]
    assert all(bar_at(frame, "1m", BASE + 60 * k).closed for k in range(1, 11))


def test_bar_opens_on_the_minute_after_a_closed_one():
    frame = make_1m(range(N_MINUTES))

    bar = bar_at(frame, "5m", BASE + 60 * 6)

    assert bar.ts == BASE + 300
    assert bar.n_minutes == 1
    assert not bar.closed
    assert bar.open == frame["open"].iloc[5] and bar.close == frame["close"].iloc[5]


def test_gap_minutes_are_skipped_and_none_when_empty():
    frame = make_1m([m for m in range(N_MINUTES) if m not in (0, 2, 5, 6)])

    first_minute_gap = bar_at(frame, "5m", BASE + 60 * 4)
    middle_gap = bar_at(frame, "5m", BASE + 60 * 5)
    whole_gap = bar_at(frame, "5m", BASE + 60 * 7)
    before_data = bar_at(frame.iloc[2:], "5m", BASE + 60 * 1)

    by_ts = frame.set_index("ts")
    assert first_minute_gap.n_minutes == 2  # minutes 1 and 3
    assert first_minute_gap.open == by_ts.loc[BASE + 60, "open"]
    assert middle_gap.n_minutes == 3  # minutes 1, 3 and 4
    assert middle_gap.close == by_ts.loc[BASE + 240, "close"]
    assert middle_gap.closed
    assert whole_gap is None
    assert before_data is None


def test_empty_minutes_have_no_forming_bar():
    assert bar_at(make_1m([]), "5m", BASE + 300) is None


def test_decision_ts_must_be_a_minute():
    frame = make_1m(range(N_MINUTES))

    with pytest.raises(ValueError, match="decision_ts"):
        bar_at(frame, "5m", BASE + 90)


def test_from_frame_extracts_int64_ts_and_float64_prices():
    frame = make_1m(range(5))

    arrays = MinuteArrays.from_frame(frame)

    assert arrays.ts.dtype == np.int64 and arrays.ts.tolist() == frame["ts"].tolist()
    for name in ("open", "high", "low", "close"):
        column = getattr(arrays, name)
        assert column.dtype == np.float64 and column.tolist() == frame[name].tolist()


def test_forming_bar_returns_plain_python_types():
    frame = make_1m(range(N_MINUTES))

    bar = bar_at(frame, "5m", BASE + 180)

    assert isinstance(bar, PartialBar)
    assert type(bar.ts) is int and type(bar.n_minutes) is int and type(bar.closed) is bool
    assert all(type(value) is float for value in (bar.open, bar.high, bar.low, bar.close))
