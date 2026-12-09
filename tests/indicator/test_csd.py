import math
from datetime import datetime

import pandas as pd
import pytest

from po3bt.indicator.csd import (
    EVENT_COLUMNS,
    AdjacentZones,
    CsdEvent,
    CsdSettings,
    CsdTracker,
    CsdZones,
    adjacent_zones,
    alert_flags,
    events_frame,
    find_csds,
    gap_dim,
    goldbach_levels,
    zones_for,
    zones_frame,
)
from po3bt.indicator.po3 import dr_low_for
from po3bt.timeutil import NY

TF = 900
# PO3 27 at multiplier 1: a close in [108, 135) is partition 4. RH band 132 / 135 / 138, RL band
# 105 / 108 / 111, FCL2 band 125 / 126 / 127 (t1 of RH = 125), FCL1 band 116 / 117 / 118 (t1 of
# RL = 118), EQ 121.5.
ZONES_4 = CsdZones(4, 108.0, 135.0, 27.0, 121.5, 117.0, 126.0, 3.0, 1.0,
                   138.0, 132.0, 111.0, 105.0, 127.0, 125.0, 118.0, 116.0)  # fmt: skip
BELOW_RH = (128.0, 130.0, 127.0, 129.0)  # a bar under the RH band, so the next one can cross in
ABOVE_RL = (113.0, 114.0, 112.0, 113.0)  # a bar over the RL band
TAP = (131.0, 133.0, 130.5, 132.5)  # after BELOW_RH: crosses into RH, closes in partition 4
PIERCE = (132.5, 139.0, 132.0, 137.0)  # after TAP: above the band's top, closes in partition 5
LONG_TAP = (112.0, 112.5, 110.0, 110.5)  # after ABOVE_RL: crosses into RL
LONG_PIERCE = (110.5, 111.0, 104.0, 106.0)  # after LONG_TAP: below the band, partition 3


def make_bars(rows, ts=None):
    ts = [TF * i for i in range(len(rows))] if ts is None else ts
    o, h, lo, c = zip(*rows)
    return pd.DataFrame({"ts": ts, "open": o, "high": h, "low": lo, "close": c})


def detect(rows, ts=None, **settings):
    return find_csds(make_bars(rows, ts), TF, po3=27, settings=CsdSettings(**settings))


def summary(events):
    return [(e.ts, e.band, e.side, e.type, e.through) for e in events]


def test_the_zones_sit_at_ninths_and_twenty_sevenths_of_the_range():
    zones = zones_for(121.0, 27.0, 1.0)

    assert zones == ZONES_4
    assert zones.dr_low == dr_low_for(121.0, 27.0, 1.0)


def test_a_dr_shift_moves_the_zones_by_whole_ranges():
    zones = zones_for(121.0, 27.0, 1.0, dr_shift=-1)

    assert (zones.partition, zones.dr_low, zones.dr_high, zones.rh_hi) == (3, 81.0, 108.0, 111.0)


def test_the_multiplier_scales_the_range_back_to_price_units():
    zones = zones_for(1.0850, 27.0, 10000.0)

    # 10850 / 27 -> partition 401: 10827 .. 10854 in pips.
    assert zones.partition == 401
    assert zones.dr_low == pytest.approx(1.0827)
    assert zones.dr_high == pytest.approx(1.0854)
    assert zones.sub_step == pytest.approx(0.0003)


def test_the_adjacent_zones_repeat_the_lines_one_range_out():
    adjacent = adjacent_zones(ZONES_4)

    assert adjacent == AdjacentZones(
        162.0, 153.0, 144.0, 148.5, 165.0, 159.0, 154.0, 152.0, 145.0, 143.0,
        81.0, 90.0, 99.0, 94.5, 84.0, 78.0, 91.0, 89.0, 100.0, 98.0,
    )  # fmt: skip


@pytest.mark.parametrize(
    "g_lo, g_hi, dim",
    [
        (133.0, 136.0, 0),  # inside the RH band
        (125.0, 127.5, 0),  # 2 of 2.5 on the FCL2 band
        (130.0, 134.0, 8),  # 2 of 4 on the RH band
        (128.0, 130.0, 15),  # between the FCL2 and the RH band
        (130.0, 130.0, 15),  # no height
    ],
)
def test_a_gap_is_graded_by_how_much_of_it_lies_on_a_level_band(g_lo, g_hi, dim):
    graded = gap_dim(g_lo, g_hi, ZONES_4)

    assert graded == dim


def test_the_goldbach_pairs_mirror_around_eq_and_erd_sits_outside_the_range():
    levels = goldbach_levels(ZONES_4)

    assert list(levels) == ["RB", "OB", "FVG", "LV", "BR", "MB", "ERD"]
    assert levels["RB"] == pytest.approx((134.19, 108.81))
    assert levels["MB"] == pytest.approx((122.31, 120.69))
    assert levels["ERD"] == pytest.approx((137.997, 105.003))


def test_the_zones_frame_flags_a_new_dealing_range_and_the_premium_half():
    bars = make_bars([(c, c, c, c) for c in (121.0, 125.0, 136.0, 140.0, 100.0)])

    frame = zones_frame(bars, TF, po3=27)

    assert frame["partition"].tolist() == [4, 4, 5, 5, 3]
    assert frame["dr_low"].tolist() == [108.0, 108.0, 135.0, 135.0, 81.0]
    assert frame["dr_changed"].tolist() == [False, False, True, False, True]
    # EQ 121.5 in partition 4, 148.5 in 5, 94.5 in 3.
    assert frame["in_premium"].tolist() == [False, True, False, False, True]


def test_a_shallow_tap_and_a_down_close_past_the_fcl_is_a_type_1_short():
    tap = (131.0, 133.0, 124.0, 124.5)

    found = detect([BELOW_RH, tap])

    assert found == [
        CsdEvent(TF, "RH", "short", 1, 124.5, 125.0, 138.0, 135.0, 132.0, 125.0, 4,
                 133.0, TF, TF, None, TF, 133.0, 124.0),
    ]  # fmt: skip


@pytest.mark.parametrize(
    "tap_high, close, expected",
    [
        (133.0, 124.5, [(1, 125.0)]),
        (134.5, 131.0, []),  # a shallow tap needs the close past the FCL, not past the band
        (135.0, 131.0, [(2, 132.0)]),  # reaching the mid exactly counts as a type 2
        (137.0, 131.0, [(2, 132.0)]),
        (139.0, 131.0, [(2, 132.0)]),  # a pierce closing past the far edge is a type 2
    ],
)
def test_the_depth_of_the_tap_picks_the_short_type(tap_high, close, expected):
    bar = (close + 0.5, tap_high, close - 0.5, close)

    found = detect([BELOW_RH, bar])

    assert [(e.type, e.through) for e in found] == expected


def test_a_pierce_that_closes_back_through_the_mid_is_a_type_3_short():
    back = (137.0, 137.5, 133.0, 134.0)  # PIERCE closed in partition 5, one away: still armed

    found = detect([BELOW_RH, TAP, PIERCE, back])

    assert summary(found) == [(3 * TF, "RH", "short", 3, 135.0)]
    assert (found[0].tap, found[0].tap_ts, found[0].pierce_ts) == (139.0, 2 * TF, 2 * TF)


def test_a_bar_crossing_into_rh_and_closing_above_it_is_measured_against_the_next_range():
    cross_and_close_above = (131.0, 139.0, 130.5, 137.0)  # partition 5: its RH band is 159-165
    back = (137.0, 137.5, 133.0, 134.0)

    found = detect([BELOW_RH, cross_and_close_above, back])

    assert found == []


def test_a_type_3_needs_the_previous_close_past_the_mid():
    pin = (134.0, 139.0, 132.5, 133.0)  # pierces and closes back into the band from below

    found = detect([BELOW_RH, pin])

    assert found == []


def test_a_type_3_candidate_closing_past_the_far_edge_is_a_type_2():
    through_the_band = (137.0, 137.5, 130.0, 131.0)

    found = detect([BELOW_RH, TAP, PIERCE, through_the_band])

    assert summary(found) == [(3 * TF, "RH", "short", 2, 132.0)]


@pytest.mark.parametrize(
    "waiting, t3_window, expected",
    [(4, 5, [3]), (5, 5, []), (5, 6, [3])],
)
def test_the_type_3_reclaim_must_come_within_t3_window_bars_of_the_pierce(
    waiting, t3_window, expected
):
    above_mid = (136.0, 137.5, 135.5, 137.0)
    back = (137.0, 137.5, 133.0, 134.0)

    found = detect([BELOW_RH, TAP, PIERCE, *[above_mid] * waiting, back], t3_window=t3_window)

    assert [e.type for e in found] == expected


def test_an_up_candle_does_not_confirm_a_short_the_tap_waits_for_a_down_one():
    up_past_t1 = (124.0, 133.0, 123.5, 124.6)
    down_past_t1 = (124.6, 125.0, 122.0, 122.5)

    found = detect([BELOW_RH, up_past_t1, down_past_t1])

    assert summary(found) == [(2 * TF, "RH", "short", 1, 125.0)]
    assert found[0].arm_ts == TF


def test_the_tap_and_the_confirming_close_can_be_bars_apart():
    short_of_t1 = (132.5, 132.8, 127.0, 128.0)  # down, but not past 125
    past_t1 = (128.0, 128.5, 123.0, 124.0)

    found = detect([BELOW_RH, TAP, short_of_t1, past_t1])

    assert summary(found) == [(3 * TF, "RH", "short", 1, 125.0)]
    # The leg starts on the arm bar (it was the extreme): bars 1-3.
    assert (found[0].leg_ts, found[0].leg_hi, found[0].leg_lo) == (TF, 133.0, 123.0)


def test_a_deeper_tap_restarts_the_delivery_leg():
    above_mid = (137.0, 138.0, 135.5, 136.0)
    back = (136.0, 136.5, 133.0, 133.5)

    found = detect([BELOW_RH, TAP, PIERCE, above_mid, back])

    assert summary(found) == [(4 * TF, "RH", "short", 3, 135.0)]
    event = found[0]
    assert (event.arm_ts, event.tap_ts, event.pierce_ts, event.tap) == (TF, 2 * TF, 2 * TF, 139.0)
    assert (event.leg_ts, event.leg_hi, event.leg_lo) == (3 * TF, 138.0, 133.0)


def test_a_confirming_bar_that_is_the_deepest_tap_is_a_one_bar_leg():
    pin = (133.0, 136.0, 130.0, 130.5)

    found = detect([BELOW_RH, TAP, pin])

    assert summary(found) == [(2 * TF, "RH", "short", 2, 132.0)]
    assert (found[0].leg_ts, found[0].leg_hi, found[0].leg_lo) == (2 * TF, 136.0, 130.0)


def test_a_bar_already_in_the_band_never_arms_so_the_first_bar_cannot():
    in_band = (131.0, 133.0, 130.0, 132.5)
    still_in = (132.5, 133.5, 131.0, 133.0)
    down_past_t1 = (133.0, 133.2, 124.0, 124.5)

    found = detect([in_band, still_in, down_past_t1])

    assert found == []


def test_after_a_csd_the_band_must_be_left_and_entered_again():
    type_2 = (133.0, 135.0, 130.5, 131.0)
    still_in = (131.0, 134.0, 130.0, 130.5)
    below = (130.5, 131.0, 128.0, 129.0)
    again = (129.0, 133.0, 128.5, 129.5)
    past_t1 = (129.5, 130.0, 124.0, 124.5)

    found = detect([BELOW_RH, type_2, still_in, below, again, past_t1])

    assert summary(found) == [(TF, "RH", "short", 2, 132.0), (5 * TF, "RH", "short", 1, 125.0)]
    assert found[1].arm_ts == 4 * TF


@pytest.mark.parametrize(
    "window, waiting, expected",
    [
        ("Custom bars", 4, [1]),  # confirms on the 5th bar after the tap
        ("Custom bars", 5, []),  # the 6th is too late
        ("While valid", 5, [1]),
        ("While valid", 30, [1]),
    ],
)
def test_custom_bars_gives_the_confirmation_window_n_bars_after_the_tap(window, waiting, expected):
    up_below_band = (130.0, 131.0, 129.0, 130.5)
    past_t1 = (130.5, 131.0, 124.0, 124.5)

    found = detect([BELOW_RH, TAP, *[up_below_band] * waiting, past_t1], window=window)

    assert [e.type for e in found] == expected


@pytest.mark.parametrize(
    "gap_close, expected",
    [
        (140.0, [(1, 140.0)]),  # partition 5, one away: still armed against the old band
        (169.0, []),  # partition 6, two away: the tap is given up
    ],
)
def test_a_tap_is_given_up_once_price_is_accepted_two_partitions_away(gap_close, expected):
    tap = (113.0, 113.5, 110.0, 112.0)  # long tap at RL, shallow (110 > 108), down candle
    gap_up = (gap_close - 1.0, gap_close + 1.0, gap_close - 1.5, gap_close)

    found = detect([ABOVE_RL, tap, gap_up])

    assert [(e.type, e.close) for e in found] == expected


@pytest.mark.parametrize(
    "bars, expected",
    [
        ([(110.5, 119.0, 110.0, 118.5)], (1, 118.0)),  # shallow tap, up close past csd1_hi
        ([(109.5, 112.0, 108.0, 111.5)], (2, 111.0)),  # tap reaches RL, up close past the band
        ([LONG_TAP, LONG_PIERCE, (106.0, 110.0, 105.5, 109.0)], (3, 108.0)),
    ],
)
def test_the_long_side_mirrors_the_short_side_at_rl(bars, expected):
    found = detect([ABOVE_RL, *bars])

    assert summary(found) == [(len(bars) * TF, "RL", "long", *expected)]
    assert (found[0].top, found[0].mid, found[0].bot, found[0].t1) == (111.0, 108.0, 105.0, 118.0)


def test_a_long_type_3_pierce_into_the_lower_range_is_measured_against_the_frozen_band():
    back = (106.0, 110.0, 105.5, 109.0)

    found = detect([ABOVE_RL, LONG_TAP, LONG_PIERCE, back])

    # LONG_PIERCE closed in partition 3 (its RL is 81); the tap keeps the partition-4 band.
    assert (found[0].partition, found[0].mid, found[0].pierce_ts, found[0].tap) == (
        4, 108.0, 2 * TF, 104.0,
    )  # fmt: skip


def test_the_fcl_bands_are_scanned_only_when_asked():
    below = (122.0, 124.0, 121.8, 123.5)
    tap = (124.8, 125.5, 121.0, 121.2)  # shallow FCL2 tap, down close past EQ 121.5

    default = detect([below, tap])
    with_fcl = detect([below, tap], fcl=True)

    assert default == []
    assert summary(with_fcl) == [(TF, "FCL2", "short", 1, 121.5)]


def test_a_side_switched_off_finds_nothing():
    tap = (131.0, 133.0, 124.0, 124.5)

    found = detect([BELOW_RH, tap], short=False)

    assert found == []


def test_the_type_3_window_counts_bars_so_a_weekend_gap_does_not_age_the_pierce():
    friday = [int(datetime(2026, 12, 4, 16, m, tzinfo=NY).timestamp()) for m in (15, 30, 45)]
    sunday = int(datetime(2026, 12, 6, 18, 0, tzinfo=NY).timestamp())
    back = (136.5, 137.0, 133.0, 134.0)

    found = detect([BELOW_RH, TAP, PIERCE, back], ts=[*friday, sunday])

    assert summary(found) == [(sunday, "RH", "short", 3, 135.0)]
    assert found[0].pierce_ts == friday[2]


def test_the_alert_flags_mark_the_bars_with_a_long_or_a_short_csd():
    bars = make_bars([ABOVE_RL, (109.5, 112.0, 108.0, 111.5)])
    events = find_csds(bars, TF, po3=27)

    flags = alert_flags(bars, events)

    assert flags["csd_long"].tolist() == [False, True]
    assert flags["csd_short"].tolist() == [False, False]


def test_the_events_frame_has_one_row_per_event_and_keeps_its_columns_when_empty():
    back = (137.0, 137.5, 133.0, 134.0)
    events = detect([BELOW_RH, (131.0, 133.0, 124.0, 124.5), BELOW_RH, TAP, PIERCE, back])

    frame = events_frame(events)
    empty = events_frame([])

    assert frame[["ts", "type", "through"]].values.tolist() == [[TF, 1, 125.0], [5 * TF, 3, 135.0]]
    assert frame["pierce_ts"].isna().tolist() == [True, False]
    assert frame["pierce_ts"].iloc[1] == 4 * TF
    assert list(empty.columns) == list(EVENT_COLUMNS) and empty.empty


def test_the_live_tracker_finds_what_the_batch_finds():
    closes = [100 + 30 * math.sin(i / 7) + 6 * math.sin(i / 2.3) for i in range(400)]
    opens = [closes[0], *closes[:-1]]
    rows = [(o, max(o, c) + 0.8, min(o, c) - 0.8, c) for o, c in zip(opens, closes)]
    bars = make_bars(rows)
    settings = CsdSettings(fcl=True)
    tracker = CsdTracker(TF, settings=settings)

    batch = find_csds(bars, TF, settings=settings)
    live = [e for ts, row in zip(bars["ts"], rows) for e in tracker.update(int(ts), *row)]

    assert len(batch) > 0
    assert live == batch


@pytest.mark.parametrize(
    "kwargs", [{"window": "Bars"}, {"window_n": 0}, {"t3_window": 51}]
)
def test_settings_outside_the_pine_inputs_are_rejected(kwargs):
    with pytest.raises(ValueError):
        CsdSettings(**kwargs)
