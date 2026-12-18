"""Projected + Engineered liquidity: a port of ICT PO3 Streamlined v28.1 (L1842-2157), with v28.3.

Resting highs and lows, each offered on the chart bar where the indicator learns it:
- a session (Projected, L2014-2073): the high and low of each Asia / London / NY window, judged by
  the New York time of the bar's open, offered on the first bar after the window. A session the
  data starts inside is offered as it is.
- a period (Projected, L2075-2110): the previous Day / Week / Month high and low of the exchange's
  own periods (UTC for crypto, the 17:00 New York trading day for CFDs and FX), offered on the
  first bar of the next period. The period of the first bar is partial and never offered, even
  when the data starts on its open (Pine: pp_full = bar_index > 0). Day needs an intraday chart,
  Week a chart below 1W, Month (off by default) a chart below 1M.
- a swing (Engineered, L2112-2146): a 1H / 4H / 1D pivot with swing_strength HTF bars on each side,
  on HTF bars built from the chart's own bars; a TF below the chart's is not used. Pine reads
  ta.pivothigh(...)[1] through request.security with lookahead off, so a swing whose right side
  closed with HTF bar k registers on the last chart bar of HTF bar k + 1 (as on historical bars).

Every offer is judged on the dealing range of the bar it is offered on (level_class, L1858): on the
PO3 band grid, repeated every DR, a high that reached its band's mid (a low that reached it from
above) was respected and is dropped; short of the mid it is kept as projected in a level, inside
no band as projected outside every level, the strongest magnet.

One price is one level per side (within half a tick, L1865): a session / period offer at a stored
projected level adds its tag there; at a stored swing it absorbs the swing, whose tags move to the
new level (L1893-1928). A swing at a projected level tags it; the same swing seen on a higher TF
tags the swing and raises its rank (L1930-1971). Each store keeps the newest levels per side:
max_per_source x the enabled sources (projected) or max_swings x 3 (engineered); past that the
oldest drops off.

A level is taken by the first bar, from the one it was offered on, whose high is strictly above it
(a low: whose low is strictly below it) (L1973-2012, L2148-2157). v28.2 deletes it then ("taken");
v28.3's sweep states (on by default) move it to a swept store ("swept") until a 15m close beyond
it purges it, the New York trading day ends, or the swept cap drops it.
"""

import math
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

import pandas as pd

from po3bt.indicator.po3 import auto_mult, dr_low_for, po3_series
from po3bt.timeutil import DEFAULT_SESSIONS, NY, ny_minutes

RESPECTED, IN_LEVEL, OUTSIDE = 0, 1, 2
SESSIONS = tuple((name, start, end) for name, (start, end) in DEFAULT_SESSIONS.items())
# PO3 v28.3's Projected Liquidity sessions (NY minutes): Asia from 18:00, NY split in AM / PM.
PO3_SESSIONS = (("Asia", 1080, 150), ("London", 150, 420), ("NY AM", 420, 690),
                ("NY PM", 690, 960))  # fmt: skip
CYCLE_LABELS = ("LO A", "LO M", "LO D", "AM A", "AM M", "AM D", "PM A", "PM M", "PM D")
CYCLES_90 = tuple((label, 150 + 90 * k, 240 + 90 * k) for k, label in enumerate(CYCLE_LABELS))
PERIODS = ("D", "W", "M")
SWING_TFS = ("1H", "4H", "1D")  # Pine registers them lowest first (L2134)
EVENTS = ("added", "tagged", "taken", "capped", "absorbed", "expired", "swept", "purged")
EVENT_COLUMNS = ("ts", "event", "id", "kind", "side", "source", "name", "price", "formed_ts",
                 "period_ts", "added_ts", "cls", "tags", "rank", "end", "end_ts",
                 "state")  # fmt: skip

# Pine L2028-2030: a period is offered on a chart TF below it (timeframe.in_seconds of D / W / M).
_PERIOD_BELOW_S = {"D": 86400, "W": 604800, "M": 2628003}
# Pine L2120-2122: a swing TF is used on a chart TF at or below it; L2136-2146: its rank.
_SWING_S = {"1H": 3600, "4H": 14400, "1D": 86400}
_SWING_RANK = {"1H": 1, "4H": 2, "1D": 3}
_PERIOD_NAMES = {"D": "PD", "W": "PW", "M": "PM"}
_EPOCH_ORDINAL = date(1970, 1, 1).toordinal()
_CFD_DAY_SHIFT_S = 7 * 3600  # 17:00 NY + 7 h = 00:00 of the trading day's date
_CFD_DAY_OPEN_HOUR = 17
_MID_TOL = 0.000001  # Pine L1862, in DR/27 units


def level_class(price: float, is_high: bool, dr_low: float, dr_range: float) -> int:
    """Pine f_lq_class (L1858-1863): RESPECTED, IN_LEVEL or OUTSIDE.

    In units of DR/27 from dr_low, folded into one range: the RH/RL band is 0 +-3 (so 24-27 lies
    below the next boundary), the FCLs 9 and 18 +-1, EQ 13.5 +-1. A high at or above its band's
    mid, or a low at or below it, reached the mid: respected. 1e-6 units short still counts.
    """
    u = (price - dr_low) / (dr_range / 27.0)
    u = u - math.floor(u / 27.0) * 27.0
    if u <= 3.0:
        mid = 0.0
    elif u >= 24.0:
        mid = 27.0
    elif abs(u - 9.0) <= 1.0:
        mid = 9.0
    elif abs(u - 13.5) <= 1.0:
        mid = 13.5
    elif abs(u - 18.0) <= 1.0:
        mid = 18.0
    else:
        return OUTSIDE
    reached = u >= mid - _MID_TOL if is_high else u <= mid + _MID_TOL
    return RESPECTED if reached else IN_LEVEL


def trading_date(ts: int, crypto: bool) -> date:
    """The exchange day of a bar (Pine timeframe.change("D"), L2081): the UTC date for crypto; for
    CFDs and FX the trading day that opens at 17:00 New York, dated by the day it ends on."""
    if crypto:
        return date.fromordinal(ts // 86400 + _EPOCH_ORDINAL)
    return datetime.fromtimestamp(ts + _CFD_DAY_SHIFT_S, tz=NY).date()


def _period_key(day: date, period: str) -> int:
    if period == "D":
        return day.toordinal()
    if period == "W":
        return day.toordinal() - day.weekday()
    return day.year * 12 + day.month


def _ny_at(day: date, hour: int) -> int:
    return int(datetime(day.year, day.month, day.day, hour, tzinfo=NY).timestamp())


@dataclass(frozen=True)
class Level:
    id: int  # the order the levels were stored in
    kind: str  # projected | engineered
    side: str  # high | low
    source: str  # what printed it first: a session (Asia | London | NY AM | NY PM), a 90m cycle
    # (LO A ... PM D), 30m, D | W | M, or a swing TF 1H | 4H | 1D
    price: float
    formed_ts: int  # the bar that made the extreme; a swing: its HTF bar's open (Pine time[lb+1])
    period_ts: int  # the first bar of its session / period (the date label); a swing: formed_ts
    added_ts: int  # the bar it was offered and stored on: known from that bar's close
    cls: int  # IN_LEVEL (dashed) or OUTSIDE (solid), on the dealing range of added_ts
    tags: tuple[str, ...]  # every source that printed it, source first: ("NY", "D")
    rank: int = 0  # engineered: the highest swing TF that saw it (1H 1, 4H 2, 1D 3)
    end: str | None = None  # taken | capped | absorbed | expired | purged: why it left
    end_ts: int | None = None
    state: str = "untapped"  # v28.3 sweep states: untapped | swept (a wick beyond it)

    @property
    def name(self) -> str:
        """PDH / PWL / PMH, "Asia High", "NY Low", "4H Swing High"."""
        if self.source in _PERIOD_NAMES:
            return _PERIOD_NAMES[self.source] + ("H" if self.side == "high" else "L")
        word = "High" if self.side == "high" else "Low"
        if self.kind == "engineered":
            return f"{self.source} Swing {word}"
        return f"{self.source} {word}"

    @property
    def taken_ts(self) -> int | None:
        return self.end_ts if self.end == "taken" else None


@dataclass(frozen=True)
class LiquidityEvent:
    ts: int  # the chart bar it happened on
    event: str  # one of EVENTS
    level: Level  # the level after the event


@dataclass(frozen=True)
class LiquidityCfg:
    """The liquidity inputs at their Pine defaults (L887-889, L1039-1089)."""

    projected: bool = True  # i_on_sl
    sessions: tuple[tuple[str, int, int], ...] = PO3_SESSIONS  # i_sl_*: name, NY start, end
    cycles: bool = False  # v28.3 "90m Cycles": LO A ... PM D from 02:30 NY
    candles_30m: int = 0  # v28.3 "30m Candles": live for this many newer candles (0 = off)
    states: bool = True  # v28.3 "Sweep States": a wick sweeps, a purge-TF close beyond purges
    purge_tf_s: int = 900  # the purge timeframe (15m)
    swept_cap: int = 6  # swept levels kept per kind and side (30m levels not counted)
    nearest_only: bool = True  # v28.3 "Nearest Only (D / W / M)": drawing, see visible_levels
    day: bool = True  # i_pl_day
    week: bool = True  # i_pl_week
    month: bool = False  # i_pl_mon
    max_per_source: int = 8  # i_max_sl
    engineered: bool = True  # i_on_el
    swing_tfs: tuple[str, ...] = SWING_TFS  # i_el_use_1h / 4h / 1d
    swing_strength: int = 5  # i_el_lb, in HTF bars
    max_swings: int = 6  # i_max_el

    def __post_init__(self):
        if self.candles_30m < 0 or self.swept_cap < 1 or self.purge_tf_s < 60:
            raise ValueError("candles_30m >= 0, swept_cap >= 1 and purge_tf_s >= 60 required")
        unknown = sorted(set(self.swing_tfs) - set(SWING_TFS))
        if unknown:
            raise ValueError(f"unknown swing_tfs {unknown}, expected some of {list(SWING_TFS)}")


DEFAULT_CFG = LiquidityCfg()


@dataclass(slots=True)
class _Extremes:
    high: float
    low: float
    high_ts: int
    low_ts: int
    open_ts: int

    def add(self, ts: int, high: float, low: float) -> None:
        if high > self.high:
            self.high, self.high_ts = high, ts
        if low < self.low:
            self.low, self.low_ts = low, ts


class _Session:
    """Pine L2041-2073 for one window: its extremes and the bars that made them."""

    def __init__(self, name: str, start: int, end: int):
        self.name = name
        self._start = start
        self._end = end
        self._running: _Extremes | None = None

    def update(self, minutes: int, ts: int, high: float, low: float) -> _Extremes | None:
        """The finished session on the first bar after its window."""
        if self._start > self._end:
            inside = minutes >= self._start or minutes < self._end
        else:
            inside = self._start <= minutes < self._end
        if not inside:
            done, self._running = self._running, None
            return done
        if self._running is None:
            self._running = _Extremes(high, low, ts, ts, ts)
        else:
            self._running.add(ts, high, low)
        return None


class _Candles30:
    """v28.3 "30m Candles": each finished 30m candle (UTC-aligned = New York half hours), offered
    on the first bar of a later candle with the time it expires: when `n` newer candles have
    finished or its session ends, whichever is first. A candle that closes with its session is
    not offered (it would expire on the bar it appears)."""

    def __init__(self, n: int, sessions: Sequence[tuple[str, int, int]]):
        self._n = n
        self._sessions = sessions
        self._key: int | None = None
        self._running: _Extremes | None = None

    def update(self, ts: int, high: float, low: float) -> tuple[_Extremes, int] | None:
        key = ts // 1800
        if key == self._key and self._running is not None:
            self._running.add(ts, high, low)
            return None
        done, done_key = self._running, self._key
        self._key, self._running = key, _Extremes(high, low, ts, ts, ts)
        if done is None or done_key is None:
            return None
        open_ts = done_key * 1800
        close_ts = open_ts + 1800
        expires = close_ts + self._n * 1800
        minutes = ny_minutes(open_ts)
        for _, start, end in self._sessions:
            inside = (minutes >= start or minutes < end) if start > end else start <= minutes < end
            if inside:
                end_ts = open_ts + ((end - minutes) % 1440) * 60
                if end_ts <= close_ts:
                    return None
                expires = min(expires, end_ts)
                break
        return done, expires


class _Period:
    """Pine f_pl_period (L2091-2107) for one of D / W / M."""

    def __init__(self):
        self._key: int | None = None
        self._running = _Extremes(math.nan, math.nan, 0, 0, 0)
        self._full = False

    def update(self, key: int, ts: int, high: float, low: float) -> _Extremes | None:
        """The period that just closed, on the first bar of the next one, when it was full."""
        if key == self._key:
            self._running.add(ts, high, low)
            return None
        done = self._running if self._full else None
        self._full = self._key is not None
        self._key = key
        self._running = _Extremes(high, low, ts, ts, ts)
        return done


@dataclass(slots=True)
class _HtfBar:
    open_ts: int
    end_ts: int
    high: float
    low: float
    partial: bool


def _new(value: float, seen: float) -> float | None:
    # Pine _new_* (L2126-2131): a value, and not the one the previous chart bar saw.
    if math.isnan(value) or value == seen:
        return None
    return value


class _Swings:
    """Pine L2123-2131 for one swing TF, on HTF bars built from the chart's bars.

    An HTF bar closes on the chart bar that reaches its end or, after a gap, on the first chart bar
    of a later one; the first HTF bar is dropped when the data starts after its open. A closed HTF
    bar's value is ta.pivothigh / pivotlow(lb, lb)[1] and time[lb + 1]: the swing whose lb bars on
    the right closed with the HTF bar before it. A chart bar sees the last closed HTF bar's value
    (lookahead off), new only where it changes. Pivots are strict: an equal bar in the window
    denies one. 1H / 4H bars are UTC-aligned like po3bt.data.bars.resample; 1D is the exchange day.
    """

    def __init__(self, tf: str, strength: int, crypto: bool):
        self.tf = tf
        self.rank = _SWING_RANK[tf]
        self._secs = _SWING_S[tf]
        self._lb = strength
        self._cfd_days = tf == "1D" and not crypto
        size = 2 * strength + 2
        self._opens: deque[int] = deque(maxlen=size)
        self._highs: deque[float] = deque(maxlen=size)
        self._lows: deque[float] = deque(maxlen=size)
        self._bar: _HtfBar | None = None
        self._started = False
        self._span_day: date | None = None
        self._span = (0, 0)
        self._seen = (math.nan, math.nan)

    def _span_of(self, ts: int, day: date) -> tuple[int, int]:
        if not self._cfd_days:
            start = ts // self._secs * self._secs
            return start, start + self._secs
        if day != self._span_day:
            self._span_day = day
            opens = _ny_at(day - timedelta(days=1), _CFD_DAY_OPEN_HOUR)
            self._span = (opens, _ny_at(day, _CFD_DAY_OPEN_HOUR))
        return self._span

    def update(
        self, ts: int, close_ts: int, high: float, low: float, day: date
    ) -> tuple[float | None, float | None, int]:
        """The swing high and low that become visible on this chart bar (None: no new one), and
        the open of the swing's HTF bar."""
        start, end = self._span_of(ts, day)
        closed = False
        if self._bar is not None and self._bar.open_ts != start:
            self._close()
            closed = True
        if self._bar is None:
            self._bar = _HtfBar(start, end, high, low, not self._started and ts != start)
            self._started = True
        else:
            self._bar.high = max(self._bar.high, high)
            self._bar.low = min(self._bar.low, low)
        if close_ts >= end:
            self._close()
            closed = True
        if not closed:
            return None, None, 0
        swing_high, swing_low, anchor = self._pivots()
        seen_high, seen_low = self._seen
        self._seen = (swing_high, swing_low)
        return _new(swing_high, seen_high), _new(swing_low, seen_low), anchor

    def _close(self) -> None:
        bar, self._bar = self._bar, None
        if bar is not None and not bar.partial:
            self._opens.append(bar.open_ts)
            self._highs.append(bar.high)
            self._lows.append(bar.low)

    def _pivots(self) -> tuple[float, float, int]:
        # The window is the 2 lb + 1 HTF bars before the one just closed; the pivot is its middle.
        if len(self._highs) < 2 * self._lb + 2:
            return math.nan, math.nan, 0
        c = self._lb
        highs = list(self._highs)[:-1]
        lows = list(self._lows)[:-1]
        top, bottom = highs[c], lows[c]
        sides = [k for k in range(len(highs)) if k != c]
        swing_high = top if all(highs[k] < top for k in sides) else math.nan
        swing_low = bottom if all(lows[k] > bottom for k in sides) else math.nan
        return swing_high, swing_low, self._opens[c]


class LiquidityTracker:
    """The Projected and Engineered stores one closed chart bar at a time (live use);
    liquidity_events runs it over a frame of bars."""

    def __init__(
        self, tf_secs: int, crypto: bool, mintick: float = 0.01, cfg: LiquidityCfg = DEFAULT_CFG
    ):
        self._tf_secs = tf_secs
        self._crypto = crypto
        self._tol = mintick * 0.5
        self._sessions = [_Session(*window) for window in cfg.sessions] if cfg.projected else []
        on = cfg.projected
        self._cycles = [_Session(*window) for window in CYCLES_90] if on and cfg.cycles else []
        self._c30 = _Candles30(cfg.candles_30m, cfg.sessions) if on and cfg.candles_30m else None
        self._expiry: dict[int, int] = {}  # 30m level id -> the bar ts it expires on
        wanted = {"D": cfg.day, "W": cfg.week, "M": cfg.month}
        offered = [p for p in PERIODS if wanted[p] and tf_secs < _PERIOD_BELOW_S[p]]
        self._periods = [(p, _Period()) for p in offered] if cfg.projected else []
        used = [tf for tf in SWING_TFS if tf in cfg.swing_tfs and tf_secs <= _SWING_S[tf]]
        strength = cfg.swing_strength
        self._swings = [_Swings(tf, strength, crypto) for tf in used] if cfg.engineered else []
        n_sources = len(cfg.sessions) + len(self._periods)  # Pine _pl_nsrc (L2031)
        n_sources += (1 if self._cycles else 0) + (1 if self._c30 is not None else 0)
        self._caps = {
            "projected": cfg.max_per_source * max(1, n_sources),
            "engineered": cfg.max_swings * 3,
        }
        # Newest first, like Pine's array.unshift; the dict order is Pine's sweep order (L2151).
        self._stores: dict[tuple[str, str], list[Level]] = {
            (kind, side): [] for kind in ("projected", "engineered") for side in ("high", "low")
        }
        self._swept: dict[tuple[str, str], list[Level]] = {key: [] for key in self._stores}
        self._states = cfg.states
        self._purge_tf_s = cfg.purge_tf_s
        self._swept_cap = cfg.swept_cap
        self._day: date | None = None
        self._next_id = 0
        self._dr = (0.0, 1.0)

    def standing(self) -> list[Level]:
        """The untapped levels standing after the last update, oldest first."""
        return sorted((lv for store in self._stores.values() for lv in store), key=lambda lv: lv.id)

    def swept(self) -> list[Level]:
        """The swept levels (v28.3 sweep states) after the last update, oldest first."""
        return sorted((lv for store in self._swept.values() for lv in store), key=lambda lv: lv.id)

    def update(
        self, ts: int, high: float, low: float, dr_low: float, dr_range: float,
        close: float = math.nan,
    ) -> list[LiquidityEvent]:  # fmt: skip
        """One closed chart bar: a new New York trading day expires yesterday's swept levels;
        sessions, cycles, 30m candles, periods and swings offer what the bar reveals, judged on
        this bar's dealing range; 30m levels past their lifetime expire; the bar sweeps the
        untapped stores, and a purge-timeframe close purges swept levels."""
        self._dr = (dr_low, dr_range)
        events: list[LiquidityEvent] = []
        ny_day = trading_date(ts, False)
        if self._day is not None and ny_day != self._day:
            for store in self._swept.values():
                for level in reversed(store):
                    events.append(LiquidityEvent(ts, "expired",
                                                 replace(level, end="expired", end_ts=ts)))
                    self._expiry.pop(level.id, None)
                store.clear()
        self._day = ny_day
        minutes = ny_minutes(ts) if self._sessions else 0
        for session in self._sessions:
            done = session.update(minutes, ts, high, low)
            if done is not None:
                self._offer_pair(ts, session.name, done, events)
        for cycle in self._cycles:
            done = cycle.update(minutes if self._sessions else ny_minutes(ts), ts, high, low)
            if done is not None:
                self._offer_pair(ts, cycle.name, done, events)
        if self._c30 is not None:
            candle = self._c30.update(ts, high, low)
            if candle is not None:
                first = self._next_id
                self._offer_pair(ts, "30m", candle[0], events)
                for level in self._stores["projected", "high"] + self._stores["projected", "low"]:
                    if level.id >= first and level.tags == ("30m",):  # an absorbed swing: stays
                        self._expiry[level.id] = candle[1]
        day = trading_date(ts, self._crypto)
        for period, tracker in self._periods:
            done = tracker.update(_period_key(day, period), ts, high, low)
            if done is not None:
                self._offer_pair(ts, period, done, events)
        for swings in self._swings:
            swing_high, swing_low, anchor = swings.update(ts, ts + self._tf_secs, high, low, day)
            if swing_high is not None:
                self._register(ts, "high", swing_high, anchor, swings, events)
            if swing_low is not None:
                self._register(ts, "low", swing_low, anchor, swings, events)
        self._expire(ts, events)
        self._sweep(ts, high, low, events)
        if self._states and not math.isnan(close):
            self._purge(ts, close, events)
        return events

    def _purge(self, ts: int, close: float, events: list) -> None:
        # v28.3: the close of a purge-timeframe candle beyond a swept level purges it.
        if self._tf_secs < self._purge_tf_s and (ts + self._tf_secs) % self._purge_tf_s:
            return
        for (_, side), store in self._swept.items():
            kept = []
            for level in reversed(store):
                if close > level.price if side == "high" else close < level.price:
                    self._expiry.pop(level.id, None)
                    events.append(LiquidityEvent(ts, "purged",
                                                 replace(level, end="purged", end_ts=ts)))
                else:
                    kept.append(level)
            store[:] = kept[::-1]

    def _expire(self, ts: int, events: list) -> None:
        # v28.3: a 30m level leaves when its lifetime ends (a level another source tagged stays).
        due = [level_id for level_id, at in self._expiry.items() if at <= ts]
        for level_id in due:
            del self._expiry[level_id]
            for store in (*self._stores.values(), *self._swept.values()):
                for k, level in enumerate(store):
                    if level.id == level_id:
                        events.append(LiquidityEvent(ts, "expired",
                                                     replace(level, end="expired", end_ts=ts)))
                        del store[k]
                        break

    def _find(self, store: list[Level], price: float) -> int:
        # Pine f_lq_find (L1865-1873): the newest stored level at the price, -1 if none.
        for j, level in enumerate(store):
            if abs(level.price - price) <= self._tol:
                return j
        return -1

    def _offer_pair(self, ts: int, source: str, done: _Extremes, events: list) -> None:
        # Pine f_pl_sess (L2037-2040) and the f_pl_period offer (L2096-2099): high, then low.
        self._offer(ts, "high", done.high, done.high_ts, done.open_ts, source, events)
        self._offer(ts, "low", done.low, done.low_ts, done.open_ts, source, events)

    def _offer(self, ts, side, price, formed_ts, period_ts, source, events) -> None:
        # Pine f_pl_add (L1895-1928).
        cls = level_class(price, side == "high", *self._dr)
        if cls == RESPECTED:
            return
        projected = self._stores["projected", side]
        j = self._find(projected, price)
        if j >= 0:
            if source not in projected[j].tags[1:]:
                projected[j] = replace(projected[j], tags=(*projected[j].tags, source))
                events.append(LiquidityEvent(ts, "tagged", projected[j]))
            if source != "30m":
                self._expiry.pop(projected[j].id, None)  # another source keeps it alive
            return
        tags: tuple[str, ...] = (source,)
        swings = self._stores["engineered", side]
        e = self._find(swings, price)
        if e >= 0:
            swing = swings.pop(e)
            tags = (*tags, *swing.tags)
            events.append(LiquidityEvent(ts, "absorbed", replace(swing, end="absorbed", end_ts=ts)))
        level = Level(self._next_id, "projected", side, source, price, formed_ts, period_ts, ts,
                      cls, tags)  # fmt: skip
        self._add(ts, level, events)

    def _register(self, ts, side, price, formed_ts, swings: _Swings, events) -> None:
        # Pine f_el_reg (L1933-1971).
        cls = level_class(price, side == "high", *self._dr)
        if cls == RESPECTED:
            return
        tf = swings.tf
        projected = self._stores["projected", side]
        j = self._find(projected, price)
        if j >= 0:
            if tf not in projected[j].tags:
                projected[j] = replace(projected[j], tags=(*projected[j].tags, tf))
                events.append(LiquidityEvent(ts, "tagged", projected[j]))
            self._expiry.pop(projected[j].id, None)
            return
        store = self._stores["engineered", side]
        e = self._find(store, price)
        if e >= 0:
            old = store[e]
            tags = old.tags if tf in old.tags else (*old.tags, tf)
            store[e] = replace(old, tags=tags, rank=max(old.rank, swings.rank))
            if store[e] != old:
                events.append(LiquidityEvent(ts, "tagged", store[e]))
            return
        level = Level(self._next_id, "engineered", side, tf, price, formed_ts, formed_ts, ts, cls,
                      (tf,), swings.rank)  # fmt: skip
        self._add(ts, level, events)

    def _add(self, ts: int, level: Level, events: list) -> None:
        self._next_id += 1
        store = self._stores[level.kind, level.side]
        store.insert(0, level)
        events.append(LiquidityEvent(ts, "added", level))
        while len(store) > self._caps[level.kind]:
            oldest = store.pop()
            events.append(LiquidityEvent(ts, "capped", replace(oldest, end="capped", end_ts=ts)))

    def _sweep(self, ts: int, high: float, low: float, events: list) -> None:
        # Pine f_pl_maint / f_el_maint (L1979-2012), oldest first; with v28.3's sweep states a
        # wick moves the level to its swept store instead of deleting it.
        for key, store in self._stores.items():
            side = key[1]
            kept = []
            for level in reversed(store):
                if not (high > level.price if side == "high" else low < level.price):
                    kept.append(level)
                elif self._states:
                    swept = replace(level, state="swept")
                    events.append(LiquidityEvent(ts, "swept", swept))
                    self._keep_swept(ts, key, swept, events)
                else:
                    self._expiry.pop(level.id, None)
                    events.append(LiquidityEvent(ts, "taken",
                                                 replace(level, end="taken", end_ts=ts)))
            store[:] = kept[::-1]

    def _keep_swept(self, ts: int, key: tuple[str, str], level: Level, events: list) -> None:
        store = self._swept[key]
        store.insert(0, level)
        counted = [k for k, lv in enumerate(store) if lv.id not in self._expiry]  # not 30m
        if len(counted) > self._swept_cap:
            oldest = store.pop(counted[-1])
            events.append(LiquidityEvent(ts, "capped", replace(oldest, end="capped", end_ts=ts)))


def visible_levels(levels: Sequence[Level], close: float) -> list[Level]:
    """The untapped levels PO3 v28.3 draws with "Nearest Only (D / W / M)": every level whose
    first source is not a period, and per period only the nearest high above the close and the
    nearest low below it."""
    nearest: dict[tuple[str, str], Level] = {}
    for lv in levels:
        if lv.source in PERIODS and (lv.price > close if lv.side == "high" else lv.price < close):
            best = nearest.get((lv.source, lv.side))
            closer = best is None or abs(lv.price - close) < abs(best.price - close)
            if closer:
                nearest[(lv.source, lv.side)] = lv
    keep = {id(lv) for lv in nearest.values()}
    return [lv for lv in levels if lv.source not in PERIODS or id(lv) in keep]


def events_frame(events: Sequence[LiquidityEvent]) -> pd.DataFrame:
    """One row per event, EVENT_COLUMNS: the bar, the event, then the level after it."""
    rows = [(e.ts, e.event, lv.id, lv.kind, lv.side, lv.source, lv.name, lv.price, lv.formed_ts,
             lv.period_ts, lv.added_ts, lv.cls, lv.tags, lv.rank, lv.end, lv.end_ts, lv.state)
            for e in events for lv in (e.level,)]  # fmt: skip
    frame = pd.DataFrame(rows, columns=list(EVENT_COLUMNS))
    ints = ("ts", "id", "formed_ts", "period_ts", "added_ts", "cls", "rank")
    return frame.astype({**{c: "int64" for c in ints}, "price": "float64", "end_ts": "Int64"})


def liquidity_events(
    bars: pd.DataFrame,
    tf_secs: int,
    kind: str = "crypto",
    po3: str | int = "Auto",
    dr_width: str = "Auto",
    mintick: float = 0.01,
    cfg: LiquidityCfg = DEFAULT_CFG,
) -> pd.DataFrame:
    """LiquidityTracker over bars (ts, high, low, close; sorted by ts): every event in Pine's order,
    as events_frame. The dealing range is the PO3 port's (po3_series, dr_low_for, po3 / mult);
    kind "crypto" uses UTC days, every other kind the 17:00 New York trading day."""
    sizes = po3_series(bars, tf_secs, po3, dr_width, mintick, kind).tolist()
    tracker = LiquidityTracker(tf_secs, kind == "crypto", mintick, cfg)
    columns = (bars[c].tolist() for c in ("ts", "high", "low", "close"))
    events: list[LiquidityEvent] = []
    for ts, high, low, close, size in zip(*columns, sizes):
        mult = auto_mult(close, kind)
        events += tracker.update(int(ts), high, low, dr_low_for(close, size, mult), size / mult,
                                 close)  # fmt: skip
    return events_frame(events)


PARITY_COLUMNS = ("ts", "liq_hi", "liq_lo", "liq_swept_hi", "liq_swept_lo")


def parity_frame(
    bars: pd.DataFrame,
    tf_secs: int,
    kind: str,
    dr_low: Sequence[float],
    dr_range: Sequence[float],
    mintick: float = 0.01,
    cfg: LiquidityCfg = DEFAULT_CFG,
) -> pd.DataFrame:
    """PO3 v28.3's liquidity PX plots per bar (bars: ts, high, low, close), on the given dealing
    range (the export's PX dr_low / dr_range): the nearest untapped Projected high and low and
    the number of swept Projected highs and lows, after the bar."""
    tracker = LiquidityTracker(tf_secs, kind == "crypto", mintick, cfg)
    columns = (bars[c].tolist() for c in ("ts", "high", "low", "close"))
    rows = []
    for (ts, high, low, close), lo, size in zip(zip(*columns), dr_low, dr_range):
        tracker.update(int(ts), high, low, lo, size, close)
        highs = [lv.price for lv in tracker._stores["projected", "high"]]
        lows = [lv.price for lv in tracker._stores["projected", "low"]]
        rows.append((int(ts), min(highs) if highs else math.nan, max(lows) if lows else math.nan,
                     len(tracker._swept["projected", "high"]),
                     len(tracker._swept["projected", "low"])))  # fmt: skip
    return pd.DataFrame(rows, columns=list(PARITY_COLUMNS))


def levels_frame(events: pd.DataFrame) -> pd.DataFrame:
    """One row per level in its final state, by id, plus taken_ts: the bar that took it (NA while
    it stands at the end of the data, or when it was capped / absorbed first)."""
    last = events.groupby("id").tail(1).sort_values("id")
    levels = last.drop(columns=["ts", "event"]).reset_index(drop=True)
    levels["taken_ts"] = levels["end_ts"].where(levels["end"] == "taken")
    return levels


def standing_at(events: pd.DataFrame, ts: int) -> pd.DataFrame:
    """The levels standing after the close of the bar at ts, with their tags and rank as of then,
    oldest first: added by then, and not yet taken, capped or absorbed."""
    last = events[events["ts"] <= ts].groupby("id").tail(1)
    alive = last[last["event"].isin(("added", "tagged"))]
    return alive.drop(columns=["ts", "event"]).sort_values("id").reset_index(drop=True)
