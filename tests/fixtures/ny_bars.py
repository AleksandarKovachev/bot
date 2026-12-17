"""1m bars on New York wall-clock times, for the Sweeper and Matrix tests."""

from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from po3bt.timeutil import NY


def ny(day: str, hhmm: str) -> int:
    return int(datetime.strptime(f"{day} {hhmm}", "%Y-%m-%d %H:%M").replace(tzinfo=NY).timestamp())


def trading_days(*days: str, price: float = 100.0) -> pd.DataFrame:
    """Flat 1m bars of each trading day: 18:00 NY the evening before to 17:00 NY."""
    blocks = []
    for day in days:
        end = ny(day, "17:00")
        start = ny((date.fromisoformat(day) - timedelta(days=1)).isoformat(), "18:00")
        blocks.append(np.arange(start, end, 60, dtype=np.int64))
    ts = np.concatenate(blocks)
    return pd.DataFrame({"ts": ts, "open": price, "high": price + 0.25, "low": price - 0.25,
                         "close": price})  # fmt: skip


def put(bars: pd.DataFrame, day: str, hhmm: str, high=None, low=None, close=None,
        open=None) -> None:  # noqa: A002 - the bar's open
    i = int(np.flatnonzero(bars["ts"].to_numpy() == ny(day, hhmm))[0])
    for col, value in (("open", open), ("high", high), ("low", low), ("close", close)):
        if value is not None:
            bars.loc[i, col] = value
