"""FVG, inverted FVG (iFVG) and SMR: a port of ICT PO3 Streamlined v28.1, sections "FVG / iFVG"
(L1550-1747) and "SMR" (L1748-1841). Computations only: boxes, labels, opacity and right edges
are drawing and are not ported.

FVG (L1551-1552). Bar i closes a bull gap when low[i] > high[i-2] and the middle candle closed up
(close > open): bottom high[i-2], top low[i]. A bear gap mirrors it: high[i] < low[i-2] after a
down candle, top low[i-2], bottom high[i]. formed_ts is bar i (the gap is known at its close),
origin_ts bar i-2 (where Pine's box starts). CE, the consequent encroachment, is (top + bottom) / 2.

Size filter (L1584-1593). A gap taller than max_atr x ATR(100) of bar i-2, the bar before the
middle candle, is not tracked at all, so it never inverts nor makes an SMR. The filter is off while
that ATR is na (bar i-2 < 99, so the first 101 bars) and when max_atr is 0.

Stacks (L1554-1576, L1603, L1650). Live FVGs and iFVGs are kept per direction, newest first, at
most max_fvg / max_ifvg: a new one pushes the oldest out ("evicted") and that gap is forgotten.

Fill (L1628-1746). Every bar checks every live gap, oldest first and the new one included, with
its Hide mode. "Full Fill": a body closes through the far edge (a bull gap, support: close <=
bottom; a bear gap, resistance: close >= top). "Half Fill": a wick reaches the CE (low <= CE /
high >= CE). "Never": only Max ends a gap. A filled FVG ends and, with iFVGs on, the same top and
bottom become an iFVG of the OTHER direction on that bar (L1640-1645): a filled bull FVG is a bear
iFVG (resistance), a filled bear FVG a bull iFVG (support). A filled iFVG just ends.

SMR (L1799-1840, closed bars). After the gaps: a live bull FVG whose overlap with a live bull iFVG
is not empty and touches a level band of the bar's own dealing range (RH and RL +- DR/9, FCL1 and
FCL2 +- DR/27, not EQ; L1766) is a bullish SMR, unless a bullish SMR already overlaps the FVG's
range, edges included (L1769). Bearish mirrors it on bear FVGs and bear iFVGs. The SMR's box and
break level are its FVG's top and bottom; the iFVG's outer edge (bull: top, bear: bottom) is its
target (L1788). It outlives its FVG until a close beyond the box breaks it (bull: close < bottom,
bear: close > top; L1804). At most max_smr are kept, the oldest pushed out (L1792); one pushed out
while its gaps still qualify comes back on the next bar, as in Pine.

Each bar runs in Pine's order: new bull FVG, new bear FVG, bull FVGs, bear FVGs, bull iFVGs, bear
iFVGs, SMR breaks, new SMRs. The engine steps closed bars, which is the state Pine commits at each
bar close (its realtime ticks roll back until then).

Beyond Pine: the "touched" (first later wick into the gap) and "ce" (first later wick to the CE)
events. Pine's only touch state is the DRB label flag (L1633); as written it is set on every gap's
own formation bar (the third candle's low IS a bull gap's top) and it only changes label text.

Not ported: the metals futures reference and the manual Multiplier (as in po3), and calc_bars_count
= 10000 (Pine starts its ATR and stacks at the 10000th-last chart bar; here at the first bar given).
"""

import itertools
import math
from collections import deque
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import ClassVar

import pandas as pd

from po3bt.indicator.po3 import Band, auto_mult, dr_low_for, po3_series

HIDE_MODES = ("Full Fill", "Half Fill", "Never")
DIRECTIONS = ("bull", "bear")
GAP_KINDS = ("fvg", "ifvg")
EVENTS = ("formed", "touched", "ce", "filled", "evicted", "broken")
ATR_BASE_LENGTH = 100  # L1590
MAX_STACK = 20  # maxval of Max FVGs / Max iFVGs / Max SMR marks (L977, L986, L994)

EVENT_COLUMNS = ("ts", "event", "kind", "id", "direction", "top", "bottom")
GAP_COLUMNS = ("id", "kind", "direction", "top", "bottom", "ce", "origin_ts", "formed_ts",
               "source_id", "touched_ts", "ce_ts", "end_ts", "end")  # fmt: skip
SMR_COLUMNS = ("id", "direction", "top", "bottom", "target", "fvg_id", "ifvg_id", "ifvg_top",
               "ifvg_bottom", "origin_ts", "formed_ts", "end_ts", "end")  # fmt: skip

_OPPOSITE = {"bull": "bear", "bear": "bull"}
_SEEN_COLUMN = {"touched": "touched_ts", "ce": "ce_ts"}
_EVENT_DTYPES = {"ts": "int64", "id": "int64", "top": "float64", "bottom": "float64"}
_GAP_DTYPES = {"id": "int64", "top": "float64", "bottom": "float64", "ce": "float64",
               "origin_ts": "int64", "formed_ts": "int64", "source_id": "Int64",
               "touched_ts": "Int64", "ce_ts": "Int64", "end_ts": "Int64"}  # fmt: skip
_SMR_DTYPES = {"id": "int64", "top": "float64", "bottom": "float64", "target": "float64",
               "fvg_id": "int64", "ifvg_id": "int64", "ifvg_top": "float64",
               "ifvg_bottom": "float64", "origin_ts": "int64", "formed_ts": "int64",
               "end_ts": "Int64"}  # fmt: skip


@dataclass(frozen=True)
class FvgSettings:
    """The inputs of the FVG, Inverted FVG and SMR groups, with Pine's defaults (L976-994)."""

    max_fvg: int = 5
    max_atr: float = 1.5
    fvg_hide: str = "Full Fill"
    ifvg: bool = True
    max_ifvg: int = 5
    ifvg_hide: str = "Full Fill"
    max_smr: int = 6

    def __post_init__(self) -> None:
        for name in ("fvg_hide", "ifvg_hide"):
            if getattr(self, name) not in HIDE_MODES:
                raise ValueError(f"unknown {name} {getattr(self, name)!r}, expected {HIDE_MODES}")
        for name in ("max_fvg", "max_ifvg", "max_smr"):
            if not 1 <= getattr(self, name) <= MAX_STACK:
                raise ValueError(f"{name} must be 1 to {MAX_STACK}, got {getattr(self, name)}")
        if self.max_atr < 0:
            raise ValueError(f"max_atr must be >= 0, got {self.max_atr}")


@dataclass(frozen=True)
class Gap:
    id: int  # unique per engine, in creation order (shared with SMRs)
    kind: str  # fvg | ifvg
    direction: str  # bull (support) | bear (resistance)
    top: float
    bottom: float
    origin_ts: int  # the FVG's first candle, where Pine's box starts; an iFVG keeps its FVG's
    formed_ts: int  # the bar it appeared on: the FVG's third candle, the iFVG's fill bar
    source_id: int | None = None  # an iFVG's FVG

    @property
    def ce(self) -> float:
        return (self.top + self.bottom) / 2


@dataclass(frozen=True)
class Smr:
    kind: ClassVar[str] = "smr"

    id: int
    direction: str
    top: float  # the FVG's top and bottom: the box and the break level
    bottom: float
    fvg_id: int
    ifvg_id: int
    ifvg_top: float
    ifvg_bottom: float
    origin_ts: int  # the FVG's origin_ts
    formed_ts: int

    @property
    def target(self) -> float:
        """The iFVG's outer edge, the swing the SMR draws toward (L1788)."""
        return self.ifvg_top if self.direction == "bull" else self.ifvg_bottom


@dataclass(frozen=True)
class Event:
    ts: int  # open ts of the bar it happened on
    event: str  # one of EVENTS; "filled" on an FVG is its inversion when iFVGs are on
    item: Gap | Smr


@dataclass(frozen=True)
class FvgFrames:
    events: pd.DataFrame  # EVENT_COLUMNS, one row per Event in step order
    # GAP_COLUMNS, one row per FVG / iFVG. touched_ts / ce_ts / end_ts are NA and end
    # (filled | evicted) is missing until it happens; source_id is NA on an FVG.
    gaps: pd.DataFrame
    smrs: pd.DataFrame  # SMR_COLUMNS, one row per SMR; end is broken | evicted


@dataclass(slots=True)
class _Live:
    gap: Gap
    touched: bool = False
    ce: bool = False


class _Atr:
    # Pine ta.atr: rma of the true range, na before `length` bars, seeded with their mean; the
    # same float steps as po3.atr_series.
    def __init__(self, length: int):
        self._length = length
        self._prev_close: float | None = None
        self._seed: list[float] = []
        self._rma = math.nan

    def update(self, high: float, low: float, close: float) -> float:
        tr = high - low
        if self._prev_close is not None:
            tr = max(tr, abs(high - self._prev_close), abs(low - self._prev_close))
        self._prev_close = close
        if len(self._seed) < self._length:
            self._seed.append(tr)
            if len(self._seed) == self._length:
                self._rma = sum(self._seed) / self._length
        else:
            alpha = 1 / self._length
            self._rma = alpha * tr + (1 - alpha) * self._rma
        return self._rma


def smr_bands(dr_low: float, dr_high: float) -> tuple[Band, ...]:
    """The bands an SMR overlap must touch (L1266-1287, L1766): RH and RL +- DR/9, FCL2 and
    FCL1 +- DR/27, with Pine's float steps."""
    step3 = (dr_high - dr_low) / 3.0
    fcl_1 = dr_low + step3
    fcl_2 = dr_high - step3
    sub_step = step3 / 3.0
    micro_step = sub_step / 3.0
    return (
        Band("RHRL", dr_high, dr_high - sub_step, dr_high + sub_step),
        Band("RHRL", dr_low, dr_low - sub_step, dr_low + sub_step),
        Band("FCL", fcl_2, fcl_2 - micro_step, fcl_2 + micro_step),
        Band("FCL", fcl_1, fcl_1 - micro_step, fcl_1 + micro_step),
    )


def _filled(gap: Gap, mode: str, high: float, low: float, close: float) -> bool:
    # Pine's rm (L1632, L1672, L1712, L1732).
    support = gap.direction == "bull"
    if mode == "Full Fill":
        return close <= gap.bottom if support else close >= gap.top
    if mode == "Half Fill":
        return low <= gap.ce if support else high >= gap.ce
    return False


def _check(kind: str | None, direction: str | None) -> None:
    if kind is not None and kind not in GAP_KINDS:
        raise ValueError(f"unknown kind {kind!r}, expected one of {GAP_KINDS}")
    if direction is not None and direction not in DIRECTIONS:
        raise ValueError(f"unknown direction {direction!r}, expected one of {DIRECTIONS}")


class FvgEngine:
    """The FVG / iFVG / SMR state of one chart, advanced one CLOSED bar at a time."""

    def __init__(self, settings: FvgSettings = FvgSettings()):
        self.settings = settings
        self._bars: deque[tuple[int, float, float, float, float]] = deque(maxlen=3)
        self._atr = _Atr(ATR_BASE_LENGTH)
        self._atrs: deque[float] = deque(maxlen=3)
        self._fvg: dict[str, list[_Live]] = {d: [] for d in DIRECTIONS}
        self._ifvg: dict[str, list[_Live]] = {d: [] for d in DIRECTIONS}
        self._smr: list[Smr] = []
        self._ids = itertools.count()

    def step(
        self,
        ts: int,
        open_: float,
        high: float,
        low: float,
        close: float,
        dr_low: float = math.nan,
        dr_high: float = math.nan,
    ) -> tuple[Event, ...]:
        """Advance by the closed bar opening at ts; returns what happened on it, in Pine's order.

        dr_low / dr_high: the bar's dealing range, Pine's dr_low and dr_high (po3.dr_low_for with
        dr_shift and dr_shift + 1). NaN = no range, so no new SMR. Bars must come in time order.
        """
        out: list[Event] = []
        self._atrs.append(self._atr.update(high, low, close))
        self._bars.append((ts, open_, high, low, close))
        if len(self._bars) == 3:
            self._new_fvgs(out)
        s = self.settings
        for d in DIRECTIONS:
            self._maintain(self._fvg[d], s.fvg_hide, ts, high, low, close, out)
        for d in DIRECTIONS:
            self._maintain(self._ifvg[d], s.ifvg_hide, ts, high, low, close, out)
        self._smr_step(ts, close, smr_bands(dr_low, dr_high), out)
        return tuple(out)

    def gaps(self, kind: str = "fvg", direction: str | None = None) -> tuple[Gap, ...]:
        """The live gaps of a kind after the last step, newest first; direction None = both."""
        _check(kind, direction)
        stacks = self._fvg if kind == "fvg" else self._ifvg
        found = [live.gap for d in DIRECTIONS if direction in (None, d) for live in stacks[d]]
        return tuple(sorted(found, key=lambda gap: gap.id, reverse=True))

    def smrs(self, direction: str | None = None) -> tuple[Smr, ...]:
        """The standing SMRs after the last step, newest first; direction None = both."""
        _check(None, direction)
        return tuple(smr for smr in self._smr if direction in (None, smr.direction))

    def _new_fvgs(self, out: list[Event]) -> None:
        # L1551-1623 on bars i-2, i-1, i.
        (ts0, _, h0, l0, _), (_, o1, _, _, c1), (ts, _, high, low, _) = self._bars
        s = self.settings
        cap = s.max_atr * self._atrs[0] if s.max_atr > 0 else math.nan
        if low > h0 and c1 > o1 and (math.isnan(cap) or low - h0 <= cap):
            gap = Gap(next(self._ids), "fvg", "bull", low, h0, ts0, ts)
            self._push(self._fvg["bull"], gap, s.max_fvg, out)
        if high < l0 and c1 < o1 and (math.isnan(cap) or l0 - high <= cap):
            gap = Gap(next(self._ids), "fvg", "bear", l0, high, ts0, ts)
            self._push(self._fvg["bear"], gap, s.max_fvg, out)

    @staticmethod
    def _push(stack: list[_Live], gap: Gap, cap: int, out: list[Event]) -> None:
        stack.insert(0, _Live(gap))
        out.append(Event(gap.formed_ts, "formed", gap))
        while len(stack) > cap:
            out.append(Event(gap.formed_ts, "evicted", stack.pop().gap))

    def _maintain(
        self,
        stack: list[_Live],
        mode: str,
        ts: int,
        high: float,
        low: float,
        close: float,
        out: list[Event],
    ) -> None:
        for k in range(len(stack) - 1, -1, -1):
            live = stack[k]
            gap = live.gap
            support = gap.direction == "bull"
            if ts > gap.formed_ts:
                if not live.touched and (low <= gap.top if support else high >= gap.bottom):
                    live.touched = True
                    out.append(Event(ts, "touched", gap))
                if not live.ce and (low <= gap.ce if support else high >= gap.ce):
                    live.ce = True
                    out.append(Event(ts, "ce", gap))
            if not _filled(gap, mode, high, low, close):
                continue
            del stack[k]
            out.append(Event(ts, "filled", gap))
            if gap.kind == "fvg" and self.settings.ifvg:
                flip = _OPPOSITE[gap.direction]
                ifvg = Gap(next(self._ids), "ifvg", flip, gap.top, gap.bottom, gap.origin_ts, ts,
                           gap.id)  # fmt: skip
                self._push(self._ifvg[flip], ifvg, self.settings.max_ifvg, out)

    def _smr_step(self, ts: int, close: float, bands: tuple[Band, ...], out: list[Event]) -> None:
        for k in range(len(self._smr) - 1, -1, -1):
            smr = self._smr[k]
            if (close < smr.bottom) if smr.direction == "bull" else (close > smr.top):
                del self._smr[k]
                out.append(Event(ts, "broken", smr))
        for d in DIRECTIONS:
            for fvg in self._fvg[d]:
                for ifvg in self._ifvg[d]:
                    f, g = fvg.gap, ifvg.gap
                    lo, hi = max(f.bottom, g.bottom), min(f.top, g.top)
                    if not (hi > lo and any(hi >= b.lo and lo <= b.hi for b in bands)):
                        continue
                    if self._smr_exists(f.bottom, f.top, d):
                        continue
                    smr = Smr(next(self._ids), d, f.top, f.bottom, f.id, g.id, g.top, g.bottom,
                              f.origin_ts, ts)  # fmt: skip
                    self._smr.insert(0, smr)
                    out.append(Event(ts, "formed", smr))
                    while len(self._smr) > self.settings.max_smr:
                        out.append(Event(ts, "evicted", self._smr.pop()))

    def _smr_exists(self, lo: float, hi: float, direction: str) -> bool:
        # f_smr_exists (L1769).
        return any(smr.direction == direction and hi >= smr.bottom and lo <= smr.top
                   for smr in self._smr)  # fmt: skip


def to_frames(events: Iterable[Event]) -> FvgFrames:
    """The frames of an engine's events, taken from its first step on."""
    rows: list[dict] = []
    gaps: dict[int, dict] = {}
    smrs: dict[int, dict] = {}
    for e in events:
        item = e.item
        values = (e.ts, e.event, item.kind, item.id, item.direction, item.top, item.bottom)
        rows.append(dict(zip(EVENT_COLUMNS, values)))
        table = smrs if isinstance(item, Smr) else gaps
        if e.event == "formed" and isinstance(item, Smr):
            table[item.id] = {**asdict(item), "target": item.target, "end_ts": None, "end": None}
        elif e.event == "formed":
            table[item.id] = {**asdict(item), "ce": item.ce, "touched_ts": None, "ce_ts": None,
                              "end_ts": None, "end": None}  # fmt: skip
        elif e.event in _SEEN_COLUMN:
            table[item.id][_SEEN_COLUMN[e.event]] = e.ts
        else:
            table[item.id].update(end_ts=e.ts, end=e.event)
    return FvgFrames(
        events=pd.DataFrame(rows, columns=list(EVENT_COLUMNS)).astype(_EVENT_DTYPES),
        gaps=pd.DataFrame(list(gaps.values()), columns=list(GAP_COLUMNS)).astype(_GAP_DTYPES),
        smrs=pd.DataFrame(list(smrs.values()), columns=list(SMR_COLUMNS)).astype(_SMR_DTYPES),
    )


def fvg_frames(
    bars: pd.DataFrame,
    tf_secs: int,
    settings: FvgSettings = FvgSettings(),
    po3: str | int = "Auto",
    dr_width: str = "Auto",
    mintick: float = 0.01,
    kind: str = "crypto",
    dr_shift: int = 0,
) -> FvgFrames:
    """FvgEngine.step over every bar of bars (ts, open, high, low, close; each one closed), with
    each bar's dealing range from po3_series (L1220-1275). kind is the instrument kind of po3."""
    engine = FvgEngine(settings)
    po3_values = po3_series(bars, tf_secs, po3, dr_width, mintick, kind).tolist()
    rows = zip(
        bars["ts"].tolist(),
        bars["open"].tolist(),
        bars["high"].tolist(),
        bars["low"].tolist(),
        bars["close"].tolist(),
        po3_values,
    )
    events: list[Event] = []
    for ts, o, h, lo, c, p in rows:
        mult = auto_mult(c, kind)
        dr_low, dr_high = dr_low_for(c, p, mult, dr_shift), dr_low_for(c, p, mult, dr_shift + 1)
        events.extend(engine.step(int(ts), o, h, lo, c, dr_low, dr_high))
    return to_frames(events)


def open_gaps(
    gaps: pd.DataFrame, asof_ts: int, direction: str | None = None, kind: str = "fvg"
) -> pd.DataFrame:
    """The rows of FvgFrames.gaps live once the bar opening at asof_ts has closed, newest first:
    the same gaps as FvgEngine.gaps(kind, direction) after stepping that bar."""
    _check(kind, direction)
    return _alive(gaps[gaps["kind"] == kind], asof_ts, direction)


def open_smrs(smrs: pd.DataFrame, asof_ts: int, direction: str | None = None) -> pd.DataFrame:
    """The rows of FvgFrames.smrs standing once the bar opening at asof_ts has closed."""
    _check(None, direction)
    return _alive(smrs, asof_ts, direction)


def _alive(frame: pd.DataFrame, asof_ts: int, direction: str | None) -> pd.DataFrame:
    ends = frame["end_ts"].astype("float64").fillna(math.inf)
    mask = (frame["formed_ts"] <= asof_ts) & (ends > asof_ts)
    if direction is not None:
        mask &= frame["direction"] == direction
    return frame[mask].sort_values("id", ascending=False).reset_index(drop=True)
