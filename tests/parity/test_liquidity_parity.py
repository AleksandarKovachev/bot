import math
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from po3bt.indicator.liquidity import LiquidityCfg, parity_frame
from po3bt.liquidity_parity import (
    LIQ_PX,
    compare_liquidity,
    port_liquidity,
    read_liquidity_export,
)
from po3bt.parity import ExportError
from po3bt.timeutil import NY


def ny(hour, minute=0):
    return int(datetime(2026, 1, 6, hour, minute, tzinfo=NY).timestamp())


def bars():
    """15m bars, London's high 97 at 06:00 (offered at 07:00), swept at 07:30."""
    rows = []
    for ts in range(ny(5), ny(8), 900):
        high, low, close = {ny(6): (97.0, 88.5, 89.0), ny(7, 30): (97.5, 96.0, 96.5)}.get(
            ts, (89.5, 88.5, 89.0))
        rows.append((ts, close, high, low, close))
    return pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close"])


def export(tmp_path, frame, warm_up=0, change=None):
    """A TradingView-like export of the bars with the port's PX values (warm_up empty rows)."""
    n = len(frame)
    px = parity_frame(frame, 900, "index", [81.0] * n, [27.0] * n,
                      cfg=LiquidityCfg(engineered=False, day=False, week=False))  # fmt: skip
    out = pd.DataFrame({"time": frame["ts"], **{c: frame[c] for c in ("open", "high", "low",
                                                                       "close")},  # fmt: skip
                        "PX dr_low": 81.0, "PX dr_range": 27.0,
                        "PX liq_hi": px["liq_hi"], "PX liq_lo": px["liq_lo"],
                        "PX liq_swept_hi": px["liq_swept_hi"],
                        "PX liq_swept_lo": px["liq_swept_lo"]})  # fmt: skip
    for title in LIQ_PX:
        out.loc[: warm_up - 1, title] = np.nan
    if change is not None:
        out.loc[change[0], change[1]] = change[2]
    path = tmp_path / "export.csv"
    out.to_csv(path, index=False)
    return path


def check(path, skip=0):
    tv = read_liquidity_export(path)
    port = port_liquidity(tv, 900, "index", 0.01, LiquidityCfg(day=False, week=False))
    return compare_liquidity(tv, port, 0.01, skip)


def test_an_export_that_matches_the_port_has_no_mismatch(tmp_path):
    report = check(export(tmp_path, bars()))

    assert report["bars"] == 12 and report["mismatches"] == {c: 0 for c in report["mismatches"]}


def test_a_changed_level_is_reported_with_its_bar(tmp_path):
    report = check(export(tmp_path, bars(), change=(8, "PX liq_hi", 96.0)))  # the 07:00 bar

    assert report["mismatches"]["liq_hi"] == 1
    assert report["first"][0][:2] == (ny(7), "liq_hi")


def test_the_warm_up_bars_are_skipped(tmp_path):
    report = check(export(tmp_path, bars(), warm_up=2), skip=3)

    assert report["bars"] == 12 - 2 - 3


def test_an_export_without_the_liquidity_plots_is_rejected(tmp_path):
    path = tmp_path / "export.csv"
    pd.DataFrame({"time": [1], "open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0],
                  "PX dr_low": [1.0]}).to_csv(path, index=False)  # fmt: skip

    with pytest.raises(ExportError, match="PX liq_hi"):
        read_liquidity_export(path)


def test_an_empty_level_equals_an_empty_level(tmp_path):
    report = check(export(tmp_path, bars()))

    tv = read_liquidity_export(export(tmp_path, bars()))
    assert tv["liq_hi"].isna().any() and math.isnan(tv["liq_hi"].iloc[0])
    assert report["mismatches"]["liq_hi"] == 0


def test_the_port_runs_without_the_week_like_the_export():
    # Three weeks of hourly bars: the second (full) week's high 97 would be the third week's PW.
    start = int(datetime(2026, 1, 5, 0, tzinfo=NY).timestamp())  # Monday (a partial first week)
    ts = np.arange(start, start + 18 * 86400, 3600, dtype=np.int64)
    high = np.where(ts == int(datetime(2026, 1, 14, 10, tzinfo=NY).timestamp()), 97.0, 89.5)
    tv = pd.DataFrame({"ts": ts, "open": 89.0, "high": high, "low": 88.5, "close": 89.0,
                       "dr_low": 81.0, "dr_range": 27.0})  # fmt: skip

    port = port_liquidity(tv, 3600, "index", 0.01, LiquidityCfg(sessions=(), day=False))

    assert port["liq_hi"].isna().all()  # no PW: v28.4 takes it from a weekly request
