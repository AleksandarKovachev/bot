"""1m days that make one Purge & Revert or Sweep Reversal, for the Matrix and parity tests."""

from datetime import datetime, timedelta

import pandas as pd

from fixtures.ny_bars import put, trading_days

DAY = "2026-12-03"


def at(hhmm: str, minutes: int) -> str:
    return (datetime.strptime(hhmm, "%H:%M") + timedelta(minutes=minutes)).strftime("%H:%M")


def purge_day(start: str = "04:10") -> pd.DataFrame:
    """LO A holds H 101 / L 99.0; LO M purges the high at `start` and turns down: the close back
    below 101 (reclaim) at +2, below the run's open 100 (CISD) at +3, below the swing low 99.65
    (MSS) at +4."""
    bars = trading_days("2026-12-02", DAY)
    put(bars, "2026-12-02", "20:00", low=98.0)  # Asia L
    put(bars, DAY, "02:40", low=99.0)  # LO A L
    put(bars, DAY, "03:00", high=101.0)  # LO A H
    put(bars, DAY, "03:10", low=99.6)  # the 03:00 30m candle's low, untaken
    put(bars, DAY, at(start, -5), low=99.65)  # the last swing low before the purge
    rows = [(100.0, 101.5, 99.9, 101.2), (101.2, 101.8, 101.0, 101.4),
            (101.4, 101.5, 100.6, 100.8), (100.8, 100.9, 99.8, 99.9),
            (99.9, 100.0, 99.3, 99.4)]  # fmt: skip
    for k, (o, h, lo, c) in enumerate(rows):
        put(bars, DAY, at(start, k), open=o, high=h, low=lo, close=c)
    return bars


def mirror(bars: pd.DataFrame) -> pd.DataFrame:
    return bars.assign(open=200 - bars["open"], high=200 - bars["low"], low=200 - bars["high"],
                       close=200 - bars["close"])  # fmt: skip


def sweep_day() -> pd.DataFrame:
    """Asia's low 98.0 (Dec. 2 20:00) and high 103 (21:00, the longs' T1); London takes the low
    at 03:00."""
    bars = trading_days("2026-12-02", DAY)
    put(bars, "2026-12-02", "20:00", low=98.0)
    put(bars, "2026-12-02", "21:00", high=103.0)
    return bars


def reversal_day() -> pd.DataFrame:
    """sweep_day, with 03:00 taking Asia's low and 03:12 closing back above it."""
    bars = sweep_day()
    put(bars, DAY, "03:00", open=99.0, high=99.0, low=97.8, close=97.9)
    for minute in range(1, 12):
        put(bars, DAY, f"03:{minute:02d}", open=97.9, high=97.95, low=97.85, close=97.9)
    put(bars, DAY, "03:12", open=97.9, high=98.4, low=97.9, close=98.3)
    return bars
