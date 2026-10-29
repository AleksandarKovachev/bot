"""NY cycle clock and cycle ids: a port of the indicator's Pine v6 SMT setup (ICT PO3, lines 1126-1136 and 2688-2705).

Every id is computed from the bar's OPEN time in America/New_York, so the clock follows DST.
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
# The Pine input defaults (i_smt_*).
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


def runs_on(cycle: str, tf_secs: int) -> bool:
    # Pine: c_ok = chart_mins <= min_ok[ci], with chart_mins = timeframe.in_seconds() / 60.
    return tf_secs / 60 <= MIN_OK_MINUTES[CYCLES.index(cycle)]


def mfo_of(ts: int) -> int:
    # Pine mfo (L1136): minutes from 19:00 NY, the session clock of the SESS and AM/PM brackets.
    local = datetime.fromtimestamp(ts, tz=NY)
    ny_mins = local.hour * 60 + local.minute
    return ny_mins - _SESSION_ROLL_MINS if ny_mins >= _SESSION_ROLL_MINS else ny_mins + 300


def cycle_ids(ts: int) -> tuple[int, ...]:
    local = datetime.fromtimestamp(ts, tz=NY)
    yr = local.year
    mo = local.month
    wk = local.isocalendar().week
    ny_mins = local.hour * 60 + local.minute
    # Minutes from 19:00 NY.
    mfo = ny_mins - _SESSION_ROLL_MINS if ny_mins >= _SESSION_ROLL_MINS else ny_mins + 300
    # Days from 1970-01-01 to the NY calendar date; equals Pine's floor(timestamp(NY, ...) / 86400000).
    day_key = local.date().toordinal() - _EPOCH_ORDINAL
    sess_day = day_key + 1 if ny_mins >= _SESSION_ROLL_MINS else day_key
    am_pm = 0 if 720 <= mfo < 990 else 1 if 990 <= mfo < 1260 else -1
    sess = 0 if mfo < 450 else 1 if mfo < 720 else 2 if mfo < 1260 else -1
    return (
        mfo // 3 + sess_day * 500 + yr * 200000,
        mfo // 10 + sess_day * 200 + yr * 80000,
        mfo // 30 + sess_day * 100 + yr * 40000,
        mfo // 90 + sess_day * 20 + yr * 8000,
        am_pm + sess_day * 10 + yr * 4000,
        sess + sess_day * 10 + yr * 4000,
        sess_day + yr * 400,
        wk + yr * 60,
        mo + yr * 20,
        math.ceil(mo / 3.0) + yr * 10,
        yr,
    )


def cycle_id_matrix(ts: np.ndarray) -> np.ndarray:
    # Vectorised cycle_ids: row i equals cycle_ids(ts[i]).
    seconds = np.asarray(ts, dtype=np.int64)
    local = pd.to_datetime(seconds, unit="s", utc=True).tz_convert(NY)
    wall_secs = local.tz_localize(None).values.astype("datetime64[s]").astype(np.int64)
    day_key = wall_secs // 86400
    ny_mins = wall_secs % 86400 // 60
    yr = local.year.to_numpy(dtype=np.int64)
    mo = local.month.to_numpy(dtype=np.int64)
    wk = local.isocalendar().week.to_numpy(dtype=np.int64)
    after_roll = ny_mins >= _SESSION_ROLL_MINS
    mfo = np.where(after_roll, ny_mins - _SESSION_ROLL_MINS, ny_mins + 300)
    sess_day = np.where(after_roll, day_key + 1, day_key)
    am_pm = np.where((mfo >= 720) & (mfo < 990), 0, np.where((mfo >= 990) & (mfo < 1260), 1, -1))
    sess = np.where(mfo < 450, 0, np.where(mfo < 720, 1, np.where(mfo < 1260, 2, -1)))
    ids = np.empty((len(seconds), NC), dtype=np.int64)
    ids[:, 0] = mfo // 3 + sess_day * 500 + yr * 200000
    ids[:, 1] = mfo // 10 + sess_day * 200 + yr * 80000
    ids[:, 2] = mfo // 30 + sess_day * 100 + yr * 40000
    ids[:, 3] = mfo // 90 + sess_day * 20 + yr * 8000
    ids[:, 4] = am_pm + sess_day * 10 + yr * 4000
    ids[:, 5] = sess + sess_day * 10 + yr * 4000
    ids[:, 6] = sess_day + yr * 400
    ids[:, 7] = wk + yr * 60
    ids[:, 8] = mo + yr * 20
    ids[:, 9] = (mo + 2) // 3 + yr * 10
    ids[:, 10] = yr
    return ids
