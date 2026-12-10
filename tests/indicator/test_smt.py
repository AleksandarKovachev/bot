import dataclasses
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from po3bt.data.bars import BAR_COLUMNS
from po3bt.indicator.cycles import CYCLES, DEFAULT_CYCLES, NC
from po3bt.indicator.smt import SmtEngine, SmtLine, align_correlates, smt_series
from po3bt.timeutil import NY

NAN = float("nan")
TF_1M = 60
TF_5M = 300
TF_15M = 900
CI_3M = CYCLES.index("3M")
CI_10M = CYCLES.index("10M")
CI_SESS = CYCLES.index("SESS")
THREE_M = frozenset({"3M"})
# 10:00 NY on a Wednesday away from DST changes: an epoch multiple of 180, so a 3M window opens.
T0 = int(datetime(2026, 10, 21, 10, 0, tzinfo=NY).timestamp())
# Bear scenarios keep the lows flat and bull scenarios the highs, so only one side can diverge.
FLAT_LOW, FLAT_CORR_LOW = 90.0, (40.0, 60.0, 20.0)
FLAT_HIGH, FLAT_CORR_HIGH = 110.0, (60.0, 80.0, 30.0)
FLAGS = ("forming_bear", "forming_bull", "chart_bear", "chart_bull", "new_bear", "new_bull")
COUNTS = ("n_bear", "n_bull", "chart_n_bear", "chart_n_bull")


def bar_ts(window, minute=0):
    return T0 + 180 * window + 60 * minute


def bear_bar(ts, high, corr_high, close=None):
    close = (high + FLAT_LOW) / 2 if close is None else close
    return ts, high, FLAT_LOW, close, list(corr_high), list(FLAT_CORR_LOW[: len(corr_high)])


def bull_bar(ts, low, corr_low, close=None):
    close = (FLAT_HIGH + low) / 2 if close is None else close
    return ts, FLAT_HIGH, low, close, list(FLAT_CORR_HIGH[: len(corr_low)]), list(corr_low)


def warm_bar(n_corr=2, ts=None):
    # A cycle's first window is partial and never a reference (v29.6), so every scenario starts
    # with this one neutral bar in the window before A. Far above and below every later value,
    # it agrees with every correlate, so A itself diverges from nothing.
    ts = bar_ts(-1, 2) if ts is None else ts
    return ts, 1000.0, 1.0, 500.0, [1000.0] * n_corr, [1.0] * n_corr


def window_a(n_corr=2):
    # Window A of the bear scenarios: the chart high 100 is on bar 2, where every correlate peaks.
    corr = ((48.0, 68.0, 28.0), (50.0, 70.0, 30.0), (49.0, 69.0, 29.0))
    highs = (98.0, 100.0, 99.0)
    bars = [bear_bar(bar_ts(0, m), highs[m], corr[m][:n_corr]) for m in range(3)]
    return [warm_bar(n_corr), *bars]


def bull_window_a():
    # Window A of the bull scenarios: the chart low 90 is on bar 2, where both correlates bottom.
    corr = ((42.0, 62.0), (40.0, 60.0), (41.0, 61.0))
    lows = (92.0, 90.0, 91.0)
    return [warm_bar(), *(bull_bar(bar_ts(0, m), lows[m], corr[m]) for m in range(3))]


def bull_window_b():
    # Window B: a chart lower low 89 on B0 that correlate 1 does not make; correlate 2 agrees.
    return [bull_bar(bar_ts(1, m), 89.0 + m, (41.0 + m, 59.0 + m)) for m in range(3)]


def bear_window_b(n_corr=2, corr_b0=None):
    # Window B: a chart higher high 101 on B0, then two lower bars, so the SMT stands till rollover.
    # By default correlate 1 makes a lower high and the others higher highs.
    corr_b0 = (49.0, 71.0, 31.0)[:n_corr] if corr_b0 is None else corr_b0
    return [
        bear_bar(bar_ts(1, m), 101.0 - m, [h - m for h in corr_b0]) for m in range(3)
    ]


def two_sided_bar(ts, high, low, corr_high, corr_low, close=None):
    close = (high + low) / 2 if close is None else close
    return ts, high, low, close, list(corr_high), list(corr_low)


def run(engine, bars):
    return [engine.step(*bar) for bar in bars]


def make_frame(ts, open_, high, low, close, tf_secs):
    ts = np.asarray(ts, dtype=np.int64)
    return pd.DataFrame(
        {
            "ts": ts,
            "close_ts": ts + tf_secs,
            "open": np.asarray(open_, dtype=float),
            "high": np.asarray(high, dtype=float),
            "low": np.asarray(low, dtype=float),
            "close": np.asarray(close, dtype=float),
            "volume": 1.0,
            "n_minutes": tf_secs // 60,
        }
    )[BAR_COLUMNS]


def walk_frames(seed, n, tf_secs, start_ts, n_corr):
    # A chart and correlates sharing one random factor: they mostly agree and sometimes diverge.
    rng = np.random.default_rng(seed)
    common = rng.normal(0.0, 0.002, n)
    ts = start_ts + tf_secs * np.arange(n)
    frames = []
    for base in (100.0, 50.0, 70.0, 30.0)[: n_corr + 1]:
        close = base * np.exp(np.cumsum(common + rng.normal(0.0, 0.001, n)))
        open_ = np.concatenate([[base], close[:-1]])
        wick = base * np.abs(rng.normal(0.0, 0.001, (2, n)))
        high = np.maximum(open_, close) + wick[0]
        low = np.minimum(open_, close) - wick[1]
        frames.append(make_frame(ts, open_, high, low, close, tf_secs))
    return frames[0], frames[1:]


def bar_rows(chart, corr):
    highs, lows = align_correlates(chart, corr)
    for i, row in enumerate(chart.itertuples(index=False)):
        yield (
            int(row.ts),
            float(row.high),
            float(row.low),
            float(row.close),
            highs[i].tolist(),
            lows[i].tolist(),
        )


def closed_bar_view(peeked, close):
    # A confirmed close can only remove a protected line whose level the close reached.
    # A protected line ends at its level: its last update was the closing bar of its window.
    names = ("chart_bear", "chart_bull", "chart_n_bear", "chart_n_bull", "line_bear", "line_bull")
    fields = {name: list(getattr(peeked, name)) for name in names}
    for side, broken in (("bear", lambda y: close >= y), ("bull", lambda y: close <= y)):
        for ci in range(NC):
            protected = fields[f"chart_{side}"][ci] and not getattr(peeked, f"forming_{side}")[ci]
            if protected and broken(fields[f"line_{side}"][ci].y2):
                fields[f"chart_{side}"][ci] = False
                fields[f"chart_n_{side}"][ci] = 0
                fields[f"line_{side}"][ci] = None
    return dataclasses.replace(peeked, **{name: tuple(values) for name, values in fields.items()})


def test_bear_smt_forms_on_higher_high_without_correlate():
    engine = SmtEngine(TF_1M, 2, THREE_M)
    run(engine, window_a())

    step = engine.step(*bear_bar(bar_ts(1), 101.0, (49.0, 71.0)))

    assert step.forming_bear[CI_3M] and step.chart_bear[CI_3M] and step.new_bear[CI_3M]
    assert step.n_bear[CI_3M] == 1
    assert step.chart_n_bear[CI_3M] == 1
    assert step.line_bear[CI_3M] == SmtLine(bar_ts(1), bar_ts(0, 1), 100.0, bar_ts(1), 101.0)
    assert not step.forming_bull[CI_3M] and step.line_bull[CI_3M] is None


def test_reverse_divergence_is_bear_too():
    engine = SmtEngine(TF_1M, 2, THREE_M)
    run(engine, window_a())

    step = engine.step(*bear_bar(bar_ts(1), 99.0, (51.0, 69.0)))

    assert step.forming_bear[CI_3M] and step.new_bear[CI_3M]
    assert step.n_bear[CI_3M] == 1
    assert step.line_bear[CI_3M] == SmtLine(bar_ts(1), bar_ts(0, 1), 100.0, bar_ts(1), 99.0)


def test_bull_smt_mirrors_bear():
    engine = SmtEngine(TF_1M, 2, THREE_M)
    run(engine, bull_window_a())

    step = engine.step(*bull_bar(bar_ts(1), 89.0, (41.0, 59.0)))

    assert step.forming_bull[CI_3M] and step.chart_bull[CI_3M] and step.new_bull[CI_3M]
    assert step.n_bull[CI_3M] == 1
    assert step.chart_n_bull[CI_3M] == 1
    assert step.line_bull[CI_3M] == SmtLine(bar_ts(1), bar_ts(0, 1), 90.0, bar_ts(1), 89.0)
    assert not step.forming_bear[CI_3M] and step.line_bear[CI_3M] is None


def test_standing_smt_line_follows_the_new_extreme_with_a_fresh_count():
    # B0 diverges on both correlates. B1 makes a new high and correlate 2 catches up (71 > 70).
    engine = SmtEngine(TF_1M, 2, THREE_M)
    run(engine, window_a())
    created = engine.step(*bear_bar(bar_ts(1, 0), 101.0, (49.0, 69.0)))

    step = engine.step(*bear_bar(bar_ts(1, 1), 102.0, (48.0, 71.0)))

    assert created.chart_n_bear[CI_3M] == 2
    assert step.forming_bear[CI_3M] and not step.new_bear[CI_3M]
    assert step.n_bear[CI_3M] == 1 and step.chart_n_bear[CI_3M] == 1
    assert step.line_bear[CI_3M] == SmtLine(bar_ts(1), bar_ts(0, 1), 100.0, bar_ts(1, 1), 102.0)


def test_forming_smt_vanishes_when_divergence_ends_in_window():
    engine = SmtEngine(TF_1M, 2, THREE_M)
    run(engine, [*window_a(), bear_bar(bar_ts(1, 0), 101.0, (49.0, 71.0))])

    step = engine.step(*bear_bar(bar_ts(1, 1), 100.0, (51.0, 70.0)))

    assert not step.forming_bear[CI_3M]
    assert not step.chart_bear[CI_3M]
    assert step.line_bear[CI_3M] is None
    assert step.n_bear[CI_3M] == 0 and step.chart_n_bear[CI_3M] == 0


def test_divergence_carried_over_rollover_is_protected():
    engine = SmtEngine(TF_1M, 2, THREE_M)
    standing = run(engine, [*window_a(), *bear_window_b()])[-1]

    step = engine.step(*bear_bar(bar_ts(2), 95.0, (45.0, 65.0)))

    assert standing.forming_bear[CI_3M]
    assert step.chart_bear[CI_3M] and not step.forming_bear[CI_3M] and not step.new_bear[CI_3M]
    assert step.line_bear[CI_3M].id_ts == bar_ts(1)
    assert step.line_bear[CI_3M] == standing.line_bear[CI_3M]
    assert step.n_bear[CI_3M] == 0 and step.chart_n_bear[CI_3M] == 1


@pytest.mark.parametrize("close", [101.0, 101.5])
def test_protected_line_dies_on_closed_bar_beyond_high_not_on_peek(close):
    engine = SmtEngine(TF_1M, 2, THREE_M)
    run(engine, [*window_a(), *bear_window_b()])
    breaking = bear_bar(bar_ts(2), 102.0, (49.0, 72.0), close=close)

    peeked = engine.peek(*breaking)
    stepped = engine.step(*breaking)

    assert peeked.chart_bear[CI_3M] and not peeked.forming_bear[CI_3M]
    assert peeked.line_bear[CI_3M].id_ts == bar_ts(1)
    assert not stepped.chart_bear[CI_3M] and not stepped.forming_bear[CI_3M]
    assert stepped.line_bear[CI_3M] is None


def test_catch_up_kills_line_when_the_only_diverging_correlate_takes_its_level():
    engine = SmtEngine(TF_1M, 3, THREE_M)
    standing = run(engine, [*window_a(3), *bear_window_b(3)])[-1]
    catch_up = bear_bar(bar_ts(2), 101.0, (51.0, 65.0, 25.0), close=95.0)

    peeked = engine.peek(*catch_up)
    stepped = engine.step(*catch_up)

    assert standing.n_bear[CI_3M] == 1
    assert not peeked.chart_bear[CI_3M]
    assert not stepped.chart_bear[CI_3M] and stepped.line_bear[CI_3M] is None


def test_catch_up_waits_for_every_diverging_correlate():
    engine = SmtEngine(TF_1M, 3, THREE_M)
    standing = run(engine, [*window_a(3), *bear_window_b(3, corr_b0=(49.0, 69.0, 31.0))])[-1]

    one_taken = engine.step(*bear_bar(bar_ts(2, 0), 101.0, (51.0, 69.0, 25.0), close=95.0))
    both_taken = engine.step(*bear_bar(bar_ts(2, 1), 100.0, (50.0, 71.0, 25.0), close=95.0))

    assert standing.n_bear[CI_3M] == 2
    assert one_taken.chart_bear[CI_3M] and one_taken.line_bear[CI_3M].id_ts == bar_ts(1)
    assert not both_taken.chart_bear[CI_3M] and both_taken.line_bear[CI_3M] is None


def test_catch_up_works_with_two_correlates():
    engine = SmtEngine(TF_1M, 2, THREE_M)
    run(engine, [*window_a(), *bear_window_b()])

    step = engine.step(*bear_bar(bar_ts(2), 101.0, (51.0, 65.0), close=95.0))

    assert not step.chart_bear[CI_3M] and step.line_bear[CI_3M] is None


def test_new_smt_replaces_protected_line():
    engine = SmtEngine(TF_1M, 2, THREE_M)
    run(engine, [*window_a(), *bear_window_b()])
    protected = engine.step(*bear_bar(bar_ts(2, 0), 95.0, (45.0, 65.0)))

    step = engine.step(*bear_bar(bar_ts(2, 1), 102.0, (48.0, 72.0), close=95.0))

    assert protected.chart_bear[CI_3M] and protected.line_bear[CI_3M].id_ts == bar_ts(1)
    assert step.new_bear[CI_3M] and step.forming_bear[CI_3M] and step.chart_bear[CI_3M]
    assert step.line_bear[CI_3M] == SmtLine(bar_ts(2, 1), bar_ts(1), 101.0, bar_ts(2, 1), 102.0)


def test_bull_divergence_carried_over_rollover_is_protected():
    engine = SmtEngine(TF_1M, 2, THREE_M)
    standing = run(engine, [*bull_window_a(), *bull_window_b()])[-1]

    step = engine.step(*bull_bar(bar_ts(2), 95.0, (45.0, 65.0)))

    assert standing.forming_bull[CI_3M] and standing.n_bull[CI_3M] == 1
    assert step.chart_bull[CI_3M] and not step.forming_bull[CI_3M] and not step.new_bull[CI_3M]
    assert step.line_bull[CI_3M] == standing.line_bull[CI_3M]
    assert step.line_bull[CI_3M].id_ts == bar_ts(1)
    assert step.chart_n_bull[CI_3M] == 1


@pytest.mark.parametrize("close", [89.0, 88.5])
def test_protected_bull_line_dies_on_closed_bar_at_or_below_low_not_on_peek(close):
    engine = SmtEngine(TF_1M, 2, THREE_M)
    run(engine, [*bull_window_a(), *bull_window_b()])
    breaking = bull_bar(bar_ts(2), 88.0, (41.0, 58.0), close=close)

    peeked = engine.peek(*breaking)
    stepped = engine.step(*breaking)

    assert peeked.chart_bull[CI_3M] and not peeked.forming_bull[CI_3M]
    assert peeked.line_bull[CI_3M].id_ts == bar_ts(1)
    assert not stepped.chart_bull[CI_3M] and stepped.line_bull[CI_3M] is None


def test_bull_catch_up_kills_line_when_the_diverging_correlate_takes_its_low():
    engine = SmtEngine(TF_1M, 2, THREE_M)
    run(engine, [*bull_window_a(), *bull_window_b()])
    catch_up = bull_bar(bar_ts(2), 89.0, (39.0, 65.0))

    peeked = engine.peek(*catch_up)
    stepped = engine.step(*catch_up)

    assert not peeked.chart_bull[CI_3M]
    assert not stepped.chart_bull[CI_3M] and stepped.line_bull[CI_3M] is None


def test_reverse_bear_smt_has_no_catch_up_and_ends_on_close_break():
    # Window B: the chart makes a lower high 99 while correlate 1 makes a higher high (51 > 50)
    # and correlate 2 agrees (69 < 70). In C, correlate 2 takes its old high: the line stays.
    engine = SmtEngine(TF_1M, 2, THREE_M)
    reverse_b = [bear_bar(bar_ts(1, m), 99.0 - m, (51.0 - m, 69.0 - m)) for m in range(3)]
    standing = run(engine, [*window_a(), *reverse_b])[-1]

    agreeing_takes = engine.step(*bear_bar(bar_ts(2, 0), 99.0, (52.0, 71.0), close=95.0))
    close_break = engine.step(*bear_bar(bar_ts(2, 1), 99.0, (52.0, 71.0), close=99.0))

    assert standing.forming_bear[CI_3M] and standing.n_bear[CI_3M] == 1
    assert agreeing_takes.chart_bear[CI_3M] and not agreeing_takes.forming_bear[CI_3M]
    assert agreeing_takes.line_bear[CI_3M].id_ts == bar_ts(1)
    assert not close_break.chart_bear[CI_3M] and close_break.line_bear[CI_3M] is None


def test_reverse_bull_smt_has_no_catch_up_and_ends_on_close_break():
    # Window B: the chart makes a higher low 91 while correlate 1 makes a lower low (39 < 40)
    # and correlate 2 agrees (61 > 60). In C, correlate 2 takes its old low: the line stays.
    engine = SmtEngine(TF_1M, 2, THREE_M)
    reverse_b = [bull_bar(bar_ts(1, m), 91.0 + m, (39.0 + m, 61.0 + m)) for m in range(3)]
    standing = run(engine, [*bull_window_a(), *reverse_b])[-1]

    agreeing_takes = engine.step(*bull_bar(bar_ts(2, 0), 91.0, (38.0, 59.0), close=100.0))
    close_break = engine.step(*bull_bar(bar_ts(2, 1), 91.0, (38.0, 59.0), close=91.0))

    assert standing.forming_bull[CI_3M] and standing.n_bull[CI_3M] == 1
    assert agreeing_takes.chart_bull[CI_3M] and not agreeing_takes.forming_bull[CI_3M]
    assert agreeing_takes.line_bull[CI_3M].id_ts == bar_ts(1)
    assert not close_break.chart_bull[CI_3M] and close_break.line_bull[CI_3M] is None


def test_first_window_seen_is_never_a_reference():
    # v29.6: the engine cannot know whether the window it starts in is complete, so it is no
    # reference even when the first bar opens it. B's higher high against A forms nothing; C's
    # against B does (correlate 1 makes a lower high, 48 < 49).
    engine = SmtEngine(TF_1M, 2, THREE_M)
    run(engine, window_a()[1:])

    against_a = run(engine, bear_window_b())
    against_b = engine.step(*bear_bar(bar_ts(2), 102.0, (48.0, 72.0)))

    assert not any(step.forming_bear[CI_3M] or step.chart_bear[CI_3M] for step in against_a)
    assert against_b.forming_bear[CI_3M] and against_b.new_bear[CI_3M]
    assert against_b.n_bear[CI_3M] == 1
    assert against_b.line_bear[CI_3M] == SmtLine(bar_ts(2), bar_ts(1), 101.0, bar_ts(2), 102.0)


@pytest.mark.parametrize(
    "inverted, slot2_low_b, forms",
    [((False, True), 61.0, True), ((False, True), 59.0, False), ((), 61.0, False)],
)
def test_inverted_correlate_confirms_a_higher_high_with_a_lower_low(inverted, slot2_low_b, forms):
    # Slot 2 moves opposite to the chart (a dollar index against gold), so the chart's higher high
    # needs its LOWER low; its higher high 81 confirms only a normal correlate. The chart low stays
    # at 90, so the bull pass sees no change.
    engine = SmtEngine(TF_1M, 2, THREE_M, inverted=inverted)
    engine.step(*warm_bar(ts=bar_ts(-1)))
    engine.step(*two_sided_bar(bar_ts(0), 100.0, 90.0, (50.0, 80.0), (40.0, 60.0)))

    step = engine.step(*two_sided_bar(bar_ts(1), 101.0, 90.0, (51.0, 81.0), (41.0, slot2_low_b)))

    assert step.forming_bear[CI_3M] is forms
    assert step.n_bear[CI_3M] == int(forms)
    assert not step.forming_bull[CI_3M]


@pytest.mark.parametrize("inverted, forms", [((False, True), True), ((), False)])
def test_inverted_correlate_confirms_a_lower_low_with_a_higher_high(inverted, forms):
    # The bull mirror: the chart's lower low 89 needs slot 2's higher high; it makes a lower high
    # 79 (and a lower low 59, which only a normal correlate would count as agreement).
    engine = SmtEngine(TF_1M, 2, THREE_M, inverted=inverted)
    engine.step(*warm_bar(ts=bar_ts(-1)))
    engine.step(*two_sided_bar(bar_ts(0), 100.0, 90.0, (50.0, 80.0), (40.0, 60.0)))

    step = engine.step(*two_sided_bar(bar_ts(1), 100.0, 89.0, (50.0, 79.0), (39.0, 59.0)))

    assert step.forming_bull[CI_3M] is forms
    assert step.n_bull[CI_3M] == int(forms)
    assert not step.forming_bear[CI_3M]


def test_inverted_correlate_catches_up_by_taking_its_old_low():
    # B: the bear SMT of slot 2 (its low 61 stays above A's 60). At the rollover it is protected
    # with slot 2's level 60; correlate 1 confirmed (51 > 50) and has none. In C the chart holds
    # B's high 101 exactly, so no new SMT can form: 60.5 keeps the line, 59.5 is the catch-up.
    engine = SmtEngine(TF_1M, 2, THREE_M, inverted=(False, True))
    engine.step(*warm_bar(ts=bar_ts(-1)))
    engine.step(*two_sided_bar(bar_ts(0), 100.0, 90.0, (50.0, 80.0), (40.0, 60.0)))
    standing = engine.step(*two_sided_bar(bar_ts(1), 101.0, 90.0, (51.0, 81.0), (41.0, 61.0)))

    short = engine.step(*two_sided_bar(bar_ts(2, 0), 101.0, 90.0, (50.0, 80.0), (41.0, 60.5), 92.0))
    taken = engine.step(*two_sided_bar(bar_ts(2, 1), 101.0, 90.0, (50.0, 80.0), (41.0, 59.5), 92.0))

    assert standing.forming_bear[CI_3M] and standing.n_bear[CI_3M] == 1
    assert short.chart_bear[CI_3M] and not short.forming_bear[CI_3M]
    assert short.line_bear[CI_3M].id_ts == bar_ts(1)
    assert not taken.chart_bear[CI_3M] and taken.line_bear[CI_3M] is None


def test_correlates_without_an_inverted_flag_are_normal():
    # One flag for two correlates: slot 1 is inverted (its lower low 39 confirms the higher high)
    # and slot 2 is normal, so its lower high 79 is the one divergence.
    engine = SmtEngine(TF_1M, 2, THREE_M, inverted=(True,))
    engine.step(*warm_bar(ts=bar_ts(-1)))
    engine.step(*two_sided_bar(bar_ts(0), 100.0, 90.0, (50.0, 80.0), (40.0, 60.0)))

    step = engine.step(*two_sided_bar(bar_ts(1), 101.0, 90.0, (51.0, 79.0), (39.0, 60.0)))

    assert step.forming_bear[CI_3M] and step.n_bear[CI_3M] == 1


def test_more_inverted_flags_than_correlates_is_rejected():
    with pytest.raises(ValueError, match="inverted"):
        SmtEngine(TF_1M, 1, THREE_M, inverted=(False, True))


@pytest.mark.parametrize("tol_pct, forms", [(0.0, True), (0.5, False)])
def test_tolerance_hides_small_divergence(tol_pct, forms):
    engine = SmtEngine(TF_1M, 2, THREE_M, tol_pct=tol_pct)
    engine.step(*warm_bar(ts=bar_ts(-1)))
    engine.step(*bear_bar(bar_ts(0), 100.0, (1000.0, 70.0)))

    step = engine.step(*bear_bar(bar_ts(1), 101.0, (999.0, 71.0)))

    assert step.forming_bear[CI_3M] is forms


def test_sess_option_a_uses_higher_of_asia_and_london_high():
    # Asia peaks at 110 (22:00) and London only at 105 (04:00), so NY's reference is the Asia high:
    # the 07:00 bar at 111 diverges from Asia's correlate 1 (54 < 55), not London's (54 > 52).
    asia_open = int(datetime(2026, 10, 20, 19, 0, tzinfo=NY).timestamp())
    asia_high_ts = asia_open + 3 * 3600
    london_high_ts = asia_open + 9 * 3600
    ny_open = asia_open + 12 * 3600
    engine = SmtEngine(TF_15M, 2, frozenset({"SESS"}))
    engine.step(*warm_bar(ts=asia_open - TF_15M))   # 18:45: Asia is then a full window
    for ts in range(asia_open, ny_open, TF_15M):
        if ts == asia_high_ts:
            engine.step(*bear_bar(ts, 110.0, (55.0, 75.0)))
        elif ts == london_high_ts:
            engine.step(*bear_bar(ts, 105.0, (52.0, 72.0)))
        else:
            engine.step(*bear_bar(ts, 100.0, (50.0, 70.0)))

    step = engine.step(*bear_bar(ny_open, 111.0, (54.0, 76.0)))

    assert step.forming_bear[CI_SESS] and step.new_bear[CI_SESS]
    assert step.n_bear[CI_SESS] == 1
    assert step.line_bear[CI_SESS] == SmtLine(ny_open, asia_high_ts, 110.0, ny_open, 111.0)


def test_cycle_not_running_on_tf_is_always_false():
    chart, corr = walk_frames(seed=11, n=300, tf_secs=TF_5M, start_ts=T0, n_corr=2)
    cycles = frozenset({"3M", "10M"})
    engine = SmtEngine(TF_5M, 2, cycles)

    steps = [engine.step(*bar) for bar in bar_rows(chart, corr)]
    series = smt_series(chart, corr, TF_5M, cycles)

    for step in steps:
        assert not any(getattr(step, name)[CI_3M] for name in FLAGS)
        assert all(getattr(step, name)[CI_3M] == 0 for name in COUNTS)
        assert step.line_bear[CI_3M] is None and step.line_bull[CI_3M] is None
    assert any(step.forming_bear[CI_10M] or step.forming_bull[CI_10M] for step in steps)
    for name in FLAGS:
        assert not getattr(series, name)[:, CI_3M].any()
    assert (series.line_bear_id[:, CI_3M] == -1).all()
    assert np.isnan(series.line_bull[:, CI_3M]).all()


def test_peek_does_not_change_state():
    chart, corr = walk_frames(seed=5, n=50, tf_secs=TF_1M, start_ts=T0, n_corr=2)
    rng = np.random.default_rng(6)
    plain = SmtEngine(TF_1M, 2)
    peeking = SmtEngine(TF_1M, 2)

    plain_steps, peeking_steps = [], []
    for ts, high, low, close, corr_high, corr_low in bar_rows(chart, corr):
        k = 1 + rng.normal(0.0, 0.01)
        peeking.peek(ts, high * k, low / k, close, [h * k for h in corr_high], corr_low)
        peeking.peek(ts, high, low, close, corr_high, corr_low)
        peeking_steps.append(peeking.step(ts, high, low, close, corr_high, corr_low))
        plain_steps.append(plain.step(ts, high, low, close, corr_high, corr_low))

    assert peeking_steps == plain_steps
    assert any(any(step.chart_bear) or any(step.chart_bull) for step in plain_steps)


def test_peek_equals_step_without_close_break():
    chart, corr = walk_frames(seed=3, n=3000, tf_secs=TF_1M, start_ts=T0, n_corr=2)
    engine = SmtEngine(TF_1M, 2)

    breaks = 0
    for ts, high, low, close, corr_high, corr_low in bar_rows(chart, corr):
        peeked = engine.peek(ts, high, low, close, corr_high, corr_low)
        stepped = engine.step(ts, high, low, close, corr_high, corr_low)
        expected = closed_bar_view(peeked, close)
        breaks += expected != peeked

        assert stepped == expected
    assert breaks > 0


@pytest.mark.parametrize("corr2_a, corr2_b", [(NAN, 10.0), (70.0, NAN)])
def test_nan_correlate_never_diverges(corr2_a, corr2_b):
    engine = SmtEngine(TF_1M, 2, THREE_M)
    engine.step(*warm_bar(ts=bar_ts(-1)))
    engine.step(*bear_bar(bar_ts(0), 100.0, (50.0, corr2_a)))

    step = engine.step(*bear_bar(bar_ts(1), 101.0, (51.0, corr2_b)))

    assert not step.forming_bear[CI_3M] and not step.chart_bear[CI_3M]


def test_align_correlates_forward_fills_gaps_and_leaves_leading_nan():
    def frame(ts, high, low):
        return make_frame(ts, [1.0] * len(ts), high, low, [1.0] * len(ts), TF_1M)

    chart = frame([0, 60, 180, 240], [2.0] * 4, [0.5] * 4)
    late = frame([60, 120, 240], [11.0, 12.0, 14.0], [1.0, 2.0, 4.0])
    full = frame([0, 60, 180, 240], [21.0, 22.0, 23.0, 24.0], [5.0, 6.0, 7.0, 8.0])

    highs, lows = align_correlates(chart, [late, full])

    assert highs.shape == lows.shape == (4, 2)
    np.testing.assert_array_equal(highs[:, 0], [NAN, 11.0, 12.0, 14.0])
    np.testing.assert_array_equal(lows[:, 0], [NAN, 1.0, 2.0, 4.0])
    np.testing.assert_array_equal(highs[:, 1], [21.0, 22.0, 23.0, 24.0])
    np.testing.assert_array_equal(lows[:, 1], [5.0, 6.0, 7.0, 8.0])


@pytest.mark.parametrize("inverted", [(), (False, True, False)])
def test_smt_series_equals_stepping_engine(inverted):
    chart, corr = walk_frames(seed=9, n=576, tf_secs=TF_5M, start_ts=T0, n_corr=3)
    # One correlate lists late and one misses bars, so the aligned values hold NaN and repeats.
    corr = [corr[0].iloc[40:], corr[1].drop(index=range(100, 400, 7)), corr[2]]
    engine = SmtEngine(TF_5M, 3, DEFAULT_CYCLES, inverted=inverted)

    series = smt_series(chart, corr, TF_5M, DEFAULT_CYCLES, inverted=inverted)
    steps = [engine.step(*bar) for bar in bar_rows(chart, corr)]

    np.testing.assert_array_equal(series.ts, chart["ts"].to_numpy())
    np.testing.assert_array_equal(series.close_ts, chart["close_ts"].to_numpy())
    line_ids = ("line_bear_id", "line_bull_id")
    for names, dtype in ((FLAGS, np.bool_), (COUNTS, np.int8), (line_ids, np.int64)):
        for name in names:
            assert getattr(series, name).shape == (len(chart), NC)
            assert getattr(series, name).dtype == dtype
    assert series.line_bear.shape == series.line_bull.shape == (len(chart), NC, 4)
    for i, step in enumerate(steps):
        for name in FLAGS + COUNTS:
            assert getattr(series, name)[i].tolist() == list(getattr(step, name)), (i, name)
        for side in ("bear", "bull"):
            lines = getattr(step, f"line_{side}")
            ids = [-1 if line is None else line.id_ts for line in lines]
            assert getattr(series, f"line_{side}_id")[i].tolist() == ids, (i, side)
            coords = getattr(series, f"line_{side}")[i]
            for ci, line in enumerate(lines):
                if line is None:
                    assert np.isnan(coords[ci]).all(), (i, side, ci)
                else:
                    expected = [line.x1_ts, line.y1, line.x2_ts, line.y2]
                    assert coords[ci].tolist() == expected, (i, side, ci)
    assert series.new_bear.any() and series.new_bull.any()
    assert (series.chart_bear & ~series.forming_bear).any()


@pytest.mark.parametrize("inverted", [(), (False, True)])
def test_diverging_names_the_slots_the_counts_count(inverted):
    chart, corr = walk_frames(seed=21, n=1500, tf_secs=TF_1M, start_ts=T0, n_corr=2)
    engine = SmtEngine(TF_1M, 2, DEFAULT_CYCLES, inverted=inverted)

    named = 0
    for bar in bar_rows(chart, corr):
        step = engine.step(*bar)
        for ci in range(NC):
            for side in ("bear", "bull"):
                slots = engine.diverging(side, ci)
                assert len(slots) == getattr(step, f"n_{side}")[ci], (bar[0], side, ci)
                assert all(0 <= k < 2 for k in slots)
                named += len(slots)
    assert named > 0


def test_diverging_names_the_one_failing_correlate():
    engine = SmtEngine(TF_1M, 2, THREE_M)
    run(engine, window_a())

    engine.step(*bear_bar(bar_ts(1), 101.0, (49.0, 71.0)))

    assert engine.diverging("bear", CI_3M) == (0,)
    assert engine.diverging("bull", CI_3M) == ()


def oanda_daily(month, day):
    # An OANDA daily bar opens at 17:00 NY on the evening before its date.
    return int(datetime(2026, month, day, 17, 0, tzinfo=NY).timestamp()) - 86400


def silver_vs_gold_days():
    # (bar date, silver high, gold high); the lows stay flat so only the highs can diverge.
    return [
        ((11, 23), 45.0, 4200.0), ((11, 24), 45.0, 4200.0), ((11, 25), 45.0, 4200.0),
        ((11, 26), 45.0, 4200.0), ((11, 27), 45.0, 4200.0),
        ((11, 30), 46.0, 4220.0), ((12, 1), 46.3, 4230.0), ((12, 2), 46.85, 4250.0),
        ((12, 3), 46.5, 4240.0), ((12, 4), 46.4, 4235.0),
        ((12, 7), 47.2, 4300.0), ((12, 8), 46.1, 4260.0), ((12, 9), 47.3, 4290.0),
        ((12, 10), 47.11, 4280.0),
    ]  # fmt: skip


@pytest.mark.parametrize("crypto, fake_smt", [(True, True), (False, False)])
def test_an_oanda_monday_bar_is_not_compared_with_its_own_week(crypto, fake_smt):
    # The user's 1D silver chart: Monday Dec 7 opens on Sunday 17:00 NY. On the 19:00 NY crypto
    # clock it falls in the previous week, so Wednesday's higher high against gold's lower high
    # looked like a W SMT inside one week. On the trading-day clock both took last week's high.
    engine = SmtEngine(86400, 1, frozenset({"W"}), crypto=crypto)
    w = CYCLES.index("W")

    steps = [engine.step(oanda_daily(*day), silver, 40.0, silver - 0.1, (gold,), (4000.0,))
             for day, silver, gold in silver_vs_gold_days()]  # fmt: skip

    assert any(step.new_bear[w] for step in steps) is fake_smt
    assert not any(step.new_bull[w] for step in steps)
