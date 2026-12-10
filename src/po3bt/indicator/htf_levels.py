"""HTF level SMT (Year / Quarter / Month): a port of ICT SMT Cycles v29.6 "HTF level SMT".

For each of the last n COMPLETED periods of a type, the high and the low of the chart and of each
correlate are compared. A level is TAKEN when a later period (the current one included) went
beyond it. SMT = the chart took a level and a correlate did not take its own level of the same
period, or the other way round. An inverted correlate (a dollar index) is compared on its
opposite side. The oldest period in the data began before it, so it is partial and never used.

Periods follow the instrument's daily bars: UTC days for crypto, and for CFDs / FX the trading
day that opens at 17:00 New York (it belongs to the next calendar date). "recent" keeps only the
SMTs taken in the current or the previous period of the type (the latest take when several sides
took it), like the indicator's default "Show: Recent". A level is taken once, by the FIRST later period beyond it,
so a level gold swept long ago stays an old SMT however often price trades there again.

near_levels gives the almost-SMTs of v29.8 (dotted "SMT?"): a level nobody has taken, where
exactly one of the chart and a correlate came within near_pct % of its own level in the current
(to-date) period. It becomes an SMT if the near side takes it and the other stays away.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from po3bt.timeutil import NY

PERIODS = ("Y", "Q", "M")  # the indicator's order, so merged tags read "2025+Q3-25+Sep 25"
_CFD_DAY_SHIFT_S = 7 * 3600  # 17:00 NY + 7 h = 00:00 of the trading day's date
_MONTHS = "JanFebMarAprMayJunJulAugSepOctNovDec"


@dataclass(frozen=True)
class PeriodHL:
    key: int  # year * 100 + month / quarter, or the year
    first_ts: int
    high: float
    low: float
    high_ts: int
    low_ts: int


@dataclass(frozen=True)
class NearLevel:
    period: str
    tag: str
    side: str  # high | low
    level: float
    level_ts: int
    who: tuple[str, ...]  # the correlates with exactly one side near
    chart_near: tuple[bool, ...]  # per correlate in who: the chart (True) or it is the near side
    end_ts: int  # the chart's extreme in the current period: the dotted line's end
    end_price: float


@dataclass(frozen=True)
class LevelSmt:
    period: str  # Y | Q | M
    tag: str  # "2025" | "Q3-25" | "Sep 25"; merged levels join theirs with "+"
    side: str  # high | low
    level: float
    level_ts: int  # the bar that printed the level
    chart_took: bool  # True: the chart took it and the correlates in who did not; False: reverse
    who: tuple[str, ...]  # the diverging correlates
    end_ts: int  # the chart's extreme in the period of the most recent take: the line's end
    end_price: float


def _local(ts: int, crypto: bool) -> datetime:
    if crypto:
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    return datetime.fromtimestamp(ts + _CFD_DAY_SHIFT_S, tz=NY)


def period_key(ts: int, period: str, crypto: bool) -> int:
    local = _local(ts, crypto)
    if period == "Y":
        return local.year
    if period == "Q":
        return local.year * 100 + (local.month + 2) // 3
    if period == "M":
        return local.year * 100 + local.month
    raise ValueError(f"unknown period {period!r}, expected one of {list(PERIODS)}")


def period_tag(key: int, period: str) -> str:
    if period == "Y":
        return str(key)
    year, part = divmod(key, 100)
    yy = f"{year % 100:02d}"
    return f"Q{part}-{yy}" if period == "Q" else f"{_MONTHS[(part - 1) * 3 : part * 3]} {yy}"


def periods(frame: pd.DataFrame, period: str, crypto: bool, asof_ts: int) -> list[PeriodHL]:
    """The periods of the bars opening before asof_ts, oldest first (the last one is to date)."""
    bars = frame[frame["ts"] < asof_ts]
    if len(bars) == 0:
        return []
    ts = bars["ts"].to_numpy(dtype=np.int64)
    highs = bars["high"].to_numpy(dtype=float)
    lows = bars["low"].to_numpy(dtype=float)
    keys = np.array([period_key(int(t), period, crypto) for t in ts])
    out = []
    starts = np.flatnonzero(np.r_[True, keys[1:] != keys[:-1]])
    for a, b in zip(starts, np.r_[starts[1:], len(ts)]):
        hi, lo = a + int(highs[a:b].argmax()), a + int(lows[a:b].argmin())
        out.append(PeriodHL(int(keys[a]), int(ts[a]), float(highs[hi]), float(lows[lo]),
                            int(ts[hi]), int(ts[lo])))  # fmt: skip
    return out


def _take_at(values: Sequence[float], up: bool) -> list[int]:
    # Pine f_take_at, newest first (index 0 = to date): for period k the first later period
    # (k-1 ... 0) beyond its level, -1 when none is. A NaN (no data) never takes nor is taken.
    out = [-1] * len(values)
    for k in range(1, len(values)):
        for j in range(k - 1, -1, -1):
            if (values[j] > values[k]) if up else (values[j] < values[k]):
                out[k] = j
                break
    return out


def _tables(chart, correlates, asof_ts, period, n_back, crypto, inverted):
    # The chart's periods newest first, the oldest (partial) key and, per side (up first), the
    # chart's takes and each correlate's levels on the chart's periods (NaN = no data) and takes.
    seen = periods(chart, period, crypto, asof_ts)
    chart_p = seen[::-1][: n_back + 1]
    if len(chart_p) < 2:
        return chart_p, None, []
    inv = [bool(x) for x in inverted] + [False] * (len(correlates) - len(inverted))
    corr_by_key = [
        {p.key: p for p in periods(frame, period, crypto, asof_ts)} for frame in correlates
    ]
    sides = []
    for up in (True, False):
        chart_take = _take_at([p.high if up else p.low for p in chart_p], up)
        corr = []
        for by_key, inverted_k in zip(corr_by_key, inv):
            own_up = up != inverted_k
            values = [math.nan if (c := by_key.get(p.key)) is None else c.high if own_up else c.low
                      for p in chart_p]  # fmt: skip
            corr.append((values, _take_at(values, own_up), own_up))
        sides.append((up, chart_take, corr))
    return chart_p, seen[0].key, sides


def _gap(values: Sequence[float], k: int, up: bool) -> float:
    # The fraction of level values[k] still between it and the current period's values[0].
    level, now = values[k], values[0]
    if math.isnan(level) or math.isnan(now) or level == 0:
        return math.nan
    return (level - now) / level if up else (now - level) / level


def level_smts(
    chart: pd.DataFrame,
    correlates: Sequence[pd.DataFrame],
    shorts: Sequence[str],
    asof_ts: int,
    period: str,
    n_back: int,
    crypto: bool = False,
    inverted: Sequence[bool] = (),
    recent: bool = True,
) -> list[LevelSmt]:
    """The HTF level SMTs of one period type as of asof_ts (bars opening before it count).

    chart: daily or finer bars (ts, high, low); finer bars only place the line's ends on the
    exact bar instead of the day. correlates: bars of any timeframe up to a day, in the order of
    shorts. A correlate without data for a period is left out of that period's SMT.
    """
    chart_p, oldest_seen, sides = _tables(
        chart, correlates, asof_ts, period, n_back, crypto, inverted
    )
    out = []
    for up, chart_take, corr in sides:
        for k in range(1, len(chart_p)):
            if chart_p[k].key == oldest_seen:  # partial: it began before the data
                continue
            took = chart_take[k] >= 0
            last = chart_take[k] if took else math.inf
            who = []
            for short, (values, takes, _) in zip(shorts, corr):
                if not math.isnan(values[k]) and (takes[k] >= 0) != took:
                    who.append(short)
                    if takes[k] >= 0:
                        last = min(last, takes[k])
            if not who or (recent and last > 1):
                continue
            last = int(last)  # finite: the chart or a correlate in who took the level
            p, end = chart_p[k], chart_p[last]
            out.append(LevelSmt(
                period, period_tag(p.key, period), "high" if up else "low",
                p.high if up else p.low, p.high_ts if up else p.low_ts, took, tuple(who),
                end.high_ts if up else end.low_ts, end.high if up else end.low,
            ))  # fmt: skip
    return out


def near_levels(
    chart: pd.DataFrame,
    correlates: Sequence[pd.DataFrame],
    shorts: Sequence[str],
    asof_ts: int,
    period: str,
    n_back: int,
    near_pct: float,
    crypto: bool = False,
    inverted: Sequence[bool] = (),
) -> list[NearLevel]:
    """The almost-SMTs of one period type as of asof_ts (see the module notes); none when
    near_pct is 0. Like Pine, a level with an SMT, or one the chart took, is never near."""
    if near_pct < 0:
        raise ValueError(f"near_pct must be >= 0, got {near_pct}")
    if near_pct == 0:
        return []
    chart_p, oldest_seen, sides = _tables(
        chart, correlates, asof_ts, period, n_back, crypto, inverted
    )
    limit = near_pct / 100
    out = []
    for up, chart_take, corr in sides:
        chart_values = [p.high if up else p.low for p in chart_p]
        for k in range(1, len(chart_p)):
            listed = [(short, values, own_up) for short, (values, takes, own_up)
                      in zip(shorts, corr) if not math.isnan(values[k])]  # fmt: skip
            taken = [takes[k] >= 0 for values, takes, _ in corr if not math.isnan(values[k])]
            if chart_p[k].key == oldest_seen or chart_take[k] >= 0 or any(taken):
                continue
            chart_gap = _gap(chart_values, k, up)
            who, chart_near = [], []
            for short, values, own_up in listed:
                gap = _gap(values, k, own_up)
                if not math.isnan(chart_gap) and not math.isnan(gap):
                    if (chart_gap <= limit) != (gap <= limit):
                        who.append(short)
                        chart_near.append(chart_gap <= limit)
            if not who:
                continue
            p, now = chart_p[k], chart_p[0]
            out.append(NearLevel(
                period, period_tag(p.key, period), "high" if up else "low",
                p.high if up else p.low, p.high_ts if up else p.low_ts, tuple(who),
                tuple(chart_near), now.high_ts if up else now.low_ts, now.high if up else now.low,
            ))  # fmt: skip
    return out


def merge_levels(levels: Sequence[LevelSmt], mintick: float) -> list[LevelSmt]:
    """One SMT per line: the same side, level (within half a tick), line end and correlates.
    Pass Year, Quarter, Month in that order so the tags read "2025+Q3-25+Sep 25"."""
    merged: list[LevelSmt] = []
    for level in levels:
        for i, m in enumerate(merged):
            same = (m.side == level.side and abs(m.level - level.level) <= mintick * 0.5
                    and m.end_ts == level.end_ts and m.who == level.who)  # fmt: skip
            if same:
                merged[i] = replace(m, tag=f"{m.tag}+{level.tag}")
                break
        else:
            merged.append(level)
    return merged
