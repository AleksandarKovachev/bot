import math

import pandas as pd
import pytest

from po3bt.indicator.po3 import Band, bands_in, po3_series
from po3bt.signals.mid_reaction import (
    MidReactionCfg,
    mid_reaction,
    mid_reaction_series,
    reaction_strength,
)

# The D=81 grid with dr_low=4131 used by the brief's examples:
# RHRL 4131 [4122, 4140], FCL 4158 [4155, 4161], EQ 4171.5, FCL 4185, RHRL 4212 [4203, 4221].
D = 81.0
DR_LOW = 4131.0

RL = Band("RHRL", 4131.0, 4122.0, 4140.0)
RH = Band("RHRL", 4212.0, 4203.0, 4221.0)
FCL = Band("FCL", 4158.0, 4155.0, 4161.0)

FIRST_BAR = (4160.0, 4162.0, 4130.0, 4135.0)
RH_BAR = (4200.0, 4213.0, 4198.0, 4205.0)
FCL_BAR = (4150.0, 4159.0, 4149.0, 4152.0)
CONFLICT_BAR = (4171.0, 4213.0, 4130.0, 4171.0)


def react(bar, cfg=None):
    o, h, l, c = bar
    bands = bands_in(l, h, DR_LOW, D)
    return mid_reaction(o, h, l, c, bands, cfg or MidReactionCfg())


def test_touch_from_above_and_close_above_mid_is_up_on_the_rl():
    result = react(FIRST_BAR)

    assert result == (1, RL, "signal")


def test_touch_from_below_and_close_below_mid_is_down_on_the_rh():
    result = react(RH_BAR)

    assert result == (-1, RH, "signal")


def test_fcl_touched_from_below_is_down_on_the_fcl():
    result = react(FCL_BAR)

    assert result == (-1, FCL, "signal")


def test_kinds_filter_excludes_other_band_kinds():
    result = react(FCL_BAR, MidReactionCfg(kinds=frozenset({"RHRL"})))

    assert result == (0, None, "none")


def test_outside_band_close_rule_rejects_close_inside_the_band():
    result = react(FIRST_BAR, MidReactionCfg(close_rule="outside_band"))

    assert result == (0, None, "none")


def test_outside_band_close_rule_accepts_close_beyond_the_band():
    bar = (4160.0, 4162.0, 4130.0, 4145.0)

    result = react(bar, MidReactionCfg(close_rule="outside_band"))

    assert result == (1, RL, "signal")


def test_inside_band_close_rule_accepts_close_within_the_band():
    result = react(FIRST_BAR, MidReactionCfg(close_rule="inside_band"))

    assert result == (1, RL, "signal")


def test_inside_band_close_rule_rejects_close_beyond_the_band():
    bar = (4160.0, 4162.0, 4130.0, 4145.0)

    result = react(bar, MidReactionCfg(close_rule="inside_band"))

    assert result == (0, None, "none")


def test_any_close_rule_accepts_a_close_back_through_the_mid():
    bar = (4160.0, 4162.0, 4130.0, 4128.0)

    strict = react(bar)
    relaxed = react(bar, MidReactionCfg(close_rule="any"))

    assert strict == (0, None, "none")
    assert relaxed == (1, RL, "signal")


def test_touching_both_sides_is_a_conflict():
    result = react(CONFLICT_BAR)

    assert result == (0, None, "conflict")


def test_conflict_needs_both_sides_to_pass_the_close_rule():
    cfg = MidReactionCfg(close_rule="inside_band")

    result = react(CONFLICT_BAR, cfg)

    assert result == (-1, Band("EQ", 4171.5, 4168.5, 4174.5), "signal")


def test_continuation_flips_the_direction_from_above():
    result = react(FIRST_BAR, MidReactionCfg(direction="continuation"))

    assert result == (-1, RL, "signal")


def test_continuation_flips_the_direction_from_below():
    result = react(RH_BAR, MidReactionCfg(direction="continuation"))

    assert result == (1, RH, "signal")


def test_continuation_does_not_turn_a_conflict_into_a_signal():
    result = react(CONFLICT_BAR, MidReactionCfg(direction="continuation"))

    assert result == (0, None, "conflict")


def test_touch_band_uses_the_band_edge_instead_of_the_mid():
    bar = (4160.0, 4162.0, 4139.0, 4141.0)

    by_mid = react(bar)
    by_band = react(bar, MidReactionCfg(touch="band"))

    assert by_mid == (0, None, "none")
    assert by_band == (1, RL, "signal")


def test_touch_band_from_below_uses_the_lower_edge():
    bar = (4201.0, 4210.0, 4199.0, 4202.0)

    by_mid = react(bar)
    by_band = react(bar, MidReactionCfg(touch="band"))

    assert by_mid == (0, None, "none")
    assert by_band == (-1, RH, "signal")


def test_several_candidates_on_one_side_pick_the_mid_nearest_the_low():
    bands = [Band("RHRL", 100.0, 99.0, 101.0), Band("FCL", 104.0, 103.5, 104.5)]

    result = mid_reaction(110.0, 111.0, 99.0, 108.0, bands, MidReactionCfg())

    assert result == (1, bands[0], "signal")


def test_several_candidates_on_one_side_pick_the_mid_nearest_the_high():
    bands = [Band("FCL", 106.0, 105.5, 106.5), Band("RHRL", 110.0, 109.0, 111.0)]

    result = mid_reaction(100.0, 111.0, 99.0, 102.0, bands, MidReactionCfg())

    assert result == (-1, bands[1], "signal")


def test_touch_requires_the_open_strictly_on_the_far_side_of_the_mid():
    bands = [Band("RHRL", 100.0, 99.0, 101.0)]

    opens_on_mid = mid_reaction(100.0, 105.0, 99.0, 104.0, bands, MidReactionCfg())
    low_just_above = mid_reaction(105.0, 106.0, 100.5, 104.0, bands, MidReactionCfg())
    low_on_mid = mid_reaction(105.0, 106.0, 100.0, 104.0, bands, MidReactionCfg())

    assert opens_on_mid[2] == "none"
    assert low_just_above[2] == "none"
    assert low_on_mid == (1, bands[0], "signal")


def test_no_bands_is_none():
    result = mid_reaction(100.0, 101.0, 99.0, 100.0, [], MidReactionCfg())

    assert result == (0, None, "none")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"touch": "wick"},
        {"close_rule": "below"},
        {"direction": "sideways"},
        {"kinds": frozenset({"RHRL", "XYZ"})},
    ],
)
def test_cfg_rejects_unknown_values(kwargs):
    with pytest.raises(ValueError):
        MidReactionCfg(**kwargs)


def make_series_bars(rows):
    n = len(rows)
    return pd.DataFrame(
        {
            "ts": [900 * i for i in range(n)],
            "close_ts": [900 * (i + 1) for i in range(n)],
            "open": [float(r[0]) for r in rows],
            "high": [float(r[1]) for r in rows],
            "low": [float(r[2]) for r in rows],
            "close": [float(r[3]) for r in rows],
            "volume": [1.0] * n,
            "n_minutes": [15] * n,
        }
    )


# Auto po3 on the 15m timeframe with fewer than 18 bars is driven by price alone
# (ATR is not ready), so close 9500 -> po3 81 and close ~9345 -> po3 27 (tier edge at 9360).
SERIES_ROWS = [
    (9500, 9510, 9490, 9500),  # po3 81, grid dr_low 9477
    (9350, 9352, 9341, 9345),  # touches FCL 9342 of the previous bar's D=81 grid from above
    (9347, 9351.5, 9346, 9348),  # touches FCL 9351 of bar 1's D=27 grid from below
    (9348, 9349, 9347, 9348),  # nothing touched
]


def test_series_marks_the_grid_in_force_from_the_previous_bar():
    bars = make_series_bars(SERIES_ROWS)

    po3 = po3_series(bars, 900)
    out = mid_reaction_series(bars, 900, MidReactionCfg())

    assert po3.tolist() == [81.0, 27.0, 27.0, 27.0]
    assert out.loc[1, "dir"] == 1
    assert out.loc[1, "kind"] == "FCL"
    assert out.loc[1, "mid"] == pytest.approx(9342.0)
    assert out.loc[1, "reason"] == "signal"
    assert out.loc[2, "dir"] == -1
    assert out.loc[2, "kind"] == "FCL"
    assert out.loc[2, "mid"] == pytest.approx(9351.0)
    assert out.loc[2, "reason"] == "signal"


def test_series_has_one_row_per_bar_with_close_ts_and_typed_columns():
    bars = make_series_bars(SERIES_ROWS)

    out = mid_reaction_series(bars, 900, MidReactionCfg())

    assert list(out.columns) == ["close_ts", "dir", "kind", "mid", "strength", "reason"]
    assert len(out) == len(bars)
    assert out["close_ts"].tolist() == bars["close_ts"].tolist()
    assert out["close_ts"].dtype == "int64"
    assert out["dir"].dtype == "int64"
    assert out["mid"].dtype == "float64"


def test_series_first_bar_and_untouched_bars_are_none():
    bars = make_series_bars(SERIES_ROWS)

    out = mid_reaction_series(bars, 900, MidReactionCfg())

    for i in (0, 3):
        assert out.loc[i, "dir"] == 0
        assert out.loc[i, "kind"] is None
        assert math.isnan(out.loc[i, "mid"])
        assert out.loc[i, "reason"] == "none"


def test_series_applies_the_cfg_direction():
    bars = make_series_bars(SERIES_ROWS)

    out = mid_reaction_series(bars, 900, MidReactionCfg(direction="continuation"))

    assert out["dir"].tolist() == [0, -1, 1, 0]


def test_series_with_manual_po3_uses_that_grid():
    rows = [(4135, 4136, 4134, 4135), FIRST_BAR]
    bars = make_series_bars(rows)

    out = mid_reaction_series(bars, 900, MidReactionCfg(), po3=81)

    assert out.loc[1, "dir"] == 1
    assert out.loc[1, "kind"] == "RHRL"
    assert out.loc[1, "mid"] == pytest.approx(4131.0)


def test_series_scales_sub_dollar_prices_with_the_previous_close_multiplier():
    # close 0.5 -> mult 1000, po3 81 -> D 0.081, dr_low = floor(500 / 81) * 81 / 1000 = 0.486
    rows = [(0.5, 0.5, 0.5, 0.5), (0.49, 0.495, 0.485, 0.49)]
    bars = make_series_bars(rows)

    out = mid_reaction_series(bars, 900, MidReactionCfg(), po3=81)

    assert out.loc[1, "dir"] == 1
    assert out.loc[1, "kind"] == "RHRL"
    assert out.loc[1, "mid"] == pytest.approx(0.486)


def test_series_of_no_bars_is_empty_with_the_columns():
    bars = make_series_bars([])

    out = mid_reaction_series(bars, 900, MidReactionCfg())

    assert list(out.columns) == ["close_ts", "dir", "kind", "mid", "strength", "reason"]
    assert len(out) == 0


def test_strength_is_the_close_distance_past_the_mid_in_half_band_widths():
    band = Band("RHRL", 4131.0, 4117.5, 4144.5)

    result = reaction_strength(4140.0, band)

    assert result == pytest.approx(9 / 13.5)


def test_series_strength_is_nan_without_a_signal_and_the_ratio_with_one():
    bars = make_series_bars([(4135, 4136, 4134, 4135), FIRST_BAR])

    out = mid_reaction_series(bars, 900, MidReactionCfg(), po3=81)

    assert math.isnan(out.loc[0, "strength"])
    assert out.loc[1, "strength"] == pytest.approx((4135 - 4131) / (4140 - 4131))
