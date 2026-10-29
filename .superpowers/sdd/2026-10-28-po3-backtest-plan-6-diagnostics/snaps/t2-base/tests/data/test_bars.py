import pandas as pd
import pytest

from po3bt.data.bars import TF_SECONDS, resample

COLUMNS = ["ts", "close_ts", "open", "high", "low", "close", "volume", "n_minutes"]


def make_1m(minutes):
    """One synthetic 1m row per minute index: open=m, high=m+10, low=m-10, close=m+0.5, volume=1."""
    return pd.DataFrame(
        {
            "ts": [60 * m for m in minutes],
            "open": [float(m) for m in minutes],
            "high": [m + 10.0 for m in minutes],
            "low": [m - 10.0 for m in minutes],
            "close": [m + 0.5 for m in minutes],
            "volume": [1.0 for _ in minutes],
        }
    )


def test_tf_seconds():
    assert TF_SECONDS == {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "1h": 3600}


def test_resample_5m_aggregates_ohlcv_per_bucket():
    df = make_1m(range(10))

    bars = resample(df, "5m")

    assert list(bars.columns) == COLUMNS
    assert list(bars.ts) == [0, 300]
    assert list(bars.close_ts) == [300, 600]
    assert list(bars.open) == [0.0, 5.0]
    assert list(bars.high) == [14.0, 19.0]
    assert list(bars.low) == [-10.0, -5.0]
    assert list(bars.close) == [4.5, 9.5]
    assert list(bars.volume) == [5.0, 5.0]
    assert list(bars.n_minutes) == [5, 5]


def test_resample_missing_minute_reduces_n_minutes():
    df = make_1m([0, 1, 3, 4, 5, 6, 7, 8, 9])  # minute 2 missing

    bars = resample(df, "5m")

    assert list(bars.n_minutes) == [4, 5]
    assert bars.volume.iloc[0] == 4.0
    assert bars.open.iloc[0] == 0.0 and bars.close.iloc[0] == 4.5


def test_resample_empty_bucket_creates_no_bar():
    df = make_1m(range(5))  # minutes 5-9 missing entirely

    bars = resample(df, "5m")

    assert list(bars.ts) == [0]
    assert len(bars) == 1


def test_resample_gap_between_buckets_is_not_forward_filled():
    df = make_1m([0, 1, 10, 11])  # the 300s bucket has no minutes

    bars = resample(df, "5m")

    assert list(bars.ts) == [0, 600]
    assert list(bars.n_minutes) == [2, 2]


def test_resample_aligns_to_epoch_not_to_first_row():
    df = make_1m(range(7, 13))  # starts mid-bucket at ts 420

    bars = resample(df, "5m")

    assert list(bars.ts) == [300, 600]
    assert list(bars.n_minutes) == [3, 3]
    assert bars.open.iloc[0] == 7.0


@pytest.mark.parametrize("tf", list(TF_SECONDS))
def test_resample_bars_are_multiples_of_tf_seconds(tf):
    df = make_1m(range(0, 200))

    bars = resample(df, tf)

    assert (bars.ts % TF_SECONDS[tf] == 0).all()
    assert (bars.close_ts - bars.ts == TF_SECONDS[tf]).all()
    assert bars.n_minutes.sum() == 200


def test_resample_1m_returns_one_bar_per_minute():
    df = make_1m(range(4))

    bars = resample(df, "1m")

    assert list(bars.ts) == [0, 60, 120, 180]
    assert list(bars.close_ts) == [60, 120, 180, 240]
    assert list(bars.n_minutes) == [1, 1, 1, 1]
    assert list(bars.close) == list(df.close)


def test_resample_dtypes_and_index():
    bars = resample(make_1m(range(10)), "5m")

    assert str(bars.ts.dtype) == "int64"
    assert str(bars.close_ts.dtype) == "int64"
    assert str(bars.n_minutes.dtype) == "int64"
    assert list(bars.index) == [0, 1]


def test_resample_empty_input_returns_empty_frame_with_columns():
    bars = resample(make_1m([]).astype({"ts": "int64"}), "5m")

    assert bars.empty
    assert list(bars.columns) == COLUMNS
    assert str(bars.ts.dtype) == "int64"
    assert str(bars.close_ts.dtype) == "int64"
    assert str(bars.n_minutes.dtype) == "int64"


def test_resample_unknown_tf_raises_value_error():
    with pytest.raises(ValueError):
        resample(make_1m(range(10)), "2m")


def test_resample_does_not_mutate_input():
    df = make_1m(range(10))
    before = df.copy()

    resample(df, "5m")

    pd.testing.assert_frame_equal(df, before)
