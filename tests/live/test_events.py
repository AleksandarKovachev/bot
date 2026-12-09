from datetime import datetime

from po3bt.indicator.smt import SmtEngine
from po3bt.live.events import EventTracker, SmtEvent, merge
from po3bt.timeutil import NY

T0 = int(datetime(2026, 10, 21, 10, 0, tzinfo=NY).timestamp())  # a 3M window opens here
THREE_M = frozenset({"3M"})


def bar(window, minute, high, corr_high, close=None):
    # Bear scenarios: flat lows, so only the highs can diverge.
    ts = T0 + 180 * window + 60 * minute
    close = (high + 90.0) / 2 if close is None else close
    return ts, high, 90.0, close, list(corr_high), [40.0, 60.0]


WARM = (T0 - 60, 1000.0, 1.0, 500.0, [1000.0, 1000.0], [1.0, 1.0])  # the partial first window
WINDOW_A = [
    bar(0, 0, 98.0, (48.0, 68.0)),
    bar(0, 1, 100.0, (50.0, 70.0)),
    bar(0, 2, 99.0, (49.0, 69.0)),
]


def run(bars):
    engine = SmtEngine(60, 2, THREE_M)
    tracker = EventTracker(["ETH", "SOL"])
    out = []
    for b in bars:
        step = engine.step(*b)
        out.append(tracker.update(b[0], step, engine.diverging))
    return out


def kinds(events_per_bar):
    return [[(e.kind, e.side) for e in events] for events in events_per_bar]


def test_new_then_protected_then_broken_on_a_close_beyond_the_level():
    bars = [
        WARM, *WINDOW_A,
        bar(1, 0, 101.0, (49.0, 71.0)),  # B0: higher high, ETH fails its 50 -> new
        bar(1, 1, 100.0, (48.0, 70.0)),
        bar(1, 2, 99.0, (47.0, 69.0)),
        bar(2, 0, 95.0, (45.0, 65.0)),  # C0: rollover -> protected at 101
        bar(2, 1, 102.0, (48.0, 72.0), close=101.5),  # C1: closes beyond 101, ETH 48 < 49: new
    ]  # fmt: skip

    events = run(bars)

    assert kinds(events)[4] == [("new", "bear")]
    new = events[4][0]
    expected = SmtEvent("new", "bear", ["3M"], ["ETH"], T0 + 180, T0 + 60, 100.0, T0 + 180, 101.0)
    assert new == expected
    assert kinds(events)[7] == [("protected", "bear")]
    assert events[7][0].who == ["ETH"] and events[7][0].to_price == 101.0
    assert kinds(events)[8] == [("new", "bear")]  # the new SMT replaces the protected one


def test_broken_by_close_without_a_new_smt():
    bars = [
        WARM, *WINDOW_A,
        bar(1, 0, 101.0, (49.0, 71.0)),
        bar(2, 0, 95.0, (45.0, 65.0)),
        bar(2, 1, 101.0, (45.0, 65.0), close=101.0),  # equal high: no new SMT, the close breaks it
    ]  # fmt: skip

    events = run(bars)

    assert kinds(events)[5] == [("protected", "bear")]
    assert kinds(events)[6] == [("broken", "bear")]
    assert events[6][0].from_price == 100.0 and events[6][0].to_price == 101.0


def test_gone_when_the_correlate_takes_its_level_inside_the_window():
    bars = [WARM, *WINDOW_A, bar(1, 0, 101.0, (49.0, 71.0)), bar(1, 1, 100.0, (51.0, 70.0))]

    events = run(bars)

    assert kinds(events)[4] == [("new", "bear")]
    assert kinds(events)[5] == [("gone", "bear")]
    assert events[5][0].who == ["ETH"]


def test_merge_joins_cycles_with_the_same_line_ends():
    a = SmtEvent("new", "bear", ["30M"], ["ETH"], 9, 1, 100.0, 9, 101.0)
    b = SmtEvent("new", "bear", ["90M"], ["SOL", "ETH"], 9, 1, 100.0, 9, 101.0)
    c = SmtEvent("new", "bear", ["D"], ["SOL"], 9, 2, 99.0, 9, 101.0)

    merged = merge([a, b, c])

    assert [(e.cycles, e.who) for e in merged] == [
        (["30M", "90M"], ["ETH", "SOL"]),
        (["D"], ["SOL"]),
    ]
    assert a.cycles == ["30M"]  # the inputs are not modified
