"""True opens, open-high / open-low candles and opening gaps: a port of ICT PO3 Streamlined v28.1
"True Opens", "OPEN-HIGH / OPEN-LOW BALLOONS" and "OPENING GAPS (NWOG / NDOG)" (L2161-2465).

True opens, the level in force at each bar:
- 00:00: the open of the first bar of each New York calendar day, whatever its time (Pine
  g_new_day). The data's first bar starts a day too, so data that begins mid-day takes that bar's
  open, and on a CFD the Sunday 17:00 NY bar holds it until Monday 00:00.
- 09:30: the open of the first bar at or after 09:30 NY of a day (a 1h chart takes the 10:00 bar).
  It holds until the next day's 09:30 and is unknown before the first one.
- C.O.: the open of the current 90-minute cycle, counted from NY midnight (00:00, 01:30, 03:00 ...);
  a new day also starts one.
- W.O. / M.O. / Y.O.: the open of the current exchange week / month / year. Pine reads them from the
  higher timeframe with lookahead, which is safe for an open: it is fixed from the period's first
  bar on. Without that feed the open of the data's first period is unknown, unless the data's first
  bar opens exactly at the period's start.

Exchange periods follow the instrument's daily bars, as in htf_levels: UTC days for crypto; for CFDs
and FX the trading day that opens at 17:00 New York and belongs to the next calendar date, so a week
opens on Sunday 17:00 NY and a month on the evening before its first trading date.

TMU's Opening Lines, which PO3 says it draws 1:1, differ: TMU takes the 00:00 open only within about
a bar of midnight, counts the C.O. slots from 02:30 NY (02:30 to 16:00 only) and holds the W.O. seen
at its NY week start. This module follows PO3.

OH/OL: a period candle that closed up is an OL (opened low), one that closed down an OH (opened
high), an unchanged one a doji. It is clean (+-2, Pine's star) when the open also sits in the outer
third of the range: (open - low) / range <= 0.33 for an OL, (high - open) / range <= 0.33 for an OH.
The periods are the exchange Day / Week / Month and the sessions Asia 19:00-02:30, London
02:30-07:00 and NY <ny_open>-16:00 NY. The data's first, partial period is skipped. A period is
classified on the first bar after it, and the forming one on every bar with that bar's close.

Opening gaps: the first bar of a new exchange week opens an NWOG between the previous bar's close
and its own open; the first bar of a new exchange day opens an NDOG the same way, unless it is the
week's first bar and NWOGs are on (the NWOG is that gap). Zero-size gaps are skipped. Pine keeps
the newest four of each type and never deletes one when price trades through it, so no fill is
tracked.
"""

import math
import operator
from bisect import bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike

from po3bt.timeutil import NY

DAY_S = 86_400
WEEK_S = 7 * DAY_S
MONTH_S = 2_628_003  # Pine timeframe.in_seconds("M")
PERIODS = ("D", "W", "M", "Y")
OHL_PERIOD_S = {"D": DAY_S, "W": WEEK_S, "M": MONTH_S}
SESSION_MAX_TF_S = 14_400  # L2356: Session OH/OL runs on charts up to 4h
SESSIONS = ("Asia", "London", "NY")  # L2360: session ids 0, 1, 2
NY_OPENS = {"07:00": 720, "08:30": 810, "09:30": 870}  # L2358: minutes from 19:00 NY
OHL_OUTER_THIRD = 0.33  # L2169-2170
OHL_KEEP = {"D": 5, "W": 4, "M": 3, "session": 3}  # balloons Pine keeps (L2335-2339, L2380)
MAX_GAPS = 4  # L1030 i_max_gap: the newest N gaps of each type stay on the chart

_CFD_DAY_SHIFT_S = 7 * 3600  # 17:00 NY + 7 h = 00:00 of the trading day's date
_NY_0930_MIN = 570
_CYCLE_MIN = 90
_SESSION_ROLL_MIN = 1140  # 19:00 NY


@dataclass(frozen=True)
class PeriodCandle:
    period: str  # D | W | M | Asia | London | NY
    start_ts: int  # the period's first bar: the balloon's candle
    confirmed_ts: int  # the first bar after the period, where Pine classifies it
    open: float
    high: float
    low: float
    close: float
    kind: int  # ohl_kind: 2 clean OL, 1 OL, 0 doji, -1 OH, -2 clean OH


@dataclass(frozen=True)
class OhlTrack:
    closed: tuple[PeriodCandle, ...]  # oldest first
    live: pd.Series  # per bar, Int8: ohl_kind of the forming period at its close, NA when none


@dataclass(frozen=True)
class OpeningGap:
    kind: str  # NWOG | NDOG
    ts: int  # the first bar of the new exchange week / day; the gap is known from its open on
    prev_close: float  # the last close before the break
    open: float
    top: float
    bottom: float
    ce: float  # consequent encroachment: the midpoint


def _ny_wall(ts: np.ndarray) -> np.ndarray:
    # NY wall-clock seconds since 1970-01-01: // DAY_S is the NY date, % DAY_S the time of day.
    local = pd.to_datetime(ts, unit="s", utc=True).tz_convert(NY)
    return local.tz_localize(None).to_numpy().astype("datetime64[s]").astype(np.int64)


def _starts(keys: np.ndarray) -> np.ndarray:
    # True where a bar's key differs from the previous bar's; bar 0 always starts.
    out = np.ones(len(keys), dtype=bool)
    out[1:] = keys[1:] != keys[:-1]
    return out


def _previous(values: np.ndarray, first: int) -> np.ndarray:
    # values[i - 1], and `first` for bar 0 (Pine nz(x[1], first)).
    out = np.empty_like(values)
    out[:1] = first
    out[1:] = values[:-1]
    return out


def _latest(
    event: np.ndarray, opens: np.ndarray, ts: np.ndarray
) -> tuple[np.ndarray, pd.arrays.IntegerArray]:
    # The open and ts of the latest bar <= i where event is True; NaN / NA before the first.
    at = np.maximum.accumulate(np.where(event, np.arange(len(event)), -1))
    known = at >= 0
    when = np.where(known, ts[at], 0).astype(np.int64)
    return np.where(known, opens[at], np.nan), pd.arrays.IntegerArray(when, ~known)


def period_keys(ts: np.ndarray, period: str, crypto: bool = False) -> np.ndarray:
    """The exchange period of each bar open time (unix seconds) as int64: "D" a day number, "W" ISO
    year * 100 + ISO week, "M" year * 100 + month, "Y" the year. Pine's timeframe.change and
    request.security periods: a key change is a new period."""
    if period not in PERIODS:
        raise ValueError(f"unknown period {period!r}, expected one of {list(PERIODS)}")
    seconds = np.asarray(ts, dtype=np.int64)
    day = (seconds if crypto else _ny_wall(seconds) + _CFD_DAY_SHIFT_S) // DAY_S
    if period == "D":
        return day
    dates = pd.to_datetime(day, unit="D")
    if period == "W":
        iso = dates.isocalendar()
        return iso["year"].to_numpy(dtype=np.int64) * 100 + iso["week"].to_numpy(dtype=np.int64)
    year = dates.year.to_numpy(dtype=np.int64)
    return year * 100 + dates.month.to_numpy(dtype=np.int64) if period == "M" else year


def true_opens(bars: pd.DataFrame, crypto: bool = False) -> pd.DataFrame:
    """The true opens in force at each bar, indexed like bars.

    For midnight (00:00 NY), ny930 (09:30 NY), cycle (C.O.), week, month and year: <name>_open, and
    <name>_ts = the bar it came from (Int64, NA while unknown). above_midnight = the close is above
    the midnight open (the day's premium side).
    """
    ts = bars["ts"].to_numpy(dtype=np.int64)
    opens = bars["open"].to_numpy(dtype=float)
    wall = _ny_wall(ts)
    ny_min = wall % DAY_S // 60  # Pine ny_mins (L1134)
    new_day = _starts(wall // DAY_S)  # Pine g_new_day (L1138)
    events = {
        "midnight": new_day,  # L2192-2193
        # L2189: the first bar at / after 09:30, or a day's first bar when that is later.
        "ny930": (ny_min >= _NY_0930_MIN) & ((_previous(ny_min, 0) < _NY_0930_MIN) | new_day),
        "cycle": _starts(ny_min // _CYCLE_MIN) | new_day,  # L2190-2191
    }
    # L2179-2181, re-read on the last bar (L2239-2261), so the level is the current period's open.
    # The instant before bar 0 tells whether bar 0 opens its period.
    edge = np.r_[ts[:1] - 1, ts]
    for name, period in (("week", "W"), ("month", "M"), ("year", "Y")):
        keys = period_keys(edge, period, crypto)
        events[name] = keys[1:] != keys[:-1]
    out = pd.DataFrame(index=bars.index)
    for name, event in events.items():
        out[f"{name}_open"], out[f"{name}_ts"] = _latest(event, opens, ts)
    out["above_midnight"] = bars["close"].to_numpy(dtype=float) > out["midnight_open"].to_numpy()
    return out


def ohl_kind(o: ArrayLike, h: ArrayLike, lo: ArrayLike, c: ArrayLike) -> np.ndarray:
    """Pine f_ohl_kind (L2167-2171) on scalars or arrays: 2 = clean OL (closed up, opened in the
    lower third), 1 = OL (closed up), 0 = doji, -1 = OH (closed down), -2 = clean OH (closed down,
    opened in the upper third). int(ohl_kind(...)) for one candle."""
    o, h, lo, c = (np.asarray(x, dtype=float) for x in (o, h, lo, c))
    rng = h - lo
    with np.errstate(divide="ignore", invalid="ignore"):
        lo_open = (rng > 0) & ((o - lo) / rng <= OHL_OUTER_THIRD)
        hi_open = (rng > 0) & ((h - o) / rng <= OHL_OUTER_THIRD)
    up = np.where(lo_open, 2, 1)
    down = np.where(hi_open, -2, -1)
    return np.where(c > o, up, np.where(c < o, down, 0)).astype(np.int8)


def _track(
    bars: pd.DataFrame, keys: np.ndarray, name_of: Callable[[int], str | None]
) -> OhlTrack:
    # The period tracker (L2091-2107) and the session walk (L2372-2386): a period is a run of bars
    # with one key. It counts when it has a name and did not start on bar 0 (pp_full, ohs_full).
    # A closed period's close is its last bar's (close[1] on the change bar, L2094).
    ts = bars["ts"].to_numpy(dtype=np.int64)
    op, hi, lo, cl = (bars[col].to_numpy(dtype=float) for col in ("open", "high", "low", "close"))
    starts = _starts(keys)
    seg = np.cumsum(starts) - 1
    first = np.flatnonzero(starts)
    names = [name_of(int(keys[a])) for a in first]
    full = np.array([a > 0 and name is not None for a, name in zip(first, names)], dtype=bool)
    run_hi = pd.Series(hi).groupby(seg).cummax().to_numpy()
    run_lo = pd.Series(lo).groupby(seg).cummin().to_numpy()
    kinds = ohl_kind(op[first][seg], run_hi, run_lo, cl)  # live: f_ohl_live (L2315-2323)
    live = pd.Series(pd.arrays.IntegerArray(kinds, ~full[seg]), index=bars.index, name="ohl")
    closed = tuple(
        PeriodCandle(names[k], int(ts[a]), int(ts[b]), float(op[a]), float(run_hi[b - 1]),
                     float(run_lo[b - 1]), float(cl[b - 1]), int(kinds[b - 1]))
        for k, (a, b) in enumerate(zip(first[:-1], first[1:]))
        if full[k]
    )  # fmt: skip
    return OhlTrack(closed, live)


def period_ohl(bars: pd.DataFrame, period: str, tf_secs: int, crypto: bool = False) -> OhlTrack:
    """OH/OL of the exchange Day, Week or Month (L2325-2339). Off (nothing closed, live all NA)
    unless the period is longer than the chart's timeframe tf_secs (L2326)."""
    if period not in OHL_PERIOD_S:
        raise ValueError(f"unknown period {period!r}, expected one of {list(OHL_PERIOD_S)}")
    on = tf_secs < OHL_PERIOD_S[period]
    keys = period_keys(bars["ts"].to_numpy(dtype=np.int64), period, crypto)
    return _track(bars, keys, lambda _key: period if on else None)


def session_ohl(bars: pd.DataFrame, tf_secs: int, ny_open: str = "09:30") -> OhlTrack:
    """OH/OL of the Asia, London and NY sessions (L2341-2388); 07:00 to ny_open and 16:00-19:00 NY
    are no session.

    Sessions are cut by the session id alone (Pine compares only it, L2377). Pine walks sub-bars of
    gcd(chart minutes, 30) minutes (L2357) so that each session opens on its exact bar: pass bars of
    that size (the chart's own when its minutes divide 30, 30m bars for a 1h chart). tf_secs is the
    chart's timeframe: off above 4h.
    """
    if ny_open not in NY_OPENS:
        raise ValueError(f"unknown ny_open {ny_open!r}, expected one of {list(NY_OPENS)}")
    ny_min = _ny_wall(bars["ts"].to_numpy(dtype=np.int64)) % DAY_S // 60
    mfo = np.where(ny_min >= _SESSION_ROLL_MIN, ny_min - _SESSION_ROLL_MIN, ny_min + 300)
    nyo = NY_OPENS[ny_open]
    sid = np.select([mfo < 450, mfo < 720, mfo < nyo, mfo < 1260], [0, 1, -1, 2], -1)  # L2359
    on = tf_secs <= SESSION_MAX_TF_S
    return _track(bars, sid, lambda key: SESSIONS[key] if on and key >= 0 else None)


def _gap(kind: str, ts: int, prev_close: float, open_: float) -> OpeningGap | None:
    # Pine f_new_gap (L2416-2426): an unknown or zero-size gap is skipped.
    if math.isnan(prev_close) or math.isnan(open_) or prev_close == open_:
        return None
    top, bottom = max(prev_close, open_), min(prev_close, open_)
    return OpeningGap(kind, ts, prev_close, open_, top, bottom, (top + bottom) / 2.0)


def opening_gaps(
    bars: pd.DataFrame,
    tf_secs: int,
    crypto: bool = False,
    nwog: bool = True,
    ndog: bool = True,
) -> list[OpeningGap]:
    """Every NWOG and NDOG of the bars, oldest first (L2442-2455). NWOGs need an intraday or daily
    chart, NDOGs an intraday one (tf_secs). The chart keeps the newest MAX_GAPS of each type: see
    gaps_in_force."""
    ts = bars["ts"].to_numpy(dtype=np.int64)
    op = bars["open"].to_numpy(dtype=float)
    cl = bars["close"].to_numpy(dtype=float)
    new_day = _starts(period_keys(ts, "D", crypto))  # timeframe.change("D") (L2405)
    new_week = _starts(period_keys(ts, "W", crypto))
    intraday = tf_secs < DAY_S
    nwog_on = nwog and (intraday or (tf_secs % DAY_S == 0 and tf_secs < WEEK_S))
    out = []
    for i in np.flatnonzero(new_day | new_week):
        if i == 0:
            continue  # bar_index > 0: no previous close
        kinds = []
        if nwog_on and new_week[i]:
            kinds.append("NWOG")
        if ndog and intraday and new_day[i] and not (new_week[i] and nwog):
            kinds.append("NDOG")
        for kind in kinds:
            gap = _gap(kind, int(ts[i]), float(cl[i - 1]), float(op[i]))
            if gap is not None:
                out.append(gap)
    return out


def gaps_in_force(
    gaps: Sequence[OpeningGap], ts: int, kind: str, keep: int = MAX_GAPS
) -> list[OpeningGap]:
    """Pine's stack of one kind at the bar ts (L2420-2424): the newest `keep` gaps formed at or
    before ts, newest first. gaps: as opening_gaps returns them (oldest first)."""
    out: list[OpeningGap] = []
    i = bisect_right(gaps, ts, key=operator.attrgetter("ts")) - 1
    while i >= 0 and len(out) < keep:
        if gaps[i].kind == kind:
            out.append(gaps[i])
        i -= 1
    return out


def event_horizon(newer: OpeningGap, older: OpeningGap) -> float | None:
    """ICT's event horizon (L2448-2453, off by default): the middle of the empty space between the
    two newest NWOGs, None when they overlap. Pine draws it only when it keeps two or more gaps."""
    if newer.bottom > older.top:
        return (newer.bottom + older.top) / 2.0
    if older.bottom > newer.top:
        return (older.bottom + newer.top) / 2.0
    return None
