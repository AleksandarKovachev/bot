"""One instrument on one timeframe: closed chart bars plus aligned correlates -> PO3 range and SMT.

The engine steps only CLOSED bars, so a reading equals what the indicator shows once a bar has
closed (Pine barstate.isconfirmed); forming-bar flicker never becomes an alert.
"""

import bisect
import math
from collections.abc import Iterable
from dataclasses import dataclass

from po3bt.indicator.po3 import Po3Tracker, auto_mult, dr_low_for
from po3bt.indicator.smt import SmtEngine, SmtStep
from po3bt.live.config import Instrument
from po3bt.live.events import EventTracker, SmtEvent
from po3bt.live.feeds import Candle

_NAN = math.nan


class Series:
    """The closed candles of one symbol on one timeframe, by bar open."""

    def __init__(self) -> None:
        self.ts: list[int] = []
        self.bars: dict[int, Candle] = {}

    def add(self, candles: Iterable[Candle]) -> int:
        """Keep the complete candles; returns how many bar opens were new."""
        added = 0
        for candle in candles:
            if not candle.complete:
                continue
            if candle.ts not in self.bars:
                bisect.insort(self.ts, candle.ts)
                added += 1
            self.bars[candle.ts] = candle
        return added

    def last_ts(self) -> int | None:
        return self.ts[-1] if self.ts else None

    def value_at(self, ts: int) -> Candle | None:
        """The bar at ts, else the last one before it: a gap carries the last value forward."""
        i = bisect.bisect_right(self.ts, ts)
        return self.bars[self.ts[i - 1]] if i else None


@dataclass(frozen=True)
class Step:
    bar: Candle
    po3: float
    dr_low: float
    dr_range: float
    dr_changed: bool
    smt: SmtStep | None
    events: list[SmtEvent]


class Pipeline:
    def __init__(
        self, inst: Instrument, tf: str, tf_secs: int, cycles: frozenset[str], tol_pct: float
    ):
        self.inst = inst
        self.tf = tf
        self.tf_secs = tf_secs
        self._po3 = Po3Tracker(tf_secs, mintick=inst.mintick, kind=inst.kind)
        n_corr = len(inst.correlates)
        inverted = [c.inverted for c in inst.correlates]
        self.smt = (
            SmtEngine(tf_secs, n_corr, cycles, tol_pct, inverted, inst.kind == "crypto")
            if n_corr
            else None
        )
        self._events = EventTracker([c.short for c in inst.correlates])
        self.last_ts: int | None = None
        self.last: Step | None = None
        self._partition: int | None = None

    def symbols(self) -> list[str]:
        return [self.inst.symbol, *(c.symbol for c in self.inst.correlates)]

    def ready_ts(self, series: dict[str, Series]) -> int | None:
        """The last chart bar every LIVE correlate also has. A correlate more than two bars behind
        the chart counts as closed (a market holiday): its last bar is carried forward."""
        upto = series[self.inst.symbol].last_ts()
        if upto is None:
            return None
        for corr in self.inst.correlates:
            last = series[corr.symbol].last_ts()
            if last is not None and last >= upto - 2 * self.tf_secs:
                upto = min(upto, last)
        return upto

    def process(self, series: dict[str, Series]) -> list[Step]:
        """Step every chart bar after the last processed one, up to ready_ts."""
        upto = self.ready_ts(series)
        if upto is None:
            return []
        chart = series[self.inst.symbol]
        start = 0 if self.last_ts is None else bisect.bisect_right(chart.ts, self.last_ts)
        steps = []
        for ts in chart.ts[start:]:
            if ts > upto:
                break
            steps.append(self._step(chart.bars[ts], series))
            self.last_ts = ts
        if steps:
            self.last = steps[-1]
        return steps

    def _step(self, bar: Candle, series: dict[str, Series]) -> Step:
        po3 = self._po3.update(bar.high, bar.low, bar.close)
        mult = auto_mult(bar.close, self.inst.kind)
        dr_low = dr_low_for(bar.close, po3, mult)
        partition = math.floor(bar.close * mult / po3)
        changed = self._partition is not None and partition != self._partition
        self._partition = partition
        smt, events = None, []
        if self.smt is not None:
            values = [series[c.symbol].value_at(bar.ts) for c in self.inst.correlates]
            highs = [_NAN if v is None else v.high for v in values]
            lows = [_NAN if v is None else v.low for v in values]
            smt = self.smt.step(bar.ts, bar.high, bar.low, bar.close, highs, lows)
            events = self._events.update(bar.ts, smt, self.smt.diverging)
        return Step(bar, po3, dr_low, po3 / mult, changed, smt, events)
