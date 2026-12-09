import math
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from po3bt.indicator.fvg import (
    Event,
    FvgEngine,
    FvgSettings,
    Gap,
    Smr,
    fvg_frames,
    open_gaps,
    open_smrs,
    smr_bands,
)
from po3bt.indicator.po3 import Band, auto_mult, dr_low_for, po3_series
from po3bt.timeutil import NY

NAN = math.nan
T0 = 1767225600  # 2026-01-01 00:00 UTC
TF = 900
# PO3 27 at a price near 100: RH band 105-111, RL 78-84, FCL2 98-100, FCL1 89-91.
DR = (81.0, 108.0)

# (open, high, low, close)
BULL = [
    (99.5, 101.0, 99.0, 100.5),
    (100.5, 105.0, 100.0, 104.5),  # the up candle
    (104.5, 106.0, 103.0, 105.5),  # low 103 > high 101: bull FVG 101-103, CE 102
]
BEAR = [
    (100.5, 101.0, 99.0, 99.5),
    (99.5, 100.0, 95.0, 95.5),  # the down candle
    (95.5, 97.0, 94.0, 94.5),  # high 97 < low 99: bear FVG 97-99
]
SMR_ROWS = [
    (97.5, 99.0, 97.0, 98.5),
    (99.0, 104.5, 98.5, 104.0),
    (104.0, 106.0, 101.5, 105.0),  # bull FVG 99-101.5
    (105.5, 106.0, 103.0, 103.5),
    (103.5, 104.0, 99.2, 99.5),  # wicks into the bull FVG past its CE 100.25
    (100.0, 100.5, 99.1, 99.8),  # bear FVG 100.5-103
    (100.0, 104.0, 99.5, 103.5),  # closes above 103: bull iFVG 100.5-103
]


def ts(i):
    return T0 + TF * i


def ny(*args):
    return int(datetime(*args, tzinfo=NY).timestamp())


def shifted(rows, by):
    return [tuple(v + by for v in row) for row in rows]


def mirror(rows, axis):
    return [(axis - o, axis - lo, axis - hi, axis - c) for o, hi, lo, c in rows]


def frame(rows, times=None):
    times = times or [ts(i) for i in range(len(rows))]
    return pd.DataFrame(
        {
            "ts": times,
            "open": [r[0] for r in rows],
            "high": [r[1] for r in rows],
            "low": [r[2] for r in rows],
            "close": [r[3] for r in rows],
        }
    )


def run(rows, settings=FvgSettings(), dr=(NAN, NAN), times=None):
    engine = FvgEngine(settings)
    times = times or [ts(i) for i in range(len(rows))]
    steps = [engine.step(t, *row, *dr) for t, row in zip(times, rows)]
    return engine, steps


def names(events):
    return [(e.event, e.item.kind, e.item.direction) for e in events]


def staircase():
    # A bull FVG on bars 2, 3 and 4 (102-106, 105-109, 108-112), then one bar closing below all.
    rows = [(100.5 + 3 * k, 102.0 + 3 * k, 100.0 + 3 * k, 101.5 + 3 * k) for k in range(5)]
    return [*rows, (116.0, 116.5, 100.0, 101.0)]


def spike(flat_bars, gap):
    # Bars with a true range of 2 (ATR(100) = 2 once it exists), then a bull FVG `gap` tall.
    rows = [(100.0, 101.0, 99.0, 100.0)] * flat_bars
    return [*rows, (100.0, 104.5, 99.5, 104.0), (104.0, 106.0, 101.0 + gap, 105.0)]


def test_a_bull_fvg_spans_the_first_candles_high_to_the_third_candles_low():
    engine, steps = run(BULL)

    assert steps[:2] == [(), ()]
    assert steps[2] == (Event(ts(2), "formed", Gap(0, "fvg", "bull", 103.0, 101.0, ts(0), ts(2))),)
    assert engine.gaps("fvg", "bull")[0].ce == 102.0


def test_a_bear_fvg_spans_the_first_candles_low_to_the_third_candles_high():
    engine, _ = run(BEAR)

    assert engine.gaps() == (Gap(0, "fvg", "bear", 99.0, 97.0, ts(0), ts(2)),)


@pytest.mark.parametrize("middle", [(104.5, 105.0, 100.0, 100.5), (102.0, 105.0, 100.0, 102.0)])
def test_no_fvg_unless_the_middle_candle_closed_in_the_gaps_direction(middle):
    rows = [BULL[0], middle, BULL[2]]

    engine, steps = run(rows)

    assert steps == [(), (), ()]
    assert engine.gaps() == ()


def test_the_formation_bar_does_not_touch_its_gap_later_wicks_do():
    rows = [*BULL, (105.0, 105.5, 102.5, 104.0), (104.0, 104.5, 101.8, 103.5)]

    _, steps = run(rows)

    # Bar 2's low IS the top (Pine's DRB flag fires there); bar 3 enters the gap, bar 4 the CE.
    assert names(steps[2]) == [("formed", "fvg", "bull")]
    assert names(steps[3]) == [("touched", "fvg", "bull")]
    assert names(steps[4]) == [("ce", "fvg", "bull")]


FILL_ROWS = [*BULL, (104.0, 104.5, 100.5, 101.5), (102.5, 103.5, 100.0, 101.0)]


def test_a_wick_through_the_gap_does_not_fill_it_a_close_on_the_far_edge_does():
    _, steps = run(FILL_ROWS)

    # Bar 3 wicks to 100.5 under the bottom 101 but closes at 101.5; bar 4 closes at 101.
    assert names(steps[3]) == [("touched", "fvg", "bull"), ("ce", "fvg", "bull")]
    assert names(steps[4]) == [("filled", "fvg", "bull"), ("formed", "ifvg", "bear")]


def test_a_filled_bull_fvg_becomes_a_bear_ifvg_on_the_same_levels():
    engine, _ = run(FILL_ROWS)

    assert engine.gaps("fvg") == ()
    assert engine.gaps("ifvg") == (Gap(1, "ifvg", "bear", 103.0, 101.0, ts(0), ts(4), 0),)


def test_half_fill_ends_a_gap_on_a_wick_to_its_ce():
    rows = [*BULL, (105.0, 105.5, 102.0, 102.5)]

    half, half_steps = run(rows, FvgSettings(fvg_hide="Half Fill"))
    full, _ = run(rows)

    assert names(half_steps[3]) == [
        ("touched", "fvg", "bull"),
        ("ce", "fvg", "bull"),
        ("filled", "fvg", "bull"),
        ("formed", "ifvg", "bear"),
    ]
    assert [g.kind for g in half.gaps("ifvg")] == ["ifvg"]
    assert [g.id for g in full.gaps("fvg")] == [0]


def test_an_ifvg_can_end_on_the_bar_it_was_born():
    rows = [*BULL, (105.0, 105.5, 102.0, 104.0)]

    engine, steps = run(rows, FvgSettings(fvg_hide="Half Fill"))

    # The wick to the CE inverts the gap; the same bar's close 104 >= 103 fills the new bear iFVG.
    assert names(steps[3])[-2:] == [("formed", "ifvg", "bear"), ("filled", "ifvg", "bear")]
    assert engine.gaps("ifvg") == ()


def test_never_keeps_a_gap_through_any_close():
    rows = [*BULL, (103.0, 103.5, 99.5, 100.0)]

    engine, _ = run(rows, FvgSettings(fvg_hide="Never"))

    assert [g.id for g in engine.gaps("fvg")] == [0]
    assert engine.gaps("ifvg") == ()


def test_with_ifvgs_off_a_filled_gap_just_ends():
    rows = [*BULL, (103.0, 103.5, 99.5, 100.0)]

    engine, steps = run(rows, FvgSettings(ifvg=False))

    assert names(steps[3]) == [("touched", "fvg", "bull"), ("ce", "fvg", "bull"),
                               ("filled", "fvg", "bull")]  # fmt: skip
    assert engine.gaps("ifvg") == ()


def test_max_fvgs_pushes_the_oldest_gap_out_and_it_never_inverts():
    engine, steps = run(staircase(), FvgSettings(max_fvg=2))

    assert steps[4] == (
        Event(ts(4), "formed", Gap(2, "fvg", "bull", 112.0, 108.0, ts(2), ts(4))),
        Event(ts(4), "evicted", Gap(0, "fvg", "bull", 106.0, 102.0, ts(0), ts(2))),
    )
    inverted = [(g.top, g.bottom, g.source_id) for g in engine.gaps("ifvg", "bear")]
    assert inverted == [(112.0, 108.0, 2), (109.0, 105.0, 1)]


def test_max_ifvgs_keeps_only_the_newest_ifvgs():
    engine, steps = run(staircase(), FvgSettings(max_ifvg=1))

    # The gaps fill oldest first, so each new iFVG pushes out the one made just before it.
    assert [e.item.id for e in steps[5] if e.event == "evicted"] == [3, 4]
    assert [(g.id, g.top, g.source_id) for g in engine.gaps("ifvg")] == [(5, 112.0, 2)]


def test_a_bull_ifvg_ends_when_a_body_closes_below_it():
    rows = [*SMR_ROWS, (103.0, 103.5, 100.0, 101.0), (101.0, 101.5, 100.2, 100.4)]

    engine, steps = run(rows)

    # Bull iFVG 100.5-103: bar 7 only wicks under it, bar 8 closes at 100.4.
    assert ("filled", "ifvg", "bull") not in names(steps[7])
    assert ("filled", "ifvg", "bull") in names(steps[8])
    assert engine.gaps("ifvg", "bull") == ()


@pytest.mark.parametrize(("gap", "tracked"), [(2.5, True), (3.0, True), (3.5, False)])
def test_a_gap_taller_than_1_5_atr100_of_the_bar_before_the_middle_candle_is_not_tracked(
    gap, tracked
):
    engine, _ = run(spike(100, gap))

    assert len(engine.gaps()) == (1 if tracked else 0)


def test_the_size_filter_is_off_until_atr100_exists():
    engine, _ = run(spike(99, 3.5))

    # ATR(100) first exists on bar 99; this gap's first candle is bar 98.
    assert len(engine.gaps()) == 1


def test_max_atr_zero_turns_the_size_filter_off():
    engine, _ = run(spike(100, 3.5), FvgSettings(max_atr=0.0))

    assert len(engine.gaps()) == 1


def test_an_fvg_forms_across_the_cfd_weekend_and_dst_change_like_any_three_bars():
    # Friday 16:30 and 16:45 EST, then the first bar after the weekend, Sunday 18:00 EDT.
    times = [ny(2026, 3, 6, 16, 30), ny(2026, 3, 6, 16, 45), ny(2026, 3, 8, 18, 0)]

    engine, _ = run(BULL, times=times)

    assert engine.gaps() == (Gap(0, "fvg", "bull", 103.0, 101.0, times[0], times[2]),)


def test_the_smr_bands_are_rh_and_rl_by_a_ninth_and_the_fcls_by_a_27th_of_the_range():
    bands = smr_bands(*DR)

    assert bands == (
        Band("RHRL", 108.0, 105.0, 111.0),
        Band("RHRL", 81.0, 78.0, 84.0),
        Band("FCL", 99.0, 98.0, 100.0),
        Band("FCL", 90.0, 89.0, 91.0),
    )


BULL_SMR = Smr(3, "bull", 105.5, 103.0, 0, 2, 107.0, 104.5, ts(0), ts(6))


def test_a_bull_fvg_overlapping_a_bull_ifvg_on_a_level_band_is_a_bullish_smr():
    rows = shifted(SMR_ROWS, 4.0)

    engine, steps = run(rows, dr=DR)

    # FVG 103-105.5 and iFVG 104.5-107 overlap on 104.5-105.5, which touches the RH band 105-111.
    assert names(steps[6]) == [("touched", "fvg", "bear"), ("ce", "fvg", "bear"),
                               ("filled", "fvg", "bear"), ("formed", "ifvg", "bull"),
                               ("formed", "smr", "bull")]  # fmt: skip
    assert engine.smrs() == (BULL_SMR,)
    assert BULL_SMR.target == 107.0


@pytest.mark.parametrize(("shift", "dr"), [(0.0, DR), (4.0, (NAN, NAN))])
def test_no_smr_off_the_level_bands_or_without_a_dealing_range(shift, dr):
    # Unshifted, the overlap 100.5-101.5 sits between FCL2 98-100 and the RH band 105-111.
    engine, _ = run(shifted(SMR_ROWS, shift), dr=dr)

    assert engine.smrs() == ()
    assert len(engine.gaps("fvg", "bull")) == 1
    assert len(engine.gaps("ifvg", "bull")) == 1


def test_a_second_bull_fvg_inside_a_standing_smr_does_not_make_another():
    rows = [*shifted(SMR_ROWS, 4.0), (107.5, 108.0, 106.0, 107.0)]

    engine, steps = run(rows, dr=DR)

    # Bar 7 makes bull FVG 104.5-106, which also overlaps the iFVG on the RH band.
    assert names(steps[7]) == [("formed", "fvg", "bull"), ("touched", "ifvg", "bull")]
    assert engine.smrs() == (BULL_SMR,)


def test_a_close_below_the_fvg_breaks_the_bullish_smr():
    rows = [*shifted(SMR_ROWS, 4.0), (107.0, 107.5, 102.0, 102.5)]

    engine, steps = run(rows, dr=DR)

    assert names(steps[7]) == [("filled", "fvg", "bull"), ("formed", "ifvg", "bear"),
                               ("touched", "ifvg", "bull"), ("ce", "ifvg", "bull"),
                               ("filled", "ifvg", "bull"), ("broken", "smr", "bull")]  # fmt: skip
    assert steps[7][-1] == Event(ts(7), "broken", BULL_SMR)
    assert engine.smrs() == ()


def test_a_close_exactly_on_the_fvg_bottom_fills_it_but_does_not_break_its_smr():
    rows = [*shifted(SMR_ROWS, 4.0), (107.0, 107.5, 102.0, 103.0)]

    engine, _ = run(rows, dr=DR)

    # The fill is close <= bottom, the break close < bottom.
    assert engine.gaps("fvg", "bull") == ()
    assert engine.smrs() == (BULL_SMR,)


def test_the_mirror_image_is_a_bearish_smr_aimed_at_the_ifvg_bottom():
    rows = mirror(shifted(SMR_ROWS, 4.0), 189.0)  # maps the range 81-108 onto itself

    engine, _ = run(rows, dr=DR)

    # FVG 83.5-86 and iFVG 82-84.5 overlap on 83.5-84.5, which touches the RL band 78-84.
    smr = Smr(3, "bear", 86.0, 83.5, 0, 2, 84.5, 82.0, ts(0), ts(6))
    assert engine.smrs() == (smr,)
    assert smr.target == 82.0


LIFECYCLE_ROWS = [*shifted(SMR_ROWS, 4.0), (107.0, 107.5, 102.0, 102.5)]


def test_the_frames_hold_each_gap_and_smr_once_with_its_lifecycle():
    bars = frame(LIFECYCLE_ROWS)

    frames = fvg_frames(bars, TF, po3=27)  # bar 6 closes at 107.5: range 81-108

    na = pd.NA
    assert list(frames.gaps.drop(columns="end").itertuples(index=False, name=None)) == [
        (0, "fvg", "bull", 105.5, 103.0, 104.25, ts(0), ts(2), na, ts(4), ts(4), ts(7)),
        (1, "fvg", "bear", 107.0, 104.5, 105.75, ts(3), ts(5), na, ts(6), ts(6), ts(6)),
        (2, "ifvg", "bull", 107.0, 104.5, 105.75, ts(3), ts(6), 1, ts(7), ts(7), ts(7)),
        (4, "ifvg", "bear", 105.5, 103.0, 104.25, ts(0), ts(7), 0, na, na, na),
    ]
    assert frames.gaps["end"].fillna("open").tolist() == ["filled", "filled", "filled", "open"]
    assert list(frames.smrs.itertuples(index=False, name=None)) == [
        (3, "bull", 105.5, 103.0, 107.0, 0, 2, 107.0, 104.5, ts(0), ts(6), ts(7), "broken"),
    ]
    assert frames.events.iloc[-1].to_dict() == {
        "ts": ts(7), "event": "broken", "kind": "smr", "id": 3, "direction": "bull",
        "top": 105.5, "bottom": 103.0,
    }  # fmt: skip


def ids(rows):
    return rows["id"].tolist()


def test_open_gaps_lists_the_gaps_of_a_direction_live_after_a_bar():
    frames = fvg_frames(frame(LIFECYCLE_ROWS), TF, po3=27)

    assert ids(open_gaps(frames.gaps, ts(1))) == []
    assert ids(open_gaps(frames.gaps, ts(5))) == [1, 0]
    assert ids(open_gaps(frames.gaps, ts(5), "bear")) == [1]
    assert ids(open_gaps(frames.gaps, ts(6), "bear")) == []
    assert ids(open_gaps(frames.gaps, ts(6), "bull", kind="ifvg")) == [2]
    assert ids(open_gaps(frames.gaps, ts(7))) == []
    assert ids(open_gaps(frames.gaps, ts(7), kind="ifvg")) == [4]
    assert ids(open_smrs(frames.smrs, ts(6), "bull")) == [3]
    assert ids(open_smrs(frames.smrs, ts(7))) == []


def test_the_frames_match_the_engine_on_every_bar_of_a_random_walk():
    rng = np.random.default_rng(7)
    n = 800
    close = 100.0 + np.cumsum(rng.normal(0.0, 1.0, n))
    open_ = np.r_[100.0, close[:-1]]
    high = np.maximum(open_, close) + np.abs(rng.normal(0.0, 0.4, n))
    low = np.minimum(open_, close) - np.abs(rng.normal(0.0, 0.4, n))
    bars = frame(list(zip(open_, high, low, close)))
    po3 = po3_series(bars, TF, po3=9).tolist()
    engine = FvgEngine()

    frames = fvg_frames(bars, TF, po3=9)
    mismatches = []
    for i, (o, h, lo, c) in enumerate(zip(open_, high, low, close)):
        mult = auto_mult(c)
        engine.step(ts(i), o, h, lo, c, dr_low_for(c, po3[i], mult),
                    dr_low_for(c, po3[i], mult, 1))  # fmt: skip
        for kind in ("fvg", "ifvg"):
            for d in ("bull", "bear"):
                want = [g.id for g in engine.gaps(kind, d)]
                if ids(open_gaps(frames.gaps, ts(i), d, kind)) != want:
                    mismatches.append((i, kind, d))
        if ids(open_smrs(frames.smrs, ts(i))) != [s.id for s in engine.smrs()]:
            mismatches.append((i, "smr"))

    assert mismatches == []
    assert (frames.gaps["kind"] == "fvg").sum() > 20
    assert (frames.gaps["kind"] == "ifvg").sum() > 5
    assert len(frames.smrs) > 0


@pytest.mark.parametrize(
    "kwargs",
    [{"fvg_hide": "Full"}, {"ifvg_hide": "Always"}, {"max_fvg": 0}, {"max_smr": 21},
     {"max_atr": -1.0}],
)  # fmt: skip
def test_unknown_hide_modes_and_out_of_range_inputs_are_rejected(kwargs):
    with pytest.raises(ValueError):
        FvgSettings(**kwargs)


def test_gap_queries_reject_an_unknown_kind_or_direction():
    engine = FvgEngine()

    with pytest.raises(ValueError):
        engine.gaps("smr")
    with pytest.raises(ValueError):
        engine.smrs("up")
