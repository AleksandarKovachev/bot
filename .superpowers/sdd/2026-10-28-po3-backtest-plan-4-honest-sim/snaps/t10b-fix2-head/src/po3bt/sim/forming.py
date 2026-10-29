from dataclasses import dataclass
from typing import Self

import numpy as np
import pandas as pd

MINUTE_SECS = 60


@dataclass(frozen=True)
class MinuteArrays:
    ts: np.ndarray
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray

    @classmethod
    def from_frame(cls, df_1m: pd.DataFrame) -> Self:
        """Extract the sorted 1m candles' columns once, for repeated forming_bar calls."""
        return cls(
            ts=df_1m["ts"].to_numpy(dtype="int64"),
            open=df_1m["open"].to_numpy(dtype="float64"),
            high=df_1m["high"].to_numpy(dtype="float64"),
            low=df_1m["low"].to_numpy(dtype="float64"),
            close=df_1m["close"].to_numpy(dtype="float64"),
        )


@dataclass(frozen=True)
class PartialBar:
    ts: int
    open: float
    high: float
    low: float
    close: float
    n_minutes: int
    closed: bool


def forming_bar(m: MinuteArrays, tf_secs: int, decision_ts: int) -> PartialBar | None:
    """The timeframe bar being formed at decision_ts, from the 1m candles that ended by then.

    The bar is the epoch-aligned one holding the last minute before decision_ts, aggregated
    over its minutes with ts < decision_ts, so a candle still running at the decision never
    leaks in. It equals the last bar resample gives on the candles truncated to ts <
    decision_ts. closed is True when the bar ends exactly at decision_ts, i.e. it is complete.

    Missing minutes stay gaps (n_minutes counts the ones present) and the result is None when
    none is present. decision_ts must be a whole minute.
    """
    if decision_ts % MINUTE_SECS:
        raise ValueError(f"decision_ts must be a multiple of {MINUTE_SECS}, got {decision_ts}")
    bar_ts = (decision_ts - MINUTE_SECS) // tf_secs * tf_secs
    first = int(m.ts.searchsorted(bar_ts, side="left"))
    end = int(m.ts.searchsorted(decision_ts, side="left"))
    if first >= end:
        return None
    return PartialBar(
        ts=bar_ts,
        open=float(m.open[first]),
        high=float(m.high[first:end].max()),
        low=float(m.low[first:end].min()),
        close=float(m.close[end - 1]),
        n_minutes=end - first,
        closed=bar_ts + tf_secs == decision_ts,
    )
