"""Causal features of a bet, read from 1m candles strictly before its decision."""

from pathlib import Path

import numpy as np
import pandas as pd

from po3bt.data.bars import resample
from po3bt.data.binance import load_1m
from po3bt.data.polymarket import WINDOW_S
from po3bt.indicator.po3 import atr_series
from po3bt.settings import BacktestSettings

VOL_LOOKBACK = 2016
VOL_MIN_HISTORY = 504
ATR_LENGTH = 14
TREND_BARS = 12  # 1h bars
TOUCH_WINDOWS = 3
HOUR_S = 3600
FEATURE_COLUMNS = ["vol_pct", "vol_bucket", "htf_trend", "trend_rel"]


class FeatureSource:
    """vol_pct and htf_trend at any decision_ts, from the bars closed by then.

    The series are computed once over the whole candle frame; a bar's value depends only on
    that bar and the ones before it, and a bar closed by decision_ts holds only candles with
    ts < decision_ts, so a lookup reads nothing from the decision on.
    """

    def __init__(self, candles_1m: pd.DataFrame, duration: str):
        bars = resample(candles_1m, duration)
        self._close_ts = bars["close_ts"].to_numpy(dtype="int64")
        self._vol_pct = _vol_percentiles(bars)
        hourly = resample(candles_1m, "1h")
        self._hour_close_ts = hourly["close_ts"].to_numpy(dtype="int64")
        self._hour_closes = hourly["close"].to_numpy(dtype="float64")

    def vol_pct(self, decision_ts: int) -> float:
        last = int(self._close_ts.searchsorted(decision_ts, side="right")) - 1
        return float(self._vol_pct[last]) if last >= 0 else float("nan")

    def htf_trend(self, decision_ts: int) -> int:
        last = int(self._hour_close_ts.searchsorted(decision_ts, side="right")) - 1
        if last < TREND_BARS:
            return 0
        return int(np.sign(self._hour_closes[last] - self._hour_closes[last - TREND_BARS]))


def _vol_percentiles(bars: pd.DataFrame) -> np.ndarray:
    high = bars["high"].to_numpy(dtype="float64")
    low = bars["low"].to_numpy(dtype="float64")
    close = bars["close"].to_numpy(dtype="float64")
    relative = atr_series(high, low, close, ATR_LENGTH) / close
    out = np.full(len(relative), np.nan)
    for i in range(len(relative)):
        if np.isnan(relative[i]):
            continue
        previous = relative[max(0, i - VOL_LOOKBACK) : i]
        previous = previous[~np.isnan(previous)]
        if len(previous) >= VOL_MIN_HISTORY:
            out[i] = np.count_nonzero(previous <= relative[i]) / len(previous)
    return out


def vol_bucket(p: float) -> str:
    if np.isnan(p):
        return "unknown"
    if p < 1 / 3:
        return "low"
    if p < 2 / 3:
        return "mid"
    return "high"


def trend_rel(trend: int, direction: int) -> str:
    if trend == 0:
        return "flat"
    return "with" if trend == direction else "against"


def warmup_s(duration: str) -> int:
    return max((VOL_LOOKBACK + ATR_LENGTH + 1) * WINDOW_S[duration], (TREND_BARS + 1) * HOUR_S)


def add_features(bets: pd.DataFrame, s: BacktestSettings, cache_dir: Path) -> pd.DataFrame:
    """A copy of bets plus vol_pct, vol_bucket, htf_trend and trend_rel."""
    out = bets.copy()
    if bets.empty:
        out["vol_pct"] = pd.Series(dtype="float64")
        out["vol_bucket"] = pd.Series(dtype="object")
        out["htf_trend"] = pd.Series(dtype="int64")
        out["trend_rel"] = pd.Series(dtype="object")
        return out

    # imported here because backtest itself reads TOUCH_WINDOWS from this module
    from po3bt.sim.backtest import SYMBOLS

    decisions = bets["decision_ts"].to_numpy(dtype="int64")
    start_ts = int(decisions.min()) - warmup_s(s.duration)
    candles = load_1m(SYMBOLS[s.asset], start_ts, int(decisions.max()), cache_dir)
    source = FeatureSource(candles, s.duration)
    out["vol_pct"] = [source.vol_pct(int(ts)) for ts in decisions]
    out["vol_bucket"] = [vol_bucket(p) for p in out["vol_pct"]]
    out["htf_trend"] = np.array([source.htf_trend(int(ts)) for ts in decisions], dtype="int64")
    out["trend_rel"] = [
        trend_rel(int(t), int(d)) for t, d in zip(out["htf_trend"], bets["dir"])
    ]
    return out
