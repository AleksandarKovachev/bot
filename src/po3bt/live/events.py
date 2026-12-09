"""SMT events from consecutive engine steps: what changed on the chart, as an alert would say it.

new        an SMT line appeared (forming in the current window)
gone       a forming SMT vanished inside its window (the correlate took its level after all)
protected  a forming SMT survived the rollover and now guards its level
broken     a protected SMT ended: a close beyond its level, or every diverging correlate caught up

SMTs of several cycles whose lines share both ends are one event ("30M+90M"), with the union of
their correlates, the way the indicator merges their labels.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from po3bt.indicator.cycles import CYCLES, NC
from po3bt.indicator.smt import SmtLine, SmtStep

SIDES = ("bear", "bull")


@dataclass
class SmtEvent:
    kind: str  # new | gone | protected | broken
    side: str  # bear | bull
    cycles: list[str]
    who: list[str]  # the diverging correlates' short names
    ts: int  # the bar that produced the event
    from_ts: int  # the reference window's extreme
    from_price: float
    to_ts: int  # the current window's extreme
    to_price: float


class EventTracker:
    """Feed it every step of one SmtEngine; it remembers the previous step per cycle."""

    def __init__(self, shorts: Sequence[str]):
        self._shorts = tuple(shorts)
        self._prev = {side: [(False, False, None)] * NC for side in SIDES}  # (forming, chart, line)
        self._who = {side: [()] * NC for side in SIDES}

    def update(
        self, ts: int, step: SmtStep, diverging: Callable[[str, int], tuple[int, ...]]
    ) -> list[SmtEvent]:
        """diverging(side, ci) gives the diverging correlate slots of a forming SMT."""
        events: list[SmtEvent] = []
        for side in SIDES:
            forming = getattr(step, f"forming_{side}")
            chart = getattr(step, f"chart_{side}")
            new = getattr(step, f"new_{side}")
            lines = getattr(step, f"line_{side}")
            for ci in range(NC):
                was_forming, was_chart, was_line = self._prev[side][ci]
                if forming[ci]:
                    self._who[side][ci] = tuple(self._shorts[k] for k in diverging(side, ci))
                kind, line = None, None
                if new[ci]:
                    kind, line = "new", lines[ci]
                elif was_forming and not forming[ci]:
                    kind, line = ("protected", lines[ci]) if chart[ci] else ("gone", was_line)
                elif was_chart and not was_forming and not chart[ci]:
                    kind, line = "broken", was_line
                if kind is not None and line is not None:
                    events.append(self._event(kind, side, ci, ts, line))
                self._prev[side][ci] = (forming[ci], chart[ci], lines[ci])
        return merge(events)

    def _event(self, kind: str, side: str, ci: int, ts: int, line: SmtLine) -> SmtEvent:
        return SmtEvent(
            kind, side, [CYCLES[ci]], list(self._who[side][ci]), ts,
            line.x1_ts, line.y1, line.x2_ts, line.y2,
        )  # fmt: skip


def merge(events: Sequence[SmtEvent]) -> list[SmtEvent]:
    merged: list[SmtEvent] = []
    for event in events:
        for m in merged:
            same = (m.kind, m.side, m.from_ts, m.to_ts) == (
                event.kind, event.side, event.from_ts, event.to_ts,
            )  # fmt: skip
            if same:
                m.cycles += [c for c in event.cycles if c not in m.cycles]
                m.who += [w for w in event.who if w not in m.who]
                break
        else:
            merged.append(
                SmtEvent(**{**event.__dict__, "cycles": list(event.cycles), "who": list(event.who)})
            )
    return merged
