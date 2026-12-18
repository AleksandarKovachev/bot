import math
from datetime import date

import numpy as np
import pytest

from fixtures.matrix_days import purge_day, reversal_day
from fixtures.ny_bars import ny, put, trading_days
from po3bt.cfd.matrix import build_matrix_inputs, find_matrix_setups
from po3bt.indicator.sweeper import DAY_NAMES, trading_day
from po3bt.parity import ExportError
from po3bt.setup_parity import (
    BOOK_PX,
    DAY_COLUMNS,
    DAY_PX,
    SETUP_PX,
    compare_day_levels,
    compare_setups,
    export_day_levels,
    main,
    parse_tf,
    port_setups,
    read_setup_export,
    setup_code,
    tracker_day_levels,
)


def export(tmp_path, bars, tf_s, change=None, drop=(), shift=None):
    """A TradingView-like export of the bars: their trackers' day levels and the port's own book
    and setup columns (`change` = (ts, title, value) edits one bar; `shift` = (title, n) moves
    the column's nonzero values n bars later; `drop` removes columns)."""
    tv = bars[["ts", "open", "high", "low", "close"]].copy()
    ours = tracker_day_levels(bars, tf_s)
    day = trading_day(tv["ts"].to_numpy())
    for name, column in zip(DAY_NAMES, DAY_COLUMNS):
        tv[column] = [ours.get(int(d), {}).get(name, math.nan) for d in day]
    port = port_setups(tv, tf_s)
    out = tv.rename(columns={"ts": "time"})
    for title, column in zip(DAY_PX, DAY_COLUMNS):
        out[title] = tv[column]
    for title in (*BOOK_PX, *(t for pair in SETUP_PX.values() for t in pair)):
        out[title] = port[title[3:]]
    out = out.drop(columns=[c for c in out.columns if c in DAY_COLUMNS])
    if shift is not None:
        title, n = shift
        values = out[title].to_numpy(dtype=float)
        moved = np.zeros_like(values)
        for i in np.flatnonzero(values != 0):
            moved[i + n] = values[i]
        out[title] = moved
    if change is not None:
        ts, title, value = change
        out.loc[out["time"] == ts, title] = value
    out = out.drop(columns=list(drop))
    path = tmp_path / "export.csv"
    out.to_csv(path, index=False)
    return path


def check(path, tf_s=60, skip=0):
    tv = read_setup_export(path)
    return compare_setups(tv, port_setups(tv, tf_s), 0.01, skip), tv


def purge_row(bars):
    rows = find_matrix_setups(build_matrix_inputs(bars))
    return rows[rows["setup"] == "purge"].iloc[0]


def test_an_export_that_matches_the_port_has_no_mismatch(tmp_path):
    report, tv = check(export(tmp_path, purge_day(), 60))

    assert (tv["setup_pr"] != 0).any()
    assert all(n == 0 for n in report["mismatches"].values())
    assert report["late"] == 0


def test_a_changed_setup_is_one_mismatch(tmp_path):
    bars = purge_day()
    decision_bar = int(purge_row(bars).decision_ts) - 60

    report, _ = check(export(tmp_path, bars, 60, change=(decision_bar, "PX setup_pr", 0)))

    assert report["mismatches"]["setup_pr"] == 1
    assert report["first"][0][:2] == (decision_bar, "setup_pr")


def test_a_sweep_reversal_one_bar_late_is_counted_as_late(tmp_path):
    report, tv = check(export(tmp_path, reversal_day(), 60, shift=("PX setup_sr", 1)))

    assert (tv["setup_sr"] != 0).sum() == 1
    assert (report["late"], report["mismatches"]["setup_sr"]) == (1, 0)


def test_a_sweep_reversal_three_bars_late_is_a_mismatch(tmp_path):
    report, _ = check(export(tmp_path, reversal_day(), 60, shift=("PX setup_sr", 3)))

    assert (report["late"], report["mismatches"]["setup_sr"]) == (0, 2)


def test_the_first_trading_day_is_not_compared(tmp_path):
    path = export(tmp_path, purge_day(), 60,
                  change=(ny("2026-12-02", "09:00"), "PX book_hi", 1.0))  # fmt: skip

    report, _ = check(path)

    assert report["first_ts"] == ny("2026-12-02", "18:00")
    assert report["mismatches"]["book_hi"] == 0


def test_a_change_after_the_first_day_is_a_book_mismatch(tmp_path):
    path = export(tmp_path, purge_day(), 60,
                  change=(ny("2026-12-03", "09:00"), "PX book_lo", 1.0))  # fmt: skip

    report, _ = check(path)

    assert report["mismatches"]["book_lo"] == 1


def test_entries_sit_on_the_settling_bar(tmp_path):
    tv = read_setup_export(export(tmp_path, purge_day(), 60))

    port = port_setups(tv, 60)

    k = int(port.index[port["setup_pr"] != 0][0])
    assert math.isnan(port.loc[k, "entry_pr"])
    assert port.loc[k + 2, "entry_pr"] == purge_row(purge_day()).limit_edge


def test_a_day_level_off_the_trackers_is_reported(tmp_path):
    path = export(tmp_path, purge_day(), 60,
                  change=(ny("2026-12-03", "09:00"), "PX pd_h", 1.0))  # fmt: skip
    tv = read_setup_export(path)

    report = compare_day_levels(tv, tracker_day_levels(tv, 60), 0.5)

    assert report["mismatches"] == 1
    assert report["first"][0][1] == "pd_h"


def test_monday_takes_fridays_range_as_pd(tmp_path):
    bars = trading_days("2026-12-04", "2026-12-07")  # Fri Dec. 4, then Mon Dec. 7 from Sunday 18:00
    put(bars, "2026-12-04", "10:00", high=103.0)

    days = export_day_levels(read_setup_export(export(tmp_path, bars, 60)))

    assert days[date.fromisoformat("2026-12-07").toordinal()]["PD H"] == 103.0


def test_an_export_without_the_day_columns_is_refused(tmp_path):
    path = export(tmp_path, purge_day(), 60, drop=("PX pd_h",))

    with pytest.raises(ExportError, match="ICT PO3 v28.5"):
        read_setup_export(path)


def test_a_setup_type_that_was_off_is_not_compared(tmp_path):
    path = export(tmp_path, purge_day(), 60)
    tv = read_setup_export(path)
    tv["setup_pr"] = math.nan  # the export was made with Purge & Revert off
    tv["entry_pr"] = math.nan

    report = compare_setups(tv, port_setups(tv, 60), 0.01, 0)

    assert "setup_pr" not in report["mismatches"] and "entry_pr" not in report["mismatches"]


def test_an_export_with_only_the_day_levels_still_checks_them(tmp_path, capsys):
    columns = (*BOOK_PX, *(t for pair in SETUP_PX.values() for t in pair))
    good = export(tmp_path, purge_day(), 60, drop=columns)
    tv = read_setup_export(good)

    report = compare_setups(tv, port_setups(tv, 60), 0.01, 0)

    assert report["mismatches"] == {} and report["bars"] > 0
    assert main([str(good), "--tf", "1m"]) == 0
    sub = tmp_path / "bad"
    sub.mkdir()
    bad = export(sub, purge_day(), 60, drop=columns,
                 change=(ny("2026-12-03", "09:00"), "PX pd_h", 1.0))  # fmt: skip
    assert main([str(bad), "--tf", "1m"]) == 1
    assert "pd_h" in capsys.readouterr().out


@pytest.mark.parametrize(("dirs", "code"), [([], 0), ([1], 1), ([-1], -1), ([1, 1], 2),
                                            ([-1, -1], -2), ([1, -1], 9)])  # fmt: skip
def test_setup_codes(dirs, code):
    assert setup_code(dirs) == code


@pytest.mark.parametrize(("text", "secs"), [("30s", 30), ("1m", 60), ("2m", 120), ("30m", 1800)])
def test_parse_tf(text, secs):
    assert parse_tf(text) == secs


@pytest.mark.parametrize("text", ["45m", "1h", "m", "0s"])
def test_parse_tf_refuses_other_lengths(text):
    with pytest.raises(ValueError):
        parse_tf(text)


def test_the_cli_exits_2_on_a_bad_export(tmp_path):
    bad = tmp_path / "x.csv"
    bad.write_text("time,open\n1,2\n")

    assert main([str(bad), "--tf", "1m"]) == 2


def test_the_cli_exits_0_on_a_matching_export_and_1_on_a_mismatch(tmp_path, capsys):
    good = export(tmp_path, purge_day(), 60)
    assert main([str(good), "--tf", "1m"]) == 0

    bars = purge_day()
    decision_bar = int(purge_row(bars).decision_ts) - 60
    sub = tmp_path / "bad"
    sub.mkdir()
    bad = export(sub, bars, 60, change=(decision_bar, "PX setup_pr", 0))

    assert main([str(bad), "--tf", "1m"]) == 1
    assert "setup_pr" in capsys.readouterr().out
