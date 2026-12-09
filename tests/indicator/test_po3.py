import numpy as np
import pandas as pd
import pytest

from po3bt.indicator.po3 import (
    DR_WIDTH,
    Band,
    Po3Tracker,
    atr_series,
    auto_mult,
    auto_po3,
    bands_in,
    dr_low_for,
    po3_series,
    sma_series,
    tf_factor,
    true_range,
)


def make_bars(high, low, close):
    n = len(close)
    return pd.DataFrame(
        {
            "ts": [900 * i for i in range(n)],
            "close_ts": [900 * (i + 1) for i in range(n)],
            "open": [float(c) for c in close],
            "high": [float(h) for h in high],
            "low": [float(x) for x in low],
            "close": [float(c) for c in close],
            "volume": [1.0] * n,
            "n_minutes": [15] * n,
        }
    )


def flat_bars(close, n=30):
    """Bars with high == low == close, so every true range is 0."""
    return make_bars([close] * n, [close] * n, [close] * n)


def ramp_bars(n):
    """Constant close 100, bar i spans 100 +/- (i + 1) / 2, so TR[i] == i + 1."""
    half = [(i + 1) / 2 for i in range(n)]
    return make_bars([100 + h for h in half], [100 - h for h in half], [100] * n)


def test_auto_mult_thresholds():
    assert auto_mult(83049.86) == 1
    assert auto_mult(1.0) == 1
    assert auto_mult(0.99) == 1000
    assert auto_mult(0.1) == 1000
    assert auto_mult(0.09) == 1e4
    assert auto_mult(0.01) == 1e4
    assert auto_mult(0.009) == 1e5
    assert auto_mult(0.001) == 1e5
    assert auto_mult(0.0009) == 1e6
    assert auto_mult(0.0) == 1


def test_tf_factor_examples():
    assert tf_factor(900) == 1.0
    assert tf_factor(3600) == 2.5
    assert tf_factor(14400) == 4.0


@pytest.mark.parametrize(
    "tf_secs, expected",
    [
        (60, 1.0),
        (1800, 1.0),
        (1801, 2.5),
        (3600, 2.5),
        (3601, 4.0),
        (14400, 4.0),
        (14401, 8.0),
        (86400, 8.0),
        (86401, 20.0),
        (604800, 20.0),
        (604801, 50.0),
    ],
)
def test_tf_factor_boundaries(tf_secs, expected):
    assert tf_factor(tf_secs) == expected


def test_auto_po3_examples():
    assert auto_po3(420.99) == 243
    assert auto_po3(421.0) == 729
    assert auto_po3(100) == 81
    assert auto_po3(5.19) == 3


@pytest.mark.parametrize(
    "threshold, below, at",
    [
        (5.2, 3, 9),
        (15.6, 9, 27),
        (46.8, 27, 81),
        (140.0, 81, 243),
        (421.0, 243, 729),
        (1263.0, 729, 2187),
        (3788.0, 2187, 6561),
        (11363.0, 6561, 19683),
        (34092.0, 19683, 59049),
        (102276.0, 59049, 177147),
    ],
)
def test_auto_po3_ladder_is_strict_less_than(threshold, below, at):
    assert auto_po3(np.nextafter(threshold, 0.0)) == below
    assert auto_po3(threshold) == at


def test_auto_po3_above_ladder_is_top_tier():
    assert auto_po3(1e9) == 177147


def test_dr_width_factors():
    assert DR_WIDTH == {
        "Narrowest (÷9)": 1 / 9,
        "Narrower (÷3)": 1 / 3,
        "Auto": 1,
        "Wider (×3)": 3,
        "Widest (×9)": 9,
    }


def test_dr_low_for_example():
    assert dr_low_for(4158.0, 81, 1) == 4131.0


def test_dr_low_for_scales_by_mult():
    assert dr_low_for(0.5, 27, 1000) == pytest.approx(0.486)


def test_dr_low_for_dr_shift_moves_whole_ranges():
    assert dr_low_for(4158.0, 81, 1, dr_shift=1) == 4212.0
    assert dr_low_for(4158.0, 81, 1, dr_shift=-1) == 4050.0


def test_bands_in_contains_every_band_of_neighbouring_ranges():
    bands = bands_in(4160, 4160, 4131, 81)

    assert Band("RHRL", 4131, 4122, 4140) in bands
    assert Band("FCL", 4158, 4155, 4161) in bands
    assert Band("EQ", 4171.5, 4168.5, 4174.5) in bands
    assert Band("FCL", 4185, 4182, 4188) in bands
    assert Band("RHRL", 4212, 4203, 4221) in bands
    assert Band("FCL", 4104, 4101, 4107) in bands


def test_bands_in_excludes_bands_beyond_one_range_either_side():
    bands = bands_in(4160, 4160, 4131, 81)

    assert 4077 not in [band.mid for band in bands]


def test_bands_in_finds_band_in_next_range_up():
    assert Band("FCL", 4239, 4236, 4242) in bands_in(4237, 4237, 4131, 81)


def test_bands_in_is_sorted_by_mid():
    mids = [band.mid for band in bands_in(4160, 4300, 4131, 81)]

    assert mids == sorted(mids)


def test_bands_in_returns_one_rhrl_per_boundary():
    bands = bands_in(4160, 4160, 4131, 81)

    rhrl_mids = [band.mid for band in bands if band.kind == "RHRL"]

    assert rhrl_mids == [4131, 4212]
    assert len({(band.kind, band.mid) for band in bands}) == len(bands)


def test_bands_in_wide_candle_gets_every_boundary_once():
    bands = bands_in(4000, 4400, 4131, 81)

    rhrl_mids = [band.mid for band in bands if band.kind == "RHRL"]

    assert rhrl_mids == [3969, 4050, 4131, 4212, 4293, 4374, 4455]
    assert len(set(rhrl_mids)) == len(rhrl_mids)


def test_bands_in_widths():
    bands = bands_in(4160, 4160, 4131, 81)

    half_widths = {band.kind: (band.hi - band.lo) / 2 for band in bands}

    assert half_widths == {"RHRL": 9, "FCL": 3, "EQ": 3}


def test_bands_in_rejects_non_positive_range():
    with pytest.raises(ValueError):
        bands_in(4160, 4160, 4131, 0)


def test_po3_series_flat_btc_bars_use_price_target():
    bars = flat_bars(83049.86)

    result = po3_series(bars, 900)

    assert len(result) == 30
    assert (result == 243).all()


def test_po3_series_wider_dr_width_is_one_tier_up():
    bars = flat_bars(83049.86)

    result = po3_series(bars, 900, dr_width="Wider (×3)")

    assert (result == 729).all()


def test_po3_series_keeps_the_input_index():
    bars = flat_bars(83049.86, n=3)
    bars.index = [10, 11, 12]

    result = po3_series(bars, 900)

    assert list(result.index) == [10, 11, 12]


def test_po3_series_unknown_dr_width_raises():
    with pytest.raises(ValueError):
        po3_series(flat_bars(83049.86), 900, dr_width="Huge")


def test_po3_series_manual_po3_accepts_numeric_string():
    result = po3_series(flat_bars(83049.86), 900, po3="81")

    assert (result == 81).all()


def test_po3_series_manual_po3_accepts_int():
    result = po3_series(flat_bars(83049.86), 900, po3=729)

    assert (result == 729).all()


def test_po3_series_ignores_atr_until_smoothed_atr_exists():
    high = [100.5] * 30
    low = [-899.5] * 30
    bars = make_bars(high, low, [100.0] * 30)

    result = po3_series(bars, 900)

    # price_target is only 0.5 -> 3; ATR 1000 first reaches atr_smooth on bar 17 -> 3000 -> 2187
    assert list(result[:17]) == [3.0] * 17
    assert list(result[17:]) == [2187.0] * 13


def test_po3_series_min_dr_ticks_bump_ladder():
    bars = flat_bars(100.0, n=1)

    assert po3_series(bars, 900, po3="3", mintick=0.2)[0] == 3
    assert po3_series(bars, 900, po3="3", mintick=1.0)[0] == 9
    assert po3_series(bars, 900, po3="3", mintick=4.0)[0] == 27
    assert po3_series(bars, 900, po3="3", mintick=20.0)[0] == 81


def test_po3_series_min_dr_ticks_bump_leaves_large_enough_po3_alone():
    bars = flat_bars(100.0, n=1)

    assert po3_series(bars, 900, po3="81", mintick=0.2)[0] == 81


def test_po3_series_min_dr_ticks_bump_respects_upper_bound():
    bars = flat_bars(100.0, n=1)

    assert po3_series(bars, 900, po3="177147", mintick=1e9)[0] == 531441
    assert po3_series(bars, 900, po3="59049", mintick=1e9)[0] == 531441
    assert po3_series(bars, 900, po3="19683", mintick=1e9)[0] == 531441


def test_po3_series_mult_is_chosen_per_bar():
    bars = make_bars([2.0, 0.9], [2.0, 0.9], [2.0, 0.9])

    # min_dr_ticks = 5 * 0.001 * mult: 0.005 for close 2.0, 5 for close 0.9 (mult 1000)
    result = po3_series(bars, 900, po3="3", mintick=0.001)

    assert list(result) == [3.0, 9.0]


def test_true_range_first_bar_is_high_minus_low():
    tr = true_range(np.array([110.0]), np.array([105.0]), np.array([108.0]))

    assert list(tr) == [5.0]


def test_true_range_uses_gap_to_previous_close():
    high = np.array([101.0, 110.0, 95.0])
    low = np.array([99.0, 105.0, 90.0])
    close = np.array([100.0, 108.0, 92.0])

    tr = true_range(high, low, close)

    assert list(tr) == [2.0, 10.0, 18.0]


def test_atr_series_is_na_until_bar_13_then_sma_of_first_14_true_ranges():
    bars = ramp_bars(16)

    atr = atr_series(bars["high"].to_numpy(), bars["low"].to_numpy(), bars["close"].to_numpy())

    assert np.isnan(atr[:13]).all()
    assert atr[13] == pytest.approx(7.5)


def test_atr_series_continues_with_wilder_rma():
    bars = ramp_bars(16)

    atr = atr_series(bars["high"].to_numpy(), bars["low"].to_numpy(), bars["close"].to_numpy())

    alpha = 1 / 14
    assert atr[14] == alpha * 15 + (1 - alpha) * 7.5
    assert atr[15] == alpha * 16 + (1 - alpha) * atr[14]


def test_atr_series_shorter_than_length_is_all_na():
    bars = ramp_bars(13)

    atr = atr_series(bars["high"].to_numpy(), bars["low"].to_numpy(), bars["close"].to_numpy())

    assert len(atr) == 13
    assert np.isnan(atr).all()


def test_sma_series_needs_a_full_window_of_non_na_values():
    values = np.array([np.nan, np.nan, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0])

    result = sma_series(values, 5)

    assert np.isnan(result[:6]).all()
    assert result[6] == pytest.approx(3.0)
    assert result[7] == pytest.approx(4.0)


def test_sma_series_shorter_than_window_is_all_na():
    assert np.isnan(sma_series(np.array([1.0, 2.0]), 5)).all()


@pytest.mark.parametrize(
    "price, kind, mult",
    [
        (1.0853, "forex", 1e4),
        (0.6512, "forex", 1e4),
        (151.23, "forex_jpy", 100),
        (2650.0, "metal", 1),
        (0.5, "index", 1000),
        (0.5, "other", 1000),
    ],
)
def test_auto_mult_by_kind(price, kind, mult):
    assert auto_mult(price, kind) == mult


@pytest.mark.parametrize(
    "close, kind, mintick",
    [(1.08, "forex", 0.00001), (151.5, "forex_jpy", 0.001)],
)
def test_po3_series_forex_works_in_pips(close, kind, mintick):
    # Price target 1.08 * 10000 * 0.005 = 54 (151.5 * 100 * 0.005 = 75.75) -> the 81 tier. The
    # crypto multiplier would see 0.0054 / 0.7575 and fall to the bottom tier.
    result = po3_series(flat_bars(close), 900, mintick=mintick, kind=kind)

    assert (result == 81).all()
    assert (po3_series(flat_bars(close), 900, mintick=mintick) == 3).all()


def test_po3_series_unknown_kind_raises():
    with pytest.raises(ValueError, match="kind"):
        po3_series(flat_bars(1.08), 900, kind="fx")


@pytest.mark.parametrize(
    "kind, base, po3, dr_width",
    [
        ("crypto", 83000.0, "Auto", "Auto"),
        ("forex", 1.08, "Auto", "Wider (×3)"),
        ("metal", 2650.0, "81", "Auto"),
    ],
)
def test_po3_tracker_equals_po3_series_bar_for_bar(kind, base, po3, dr_width):
    rng = np.random.default_rng(4)
    close = base * np.exp(np.cumsum(rng.normal(0.0, 0.003, 300)))
    high = close * (1 + np.abs(rng.normal(0.0, 0.002, 300)))
    low = close * (1 - np.abs(rng.normal(0.0, 0.002, 300)))
    bars = make_bars(high, low, close)
    tracker = Po3Tracker(900, po3=po3, dr_width=dr_width, mintick=0.00001, kind=kind)

    tracked = [tracker.update(h, lo, c) for h, lo, c in zip(high, low, close)]

    series = po3_series(bars, 900, po3=po3, dr_width=dr_width, mintick=0.00001, kind=kind)
    assert tracked == series.tolist()
    assert len(set(tracked)) > 1 or po3 != "Auto"


def test_po3_tracker_validates_like_po3_series():
    with pytest.raises(ValueError, match="kind"):
        Po3Tracker(900, kind="fx")
    with pytest.raises(ValueError, match="dr_width"):
        Po3Tracker(900, dr_width="Huge")
