import math
from datetime import datetime

import numpy as np
import pandas as pd

from po3bt.cfd.patterns import (
    Features,
    csd_signals,
    midnight_signals,
    orb_signals,
    sweep_signals,
)
from po3bt.timeutil import NY

DAY = datetime(2026, 12, 1).toordinal()  # a Tuesday


def ny(hour, minute=0):
    return int(datetime(2026, 12, 1, hour, minute, tzinfo=NY).timestamp())


def features(bars, *, london=(110.0, 100.0), asia=(108.0, 102.0), taken=None, smt=None,
             midnight_open=100.0, csd=None):  # fmt: skip
    """Features of one NY day of 5m bars given as (NY minute, high, low, close)."""
    ts = [ny(m // 60, m % 60) for m, *_ in bars]
    frame = pd.DataFrame({"ts": ts, "close_ts": [t + 300 for t in ts],
                          "open": [b[3] for b in bars], "high": [b[1] for b in bars],
                          "low": [b[2] for b in bars], "close": [b[3] for b in bars]})  # fmt: skip
    n = len(bars)
    inputs = pd.DataFrame({"smt_dir": smt or [0] * n, "dr_low": 90.0, "dr_range": 30.0,
                           "midnight_open": midnight_open}, index=range(n))  # fmt: skip

    def session(high, low):
        taken_hi, taken_lo = (taken or {}).get("high", -1), (taken or {}).get("low", -1)
        hi_col = [taken_hi if t >= taken_hi > 0 else -1 for t in ts]
        lo_col = [taken_lo if t >= taken_lo > 0 else -1 for t in ts]
        return pd.DataFrame({"high": high, "low": low, "high_taken_ts": hi_col,
                             "low_taken_ts": lo_col})  # fmt: skip

    empty_csd = pd.DataFrame(columns=["ts", "band", "side", "type", "tap"])
    return Features(frame, inputs, pd.DataFrame(), {"London": session(*london),
                    "Asia": session(*asia)}, session(120.0, 80.0),
                    csd if csd is not None else empty_csd,
                    np.array([m for m, *_ in bars]), np.full(n, DAY))  # fmt: skip


NY_AM_BARS = [(600, 108.0, 106.0, 107.0), (605, 109.0, 107.0, 108.5), (610, 111.0, 108.0, 110.5),
              (615, 110.8, 108.5, 109.0), (620, 109.5, 107.0, 107.5)]  # fmt: skip


def test_a_london_high_swept_in_ny_am_and_closed_back_below_is_a_short():
    f = features(NY_AM_BARS, taken={"high": ny(10, 10)})

    sig = sweep_signals(f, "london", with_smt=False)

    row = sig.iloc[0]
    # Swept at 10:10 (111 > 110, closed above), back below at 10:15: decided at its close.
    assert len(sig) == 1 and (row.decision_ts, row.dir) == (ny(10, 20), -1)
    assert (row.extreme, row.target) == (111.0, 100.0)  # the sweep's high; London's low


def test_the_sweep_needs_an_smt_on_it_when_asked():
    with_smt = features(NY_AM_BARS, taken={"high": ny(10, 10)}, smt=[0, 0, -1, 0, 0])
    without = features(NY_AM_BARS, taken={"high": ny(10, 10)})

    assert len(sweep_signals(with_smt, "london", with_smt=True)) == 1
    assert sweep_signals(without, "london", with_smt=True).empty


def test_a_sweep_outside_ny_am_or_never_closed_back_is_no_signal():
    late = [(m + 300, h, lo, c) for m, h, lo, c in NY_AM_BARS]  # 15:00 NY on
    held = [(600, 108.0, 106.0, 107.0), (605, 111.0, 108.0, 110.5), (610, 112.0, 110.2, 111.5),
            (615, 112.5, 110.6, 112.0), (620, 113.0, 111.0, 112.5)]  # fmt: skip

    outside = sweep_signals(features(late, taken={"high": ny(15, 10)}), "london", False)
    accepted = sweep_signals(features(held, taken={"high": ny(10, 5)}), "london", False)

    assert outside.empty and accepted.empty


def opening_range(close_after):
    bars = [(570 + 5 * k, 105.0 if k == 2 else 103.0, 100.0 if k == 4 else 101.0, 102.0)
            for k in range(6)]  # fmt: skip
    return bars + [(600, close_after + 0.5, close_after - 0.5, close_after)]


def test_the_opening_range_break_takes_the_first_close_outside_it():
    up = features(opening_range(106.0))
    down = features(opening_range(99.0))

    long_range, long_mid = orb_signals(up, "range").iloc[0], orb_signals(up, "mid").iloc[0]
    short = orb_signals(down, "range").iloc[0]

    assert (long_range.dir, long_range.extreme, long_mid.extreme) == (1, 100.0, 102.5)
    assert (short.dir, short.extreme) == (-1, 105.0)
    assert orb_signals(features(opening_range(103.0)), "range").empty  # never broke out


def test_midnight_fades_toward_the_00_ny_open_from_the_premium_side():
    bars = [(0, 101.0, 99.0, 100.5), (300, 106.0, 100.0, 105.0), (565, 104.0, 102.0, 103.0)]

    plain = midnight_signals(features(bars), after_sweep=False).iloc[0]
    no_sweep = midnight_signals(features(bars, london=(107.0, 101.0), asia=(108.0, 99.0)),
                                after_sweep=True)  # fmt: skip

    assert (plain.decision_ts, plain.dir, plain.extreme, plain.target) == (
        ny(9, 30), -1, 106.0, 100.0)  # fmt: skip
    assert no_sweep.empty  # London stayed under Asia's high: no manipulation on that side


def test_csd_signals_filter_the_bands_and_the_killzones():
    bars = [(150, 101.0, 99.0, 100.0), (400, 101.0, 99.0, 100.0)]  # 02:30 and 06:40 NY
    events = pd.DataFrame({"ts": [ny(2, 30), ny(6, 40)], "band": ["RH", "FCL1"],
                           "side": ["short", "long"], "type": [2, 1],
                           "tap": [103.0, 97.0]})  # fmt: skip
    f = features(bars, csd=events)

    all_bands = csd_signals(f, ("RH", "RL", "FCL2", "FCL1"), "all")
    rh_rl = csd_signals(f, ("RH", "RL"), "all")
    in_kz = csd_signals(f, ("RH", "RL", "FCL2", "FCL1"), "kz")

    assert all_bands["dir"].tolist() == [-1, 1] and all_bands["extreme"].tolist() == [103.0, 97.0]
    assert len(rh_rl) == 1 and in_kz["decision_ts"].tolist() == [ny(2, 35)]
    assert all(math.isnan(t) for t in all_bands["target"])
