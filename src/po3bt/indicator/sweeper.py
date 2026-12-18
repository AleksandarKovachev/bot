"""The Liquidity Sweeper: every liquidity level of the 1m bars with its sweep and purge times.

From the "Po43 · The Matrix Unlocked" LIQUIDITY tables and the Matrix Escape Liquidity Sweeper
(data/screenshots/matrix-unlocked/CATALOGUE.md; replayed on our Vantage bars in tests/replay):

- Sessions (New York time): Asia 18:00 (the evening before) to 02:30, London 02:30-07:00,
  NY AM 07:00-11:30, NY PM 11:30-16:00; ready when the session ends.
- The nine 90m cycles from 02:30 (LO A / M / D, AM A / M / D, PM A / M / D).
- The previous trading day (18:00-17:00), the one before (PPD) and the previous week, issued
  fresh each trading day: their "taken" check restarts at 18:00 (the tables show PPD L and PW L
  taken at 18:00).
- The last N finished 30m candles of the session and the 15m swing highs / lows (n bars on
  each side).

A level is swept by the first bar after it is ready that trades beyond it (the tables' green
✓ hh:mm), and purged by the first 15m candle that closes beyond it (a candle closes with the bar
that reaches its end; a candle whose last minute is missing has no close). In between it is "just
swept". The bars are 1m (validated) or any length that divides 30 minutes. Session, cycle and day levels expire at the trading day's end (17:00), 30m candles
after N newer ones or at their session's end. The correlated market's sweeps of the same levels
mark a possible SMT.
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from po3bt.timeutil import NY

SESSIONS = (("Asia", 1080, 150), ("London", 150, 420), ("NY AM", 420, 690), ("NY PM", 690, 960))
CYCLE_LABELS = ("LO A", "LO M", "LO D", "AM A", "AM M", "AM D", "PM A", "PM M", "PM D")
CYCLE_START, CYCLE_MIN = 150, 90
DAY_OPEN, DAY_CLOSE = 18 * 60, 17 * 60  # the trading day: 18:00 the evening before to 17:00
ROWS = ("PD", "PPD", "PW", "Asia", "LO A", "LO M", "London", "LO D", "AM A", "AM M", "AM D",
        "NY AM", "PM A", "PM M", "PM D", "NY PM")  # fmt: skip
TARGET_KINDS = frozenset({"session", "cycle", "day"})
DAY_NAMES = ("PD H", "PD L", "PPD H", "PPD L", "PW H", "PW L")
DayLevels = Mapping[int, Mapping[str, float]]  # trading day -> DAY_NAMES -> price (missing: none)


@dataclass(frozen=True)
class SweeperCfg:
    sessions: tuple[tuple[str, int, int], ...] = SESSIONS  # NY minutes; start > end: evening before
    candles_30m: int = 3  # the screenshots sweep the last 1-3 finished candles of the session
    swing_n: int = 1
    swings: bool = True  # the 15m swing levels (ICT PO3's book has none)

    def __post_init__(self):
        if self.candles_30m < 1 or self.swing_n < 1:
            raise ValueError("candles_30m and swing_n must be at least 1")


@dataclass(frozen=True)
class Level:
    name: str  # "Asia H", "PD L", "LO M H", "30m 05:00 H", "Swing 15 09:00 L", "Failed L"
    kind: str  # session | cycle | day | 30m | swing | failed
    side: int  # +1 a high (buy-side liquidity), -1 a low
    price: float
    price_ts: int  # the bar that printed it
    ready_ts: int  # its window ended: it exists from this bar on
    expires_ts: int
    swept_ts: int  # the first 1m bar in [ready_ts, expires_ts) beyond it; -1 none
    purged_ts: int  # the close of the first 15m candle from ready_ts that closed beyond; -1 none
    day: int  # the trading day's ordinal


def _at(day: date, minute: int) -> int:
    return int(datetime.combine(day, time(minute // 60, minute % 60), tzinfo=NY).timestamp())


def trading_day(ts: np.ndarray) -> np.ndarray:
    """The ordinal of each bar's trading day (18:00 NY opens the next day)."""
    local = pd.to_datetime(ts, unit="s", utc=True).tz_convert(NY) + pd.Timedelta(hours=6)
    return np.array([d.toordinal() for d in local.date], dtype=np.int64)


def check_bar_length(tf_s: int) -> None:
    """The cycles start at 02:30 and the 30m candles on the half hour: the bars must divide 30
    minutes to start and end on those edges."""
    if tf_s <= 0 or 1800 % tf_s:
        raise ValueError(f"the setups need a bar length that divides 30 minutes, got {tf_s}s")


class BarIndex:
    """The bars as arrays, with the 15m closes, to find sweeps and purges. A bar closes the 15m
    candle (keyed by its start) it reaches the end of: for 1m the candle's last minute, for 2m
    the bar that ends at or after the end, for 15m and 30m every bar."""

    def __init__(self, bars: pd.DataFrame, tf_s: int = 60):
        self.ts = bars["ts"].to_numpy(dtype=np.int64)
        self.high = bars["high"].to_numpy(dtype=float)
        self.low = bars["low"].to_numpy(dtype=float)
        self.close = bars["close"].to_numpy(dtype=float)
        key = self.ts // 900 * 900
        closes = (self.ts + tf_s) // 900 > key // 900
        self.c15_ts, self.c15_close = key[closes], self.close[closes]
        self.c15_end = self.ts[closes] + tf_s

    def span(self, lo: int, hi: int) -> tuple[int, int]:
        i0, i1 = np.searchsorted(self.ts, [lo, hi])
        return int(i0), int(i1)

    def first_beyond(self, side: int, price: float, lo: int, hi: int) -> int:
        i0, i1 = self.span(lo, hi)
        hit = self.high[i0:i1] > price if side > 0 else self.low[i0:i1] < price
        return int(self.ts[i0 + int(hit.argmax())]) if hit.any() else -1

    def first_close_beyond(self, side: int, price: float, lo: int, hi: int) -> int:
        j0, j1 = np.searchsorted(self.c15_ts, [lo, hi])
        c = self.c15_close[j0:j1]
        hit = c > price if side > 0 else c < price
        return int(self.c15_end[j0 + int(hit.argmax())]) if hit.any() else -1


def _hhmm(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=NY).strftime("%H:%M")


def sweeper_levels(bars: pd.DataFrame, cfg: SweeperCfg = SweeperCfg(), tf_s: int = 60,
                   day_levels: DayLevels | None = None) -> list[Level]:  # fmt: skip
    """Every level of the bars (ts, high, low, close; sorted), sorted by ready_ts. day_levels
    gives the PD / PPD / PW prices of each trading day (a TradingView export's own values) in
    place of the ones the bars hold; a name it lacks, or a NaN, is no level."""
    check_bar_length(tf_s)
    b = BarIndex(bars, tf_s)
    if len(b.ts) == 0:
        return []
    first = int(b.ts[0])
    days = sorted({int(d) for d in trading_day(b.ts)})
    raw: list[tuple] = []  # (name, kind, side, price, price_ts, ready, expires, day)

    def window(name: str, kind: str, lo: int, hi: int, ready: int, expires: int, day: int,
               spans: Sequence[tuple[int, int]] = ()) -> None:  # fmt: skip
        idx = [np.arange(*b.span(a, z)) for a, z in (spans or [(lo, hi)])]
        idx = np.concatenate(idx) if idx else np.array([], dtype=int)
        if lo < first or len(idx) == 0:
            return
        hi_i, lo_i = idx[b.high[idx].argmax()], idx[b.low[idx].argmin()]
        for side, i, price in ((1, hi_i, b.high[hi_i]), (-1, lo_i, b.low[lo_i])):
            suffix = "H" if side > 0 else "L"
            raw.append((f"{name} {suffix}", kind, side, float(price), int(b.ts[i]), ready, expires,
                        day))  # fmt: skip

    def day_span(d: date) -> tuple[int, int]:
        return _at(d - timedelta(days=1), DAY_OPEN), _at(d, DAY_CLOSE)

    for k, ordinal in enumerate(days):
        d = date.fromordinal(ordinal)
        open_ts, close_ts = day_span(d)
        for name, start, end in cfg.sessions:
            lo = _at(d - timedelta(days=1) if start > end else d, start)
            window(name, "session", lo, _at(d, end), _at(d, end), close_ts, ordinal)
        bounds = [(_at(d - timedelta(days=1) if s > e else d, s), _at(d, e))
                  for _, s, e in cfg.sessions]  # fmt: skip
        for c, label in enumerate(CYCLE_LABELS):
            lo = _at(d, CYCLE_START + CYCLE_MIN * c)
            hi = _at(d, CYCLE_START + CYCLE_MIN * (c + 1))
            window(label, "cycle", lo, hi, hi, close_ts, ordinal)
        if day_levels is not None:
            for name in DAY_NAMES:
                price = day_levels.get(ordinal, {}).get(name, math.nan)
                if not math.isnan(price):
                    raw.append((name, "day", 1 if name.endswith("H") else -1, float(price), -1,
                                open_ts, close_ts, ordinal))  # fmt: skip
        else:
            for back, name in ((1, "PD"), (2, "PPD")):
                if k - back >= 0:
                    lo, hi = day_span(date.fromordinal(days[k - back]))
                    window(name, "day", lo, hi, open_ts, close_ts, ordinal)
            monday = ordinal - d.weekday()
            prev_week = [p for p in days if monday - 7 <= p < monday]
            if prev_week:
                spans = [day_span(date.fromordinal(p)) for p in prev_week]
                lo = _at(date.fromordinal(monday - 8), DAY_OPEN)  # the previous week's Sunday open
                window("PW", "day", lo, spans[-1][1], open_ts, close_ts, ordinal, spans)
        for t in range(open_ts, close_ts, 1800):
            end = next((hi for lo, hi in bounds if lo <= t < hi), close_ts)
            expires = min(t + 1800 * (cfg.candles_30m + 1), end)
            window(f"30m {_hhmm(t)}", "30m", t, t + 1800, t + 1800, expires, ordinal)
        if cfg.swings:
            raw.extend(_swings(b, open_ts, close_ts, cfg.swing_n, ordinal, first))
    out = [Level(*r[:7], b.first_beyond(r[2], r[3], r[5], r[6]),
                 b.first_close_beyond(r[2], r[3], r[5], r[6]), r[7]) for r in raw]  # fmt: skip
    return sorted(out, key=lambda lv: lv.ready_ts)


def _swings(b: BarIndex, open_ts: int, close_ts: int, n: int, day: int, first: int) -> list[tuple]:
    starts = np.arange(max(open_ts, first // 900 * 900), close_ts, 900)
    hi = np.full(len(starts), math.nan)
    lo = np.full(len(starts), math.nan)
    at_hi = np.zeros(len(starts), dtype=np.int64)
    at_lo = np.zeros(len(starts), dtype=np.int64)
    for j, t in enumerate(starts):
        i0, i1 = b.span(int(t), int(t) + 900)
        if i1 > i0:
            hi[j], lo[j] = b.high[i0:i1].max(), b.low[i0:i1].min()
            at_hi[j] = b.ts[i0 + int(b.high[i0:i1].argmax())]
            at_lo[j] = b.ts[i0 + int(b.low[i0:i1].argmin())]
    out = []
    for j in range(n, len(starts) - n):
        before, after = slice(j - n, j), slice(j + 1, j + n + 1)
        if np.isnan(hi[j - n : j + n + 1]).any():
            continue
        ready = int(starts[j + n]) + 900
        name = f"Swing 15 {_hhmm(int(starts[j]))}"
        if hi[j] > hi[before].max() and hi[j] >= hi[after].max():
            out.append((f"{name} H", "swing", 1, float(hi[j]), int(at_hi[j]), ready, close_ts,
                        day))  # fmt: skip
        if lo[j] < lo[before].min() and lo[j] <= lo[after].min():
            out.append((f"{name} L", "swing", -1, float(lo[j]), int(at_lo[j]), ready, close_ts,
                        day))  # fmt: skip
    return out


def level_state(level: Level, ts: int, tf_s: int = 60) -> str:
    """The level's state once the bar opening at ts has closed: "" (not ready or expired),
    "untapped", "just swept" (traded beyond) or "purged" (a 15m candle closed beyond)."""
    if ts < level.ready_ts or ts >= level.expires_ts:
        return ""
    if 0 <= level.purged_ts <= ts + tf_s:
        return "purged"
    if 0 <= level.swept_ts <= ts:
        return "just swept"
    return "untapped"


def untaken(levels: Sequence[Level], ts: int, side: int,
            kinds: frozenset[str] = TARGET_KINDS) -> list[Level]:  # fmt: skip
    """The levels of a side that stand after the bar at ts: ready, not expired, not swept,
    nearest to price first (highs ascending, lows descending)."""
    out = [lv for lv in levels if lv.side == side and lv.kind in kinds
           and lv.ready_ts <= ts < lv.expires_ts and not 0 <= lv.swept_ts <= ts]  # fmt: skip
    return sorted(out, key=lambda lv: lv.price * side)


PAIRED_KINDS = frozenset({"session", "cycle", "day", "30m"})


def correlate_sweeps(chart: Sequence[Level], correlates: Sequence[Sequence[Level]],
                     inverted: Sequence[bool] = ()) -> list[tuple[int, ...]]:  # fmt: skip
    """Per chart level: each correlate's swept_ts of the same window's level (same kind, row and
    ready_ts; the opposite side for an inverted correlate), -1 when it has none or it was not
    swept. Swings and failed levels have no counterpart."""
    books = []
    for k, levels in enumerate(correlates):
        flip = -1 if k < len(inverted) and inverted[k] else 1
        books.append({(lv.kind, lv.name[:-2], lv.ready_ts, lv.side * flip): lv.swept_ts
                      for lv in levels if lv.kind in PAIRED_KINDS})  # fmt: skip
    return [tuple(book.get((lv.kind, lv.name[:-2], lv.ready_ts, lv.side), -1)
                  if lv.kind in PAIRED_KINDS else -1 for book in books)
            for lv in chart]  # fmt: skip


def smt_mark(level: Level, corr_swept: tuple[int, ...], ts: int) -> str:
    """After the bar at ts: "chart" when the chart swept the level and a correlate has not (a
    possible SMT), "correlate" when a correlate swept it and the chart has not, else ""."""
    if not corr_swept:
        return ""
    swept = [0 <= t <= ts for t in corr_swept]
    if 0 <= level.swept_ts <= ts:
        return "chart" if not all(swept) else ""
    return "correlate" if any(swept) else ""


def nearest_only(levels: Sequence[Level]) -> list[Level]:
    """Levels sorted nearest first, with only the first (the nearest) PD / PPD / PW level kept:
    the untaken daily and weekly levels show, and serve as targets, one per side."""
    out, seen_day = [], False
    for lv in levels:
        if lv.kind == "day":
            if seen_day:
                continue
            seen_day = True
        out.append(lv)
    return out


def liquidity_table(levels: Sequence[Level], as_of: int) -> pd.DataFrame:
    """The Po43 LIQUIDITY rows of as_of's trading day: high / low and the time each was taken
    before as_of (-1: still untaken)."""
    day = int(trading_day(np.array([as_of]))[0])
    rows: dict[str, dict] = {}
    for lv in levels:
        if lv.day != day or lv.kind not in TARGET_KINDS or lv.ready_ts > as_of:
            continue
        side = "high" if lv.side > 0 else "low"
        taken = lv.swept_ts if 0 <= lv.swept_ts < as_of else -1
        rows.setdefault(lv.name[:-2], {})[side] = (lv.price, taken)
    out = []
    for row in ROWS:
        if row in rows and len(rows[row]) == 2:
            (hi, hi_t), (lo, lo_t) = rows[row]["high"], rows[row]["low"]
            out.append((row, hi, hi_t, lo, lo_t))
    return pd.DataFrame(out, columns=["row", "high", "high_taken_ts", "low", "low_taken_ts"])


def cycle_frame(bars: pd.DataFrame) -> pd.DataFrame:
    """Per bar: its 90m cycle's start (cycle_ts, -1 outside 02:30-16:00 NY), label, and the
    previous cycle's high / low on the same day (pch / pcl, NaN for LO A)."""
    ts = bars["ts"].to_numpy(dtype=np.int64)
    local = pd.to_datetime(ts, unit="s", utc=True).tz_convert(NY)
    minute = np.asarray(local.hour * 60 + local.minute)
    inside = (minute >= CYCLE_START) & (minute < CYCLE_START + CYCLE_MIN * len(CYCLE_LABELS))
    slot = np.where(inside, (minute - CYCLE_START) // CYCLE_MIN, -1)
    cycle_ts = np.where(inside, ts - ((minute - CYCLE_START) % CYCLE_MIN) * 60 - ts % 60, -1)
    label = np.where(inside, np.array(CYCLE_LABELS + ("",))[slot], "")
    frame = pd.DataFrame({"cycle_ts": cycle_ts, "label": label, "slot": slot,
                          "high": bars["high"].to_numpy(dtype=float),
                          "low": bars["low"].to_numpy(dtype=float)})  # fmt: skip
    day = np.array([d.toordinal() for d in local.date], dtype=np.int64)
    frame["day"] = day
    ext = frame[inside].groupby(["day", "slot"]).agg(h=("high", "max"), l=("low", "min"))
    prev = pd.MultiIndex.from_arrays([day, slot - 1])
    found = ext.reindex(prev)
    pch = np.where(inside & (slot > 0), found["h"].to_numpy(dtype=float), math.nan)
    pcl = np.where(inside & (slot > 0), found["l"].to_numpy(dtype=float), math.nan)
    return pd.DataFrame({"cycle_ts": cycle_ts, "label": label, "pch": pch, "pcl": pcl},
                        index=bars.index)  # fmt: skip
