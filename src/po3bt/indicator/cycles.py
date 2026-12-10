"""NY cycle clock and cycle ids: a port of the SMT setup of the ICT SMT Cycles indicator (v29.8).

Every id is computed from the bar's OPEN time in America/New_York, so the clock follows DST. An id
only has to change exactly at its cycle's boundary, because the engine compares it with the
previous bar's. sess_day is the bar's trading day as an absolute day number, so the 3M ... D ids
carry no year term (v27.11 added the calendar year, which split every intraday window and the Day
window at 00:00 NY on Jan 1). The Week, Month, Quarter and Year ids are those of the trading day,
not of the open's calendar date (v29.8), and the Week uses the ISO week-year, so a week that
starts in December keeps its id on Jan 1.

The trading day: crypto rolls at 19:00 NY (Asia opens the next day). Other markets (crypto=False)
follow OANDA's day, which opens at 17:00 NY, so the Monday session that opens on Sunday is
Monday's; a weekend trading day joins the Monday. Pine reads time_tradingday for them, the
chart's own daily candles, which is OANDA's 17:00 NY day on OANDA symbols.
"""

import math
from datetime import date, datetime

import numpy as np
import pandas as pd

from po3bt.timeutil import NY

# The index in CYCLES is Pine's `ci`.
CYCLES: tuple[str, ...] = ("3M", "10M", "30M", "90M", "AM/PM", "SESS", "D", "W", "M", "Q", "Y")
NC = 11
# Pine min_ok (L2693): a cycle runs only where the chart bar is at most this many minutes.
MIN_OK_MINUTES: tuple[int, ...] = (2, 5, 15, 30, 60, 60, 1440, 10080, 43200, 131040, 525600)
# The cycles the backtester runs: the v27.11 Pine input defaults (i_smt_*). ICT SMT Cycles v29.x
# turns 3m and 10m off by default; tick them for a parity export (docs/parity.md).
DEFAULT_CYCLES = frozenset({"3M", "10M", "30M", "90M", "AM/PM", "SESS", "D", "W"})
# The longest window of each cycle, in seconds; used for warm-up.
CYCLE_SPAN_S: dict[str, int] = {
    "3M": 180,
    "10M": 600,
    "30M": 1800,
    "90M": 5400,
    "AM/PM": 86400,
    "SESS": 86400,
    "D": 86400,
    "W": 604800,
    "M": 2678400,
    "Q": 7948800,
    "Y": 31622400,
}

_EPOCH_ORDINAL = date(1970, 1, 1).toordinal()
_SESSION_ROLL_MINS = 1140  # 19:00 NY
_CFD_DAY_SHIFT_S = 7 * 3600  # 17:00 NY + 7 h = 00:00 of the trading day's date


def runs_on(cycle: str, tf_secs: int) -> bool:
    # Pine: c_ok = chart_mins <= min_ok[ci], with chart_mins = timeframe.in_seconds() / 60.
    return tf_secs / 60 <= MIN_OK_MINUTES[CYCLES.index(cycle)]


def mfo_of(ts: int) -> int:
    # Pine mfo (L1136): minutes from 19:00 NY, the session clock of the SESS and AM/PM brackets.
    local = datetime.fromtimestamp(ts, tz=NY)
    ny_mins = local.hour * 60 + local.minute
    return ny_mins - _SESSION_ROLL_MINS if ny_mins >= _SESSION_ROLL_MINS else ny_mins + 300


def _weekend_to_monday(day: int) -> int:
    # Pine (v29.8): a non-crypto trading day on a Sunday / Saturday joins the next Monday.
    weekday = (day + 4) % 7  # 0 = Sunday; 1970-01-01 was a Thursday
    return day + 1 if weekday == 0 else day + 2 if weekday == 6 else day


def trading_day(ts: int, crypto: bool = True) -> int:
    """Days from 1970-01-01 to the trading day of the bar opening at ts (see the module notes)."""
    if crypto:
        local = datetime.fromtimestamp(ts, tz=NY)
        day_key = local.date().toordinal() - _EPOCH_ORDINAL
        return day_key + 1 if local.hour * 60 + local.minute >= _SESSION_ROLL_MINS else day_key
    shifted = datetime.fromtimestamp(ts + _CFD_DAY_SHIFT_S, tz=NY)
    return _weekend_to_monday(shifted.date().toordinal() - _EPOCH_ORDINAL)


def cycle_ids(ts: int, crypto: bool = True) -> tuple[int, ...]:
    local = datetime.fromtimestamp(ts, tz=NY)
    ny_mins = local.hour * 60 + local.minute
    # Minutes from 19:00 NY.
    mfo = ny_mins - _SESSION_ROLL_MINS if ny_mins >= _SESSION_ROLL_MINS else ny_mins + 300
    sess_day = trading_day(ts, crypto)
    day = date.fromordinal(sess_day + _EPOCH_ORDINAL)
    yr = day.year
    mo = day.month
    iso = day.isocalendar()
    am_pm = 0 if 720 <= mfo < 990 else 1 if 990 <= mfo < 1260 else -1
    sess = 0 if mfo < 450 else 1 if mfo < 720 else 2 if mfo < 1260 else -1
    # The slot multipliers stay above the slot count per day: 480, 144, 48, 16, 3, 4.
    return (
        mfo // 3 + sess_day * 500,
        mfo // 10 + sess_day * 200,
        mfo // 30 + sess_day * 100,
        mfo // 90 + sess_day * 20,
        am_pm + sess_day * 10,
        sess + sess_day * 10,
        sess_day,
        iso.week + iso.year * 60,
        mo + yr * 20,
        math.ceil(mo / 3.0) + yr * 10,
        yr,
    )


def _wall_secs(seconds: np.ndarray) -> np.ndarray:
    local = pd.to_datetime(seconds, unit="s", utc=True).tz_convert(NY)
    return local.tz_localize(None).values.astype("datetime64[s]").astype(np.int64)


def cycle_id_matrix(ts: np.ndarray, crypto: bool = True) -> np.ndarray:
    # Vectorised cycle_ids: row i equals cycle_ids(ts[i], crypto).
    seconds = np.asarray(ts, dtype=np.int64)
    wall_secs = _wall_secs(seconds)
    ny_mins = wall_secs % 86400 // 60
    after_roll = ny_mins >= _SESSION_ROLL_MINS
    mfo = np.where(after_roll, ny_mins - _SESSION_ROLL_MINS, ny_mins + 300)
    if crypto:
        sess_day = np.where(after_roll, wall_secs // 86400 + 1, wall_secs // 86400)
    else:
        day = _wall_secs(seconds + _CFD_DAY_SHIFT_S) // 86400
        weekday = (day + 4) % 7
        sess_day = day + np.where(weekday == 0, 1, np.where(weekday == 6, 2, 0))
    days = pd.DatetimeIndex(sess_day.astype("datetime64[D]"))
    yr = days.year.to_numpy(dtype=np.int64)
    mo = days.month.to_numpy(dtype=np.int64)
    iso = days.isocalendar()
    wk = iso["week"].to_numpy(dtype=np.int64)
    wk_yr = iso["year"].to_numpy(dtype=np.int64)
    am_pm = np.where((mfo >= 720) & (mfo < 990), 0, np.where((mfo >= 990) & (mfo < 1260), 1, -1))
    sess = np.where(mfo < 450, 0, np.where(mfo < 720, 1, np.where(mfo < 1260, 2, -1)))
    ids = np.empty((len(seconds), NC), dtype=np.int64)
    ids[:, 0] = mfo // 3 + sess_day * 500
    ids[:, 1] = mfo // 10 + sess_day * 200
    ids[:, 2] = mfo // 30 + sess_day * 100
    ids[:, 3] = mfo // 90 + sess_day * 20
    ids[:, 4] = am_pm + sess_day * 10
    ids[:, 5] = sess + sess_day * 10
    ids[:, 6] = sess_day
    ids[:, 7] = wk + wk_yr * 60
    ids[:, 8] = mo + yr * 20
    ids[:, 9] = (mo + 2) // 3 + yr * 10
    ids[:, 10] = yr
    return ids
