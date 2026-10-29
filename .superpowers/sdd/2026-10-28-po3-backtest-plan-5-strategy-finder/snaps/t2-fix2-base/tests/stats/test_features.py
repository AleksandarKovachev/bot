import dataclasses
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from po3bt.sim import backtest
from po3bt.stats import features
from po3bt.stats.features import (
    ATR_LENGTH,
    TREND_BARS,
    VOL_LOOKBACK,
    VOL_MIN_HISTORY,
    FeatureSource,
    add_features,
    trend_rel,
    vol_bucket,
    warmup_s,
)

BASE = 1_800_000_000 // 3600 * 3600
BAR_S = 300


@dataclasses.dataclass(frozen=True)
class Settings:
    asset: str = "btc"
    duration: str = "5m"


def candles_with_spreads(per_bar, bar_minutes=5, price=1000.0):
    spreads = np.repeat(np.asarray(per_bar, dtype=float), bar_minutes)
    return pd.DataFrame(
        {
            "ts": BASE + 60 * np.arange(len(spreads), dtype="int64"),
            "open": price,
            "high": price + spreads,
            "low": price - spreads,
            "close": price,
            "volume": 1.0,
        }
    )


def hourly_candles(hour_closes):
    closes = np.repeat(np.asarray(hour_closes, dtype=float), 60)
    return pd.DataFrame(
        {
            "ts": BASE + 60 * np.arange(len(closes), dtype="int64"),
            "open": closes,
            "high": closes + 0.5,
            "low": closes - 0.5,
            "close": closes,
            "volume": 1.0,
        }
    )


def source_of(per_bar):
    return FeatureSource(candles_with_spreads(per_bar), "5m")


def test_vol_pct_is_nan_below_the_minimum_history():
    n_bars = ATR_LENGTH + VOL_MIN_HISTORY - 1  # the last bar has 503 previous values
    source = source_of(np.ones(n_bars))

    assert np.isnan(source.vol_pct(BASE + BAR_S * n_bars))


def test_vol_pct_is_defined_from_the_minimum_history():
    n_bars = ATR_LENGTH + VOL_MIN_HISTORY  # 504 previous values
    source = source_of(np.ones(n_bars))

    assert source.vol_pct(BASE + BAR_S * n_bars) == 1.0  # all equal: the share <= is 1


def test_vol_pct_is_one_for_a_new_maximum_atr():
    n_bars = ATR_LENGTH + VOL_MIN_HISTORY + 20
    per_bar = np.ones(n_bars)
    per_bar[-1] = 50.0

    result = source_of(per_bar).vol_pct(BASE + BAR_S * n_bars)

    assert result == 1.0


def test_vol_pct_is_zero_for_a_new_minimum_atr():
    n_bars = ATR_LENGTH + VOL_MIN_HISTORY + 20
    per_bar = np.full(n_bars, 50.0)
    per_bar[-1] = 0.0

    result = source_of(per_bar).vol_pct(BASE + BAR_S * n_bars)

    assert result == 0.0


def test_vol_pct_ignores_the_candle_at_the_decision_ts():
    n_bars = ATR_LENGTH + VOL_MIN_HISTORY + 20
    decision_ts = BASE + BAR_S * n_bars
    per_bar = np.ones(n_bars + 1)
    clean = source_of(per_bar).vol_pct(decision_ts)
    per_bar[-1] = 1e6  # the bar opening at decision_ts

    spiked = source_of(per_bar).vol_pct(decision_ts)

    assert spiked == clean


def test_vol_pct_ignores_the_candle_of_a_bar_still_forming():
    n_bars = ATR_LENGTH + VOL_MIN_HISTORY + 20
    decision_ts = BASE + BAR_S * n_bars - 60  # inside the last bar, which is not closed yet
    per_bar = np.ones(n_bars)
    clean = source_of(per_bar).vol_pct(decision_ts)
    per_bar[-1] = 1e6

    spiked = source_of(per_bar).vol_pct(decision_ts)

    assert spiked == clean


def test_vol_pct_before_any_closed_bar_is_nan():
    source = source_of(np.ones(20))

    assert np.isnan(source.vol_pct(BASE))


def test_vol_pct_looks_back_only_vol_lookback_values():
    n_bars = VOL_LOOKBACK + ATR_LENGTH + 200
    per_bar = np.ones(n_bars)
    per_bar[:20] = 100.0  # old, big values fall out of the lookback
    per_bar[-1] = 2.0

    result = source_of(per_bar).vol_pct(BASE + BAR_S * n_bars)

    assert result == 1.0


def test_htf_trend_is_the_sign_of_the_close_change_over_trend_bars():
    up = FeatureSource(hourly_candles([100.0] * 13 + [110.0]), "5m")
    down = FeatureSource(hourly_candles([100.0] * 2 + [90.0] * 12), "5m")

    assert up.htf_trend(BASE + 3600 * 14) == 1
    assert down.htf_trend(BASE + 3600 * 14) == -1


def test_htf_trend_is_zero_for_an_unchanged_close_and_without_history():
    source = FeatureSource(hourly_candles([100.0] * 14), "5m")

    assert source.htf_trend(BASE + 3600 * 14) == 0
    assert source.htf_trend(BASE + 3600 * TREND_BARS) == 0  # only 12 bars closed


def test_htf_trend_compares_with_the_bar_trend_bars_before_the_last_closed():
    source = FeatureSource(hourly_candles([100.0, 200.0] + [150.0] * 12), "5m")

    assert source.htf_trend(BASE + 3600 * 14) == -1  # bar 13 vs bar 1
    assert source.htf_trend(BASE + 3600 * 13) == 1  # bar 12 vs bar 0


def test_htf_trend_ignores_the_candle_at_the_decision_ts():
    decision_ts = BASE + 3600 * 14
    source = FeatureSource(hourly_candles([100.0] * 14 + [1.0]), "5m")

    assert source.htf_trend(decision_ts) == 0
    assert source.htf_trend(decision_ts + 60) == 0  # the open bar is not closed either


@pytest.mark.parametrize(
    "p, bucket",
    [
        (float("nan"), "unknown"),
        (0.0, "low"),
        (1 / 3 - 1e-9, "low"),
        (1 / 3, "mid"),
        (2 / 3 - 1e-9, "mid"),
        (2 / 3, "high"),
        (1.0, "high"),
    ],
)
def test_vol_bucket_edges(p, bucket):
    assert vol_bucket(p) == bucket


@pytest.mark.parametrize(
    "trend, direction, expected",
    [(0, 1, "flat"), (0, -1, "flat"), (1, 1, "with"), (-1, -1, "with"), (1, -1, "against")],
)
def test_trend_rel(trend, direction, expected):
    assert trend_rel(trend, direction) == expected


def test_warmup_covers_the_vol_lookback_and_the_trend_bars():
    assert warmup_s("5m") == (VOL_LOOKBACK + ATR_LENGTH + 1) * 300
    assert warmup_s("1h") == (VOL_LOOKBACK + ATR_LENGTH + 1) * 3600


def test_add_features_on_empty_bets_returns_the_columns(tmp_path):
    bets = pd.DataFrame({"decision_ts": pd.Series(dtype="int64"), "dir": pd.Series(dtype="int64")})

    out = add_features(bets, Settings(), tmp_path)

    assert list(out.columns) == ["decision_ts", "dir", *features.FEATURE_COLUMNS]
    assert out.empty


def test_add_features_loads_the_warmup_and_adds_the_columns(monkeypatch, tmp_path):
    candles = hourly_candles(100.0 + np.arange(40))
    seen = {}

    def fake_load(symbol, start_ts, end_ts, cache_dir):
        seen.update(symbol=symbol, start_ts=start_ts, end_ts=end_ts, cache_dir=cache_dir)
        return candles

    monkeypatch.setattr(features, "load_1m", fake_load)
    decisions = [BASE + 3600 * 20, BASE + 3600 * 30]
    bets = pd.DataFrame({"decision_ts": decisions, "dir": [1, -1], "pnl": [0.1, -0.2]})

    out = add_features(bets, Settings(), tmp_path)

    assert seen == {
        "symbol": backtest.SYMBOLS["btc"],
        "start_ts": decisions[0] - warmup_s("5m"),
        "end_ts": decisions[1],
        "cache_dir": tmp_path,
    }
    assert list(out.columns) == ["decision_ts", "dir", "pnl", *features.FEATURE_COLUMNS]
    assert out["htf_trend"].tolist() == [1, 1]
    assert out["trend_rel"].tolist() == ["with", "against"]
    assert out["vol_bucket"].tolist() == ["unknown", "unknown"]
    assert out["vol_pct"].isna().all()
    assert "vol_pct" not in bets.columns
