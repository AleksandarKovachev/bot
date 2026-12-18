import math
from datetime import date

import pandas as pd
import pytest

from fixtures.ny_bars import ny, put, to_bars, trading_days
from po3bt.indicator.sweeper import (
    Level,
    SweeperCfg,
    correlate_sweeps,
    cycle_frame,
    level_state,
    liquidity_table,
    nearest_only,
    smt_mark,
    sweeper_levels,
    untaken,
)


def one(levels, name, day: str):
    ordinal = date.fromisoformat(day).toordinal()
    found = [lv for lv in levels if lv.name == name and lv.day == ordinal]
    assert len(found) == 1, f"{len(found)} levels named {name} on {day}"
    return found[0]


def test_asia_runs_from_18_00_to_02_30_and_is_ready_at_its_end():
    bars = trading_days("2026-12-02", "2026-12-03")
    put(bars, "2026-12-02", "18:05", low=98.0)
    put(bars, "2026-12-02", "19:00", low=99.0)

    asia = one(sweeper_levels(bars), "Asia L", "2026-12-03")

    assert (asia.kind, asia.side, asia.price) == ("session", -1, 98.0)
    assert asia.price_ts == ny("2026-12-02", "18:05")
    assert asia.ready_ts == ny("2026-12-03", "02:30")
    assert asia.expires_ts == ny("2026-12-03", "17:00")


def test_a_level_is_swept_by_the_first_bar_beyond_after_its_window():
    bars = trading_days("2026-12-02", "2026-12-03")
    put(bars, "2026-12-02", "18:05", low=98.0)
    put(bars, "2026-12-03", "03:10", low=97.9)

    levels = sweeper_levels(bars)

    assert one(levels, "Asia L", "2026-12-03").swept_ts == ny("2026-12-03", "03:10")
    lo_a = one(levels, "LO A L", "2026-12-03")
    assert (lo_a.price, lo_a.swept_ts) == (97.9, -1)  # the low itself, nothing beyond after 04:00


def test_a_15m_close_beyond_purges_and_a_wick_only_sweeps():
    bars = trading_days("2026-12-02", "2026-12-03")
    put(bars, "2026-12-02", "18:05", low=98.0)
    put(bars, "2026-12-03", "03:10", low=97.9)  # a wick: the 03:00 candle closes at 100
    put(bars, "2026-12-03", "03:29", low=97.0, close=97.5)  # the 03:15 candle closes at 97.5

    asia = one(sweeper_levels(bars), "Asia L", "2026-12-03")

    assert asia.purged_ts == ny("2026-12-03", "03:30")
    assert level_state(asia, ny("2026-12-03", "02:00")) == ""  # not ready yet
    assert level_state(asia, ny("2026-12-03", "03:00")) == "untapped"
    assert level_state(asia, ny("2026-12-03", "03:28")) == "just swept"
    assert level_state(asia, ny("2026-12-03", "03:29")) == "purged"


def test_the_previous_day_and_week_are_issued_fresh_each_day():
    week = ["2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]
    bars = trading_days(*week, "2026-12-07", "2026-12-08")
    put(bars, "2026-12-03", "10:00", high=105.0)
    put(bars, "2026-12-04", "10:00", low=95.0)
    put(bars, "2026-12-06", "18:00", low=94.5)  # Sunday's open is already below Friday's low

    levels = sweeper_levels(bars)

    monday = {n: one(levels, n, "2026-12-07") for n in ("PD L", "PPD H", "PW H", "PW L")}
    assert (monday["PD L"].price, monday["PPD H"].price) == (95.0, 105.0)
    assert (monday["PW H"].price, monday["PW L"].price) == (105.0, 95.0)
    assert monday["PD L"].ready_ts == ny("2026-12-06", "18:00")
    assert monday["PD L"].swept_ts == ny("2026-12-06", "18:00")  # taken at the day's open
    tuesday = one(levels, "PPD L", "2026-12-08")
    assert (tuesday.price, tuesday.swept_ts) == (95.0, -1)  # Friday's: the weekend is skipped


def test_30m_candles_expire_after_three_newer_candles():
    bars = trading_days("2026-12-02", "2026-12-03")
    put(bars, "2026-12-03", "03:10", high=101.0)
    put(bars, "2026-12-03", "04:10", high=100.9)
    put(bars, "2026-12-03", "05:10", high=101.5)

    levels = sweeper_levels(bars)

    old = one(levels, "30m 03:00 H", "2026-12-03")
    assert (old.ready_ts, old.expires_ts) == (ny("2026-12-03", "03:30"), ny("2026-12-03", "05:00"))
    assert old.swept_ts == -1  # 05:10 is after it expired
    assert one(levels, "30m 04:00 H", "2026-12-03").swept_ts == ny("2026-12-03", "05:10")


def test_15m_swings_need_one_candle_each_side():
    bars = trading_days("2026-12-02", "2026-12-03")
    put(bars, "2026-12-03", "09:05", high=102.0)
    put(bars, "2026-12-03", "09:20", high=102.0)  # an equal high does not make a second swing

    swings = [lv for lv in sweeper_levels(bars) if lv.kind == "swing" and lv.side > 0]

    assert [lv.name for lv in swings] == ["Swing 15 09:00 H"]
    assert (swings[0].price, swings[0].ready_ts) == (102.0, ny("2026-12-03", "09:30"))


def test_cycles_follow_new_york_time_across_the_dst_switch():
    bars = trading_days("2026-10-30", "2026-11-02")

    frame = cycle_frame(bars)
    levels = sweeper_levels(bars)

    lo_a = bars["ts"][frame["label"] == "LO A"]
    edt, est = lo_a[lo_a < ny("2026-11-01", "00:00")], lo_a[lo_a > ny("2026-11-01", "00:00")]
    assert edt.iloc[0] - int(pd.Timestamp("2026-10-30 06:30Z").timestamp()) == 0
    assert est.iloc[0] - int(pd.Timestamp("2026-11-02 07:30Z").timestamp()) == 0
    assert one(levels, "LO A H", "2026-11-02").ready_ts == int(pd.Timestamp("2026-11-02 09:00Z")
                                                               .timestamp())  # fmt: skip


def test_a_window_without_bars_or_started_before_the_data_has_no_level():
    bars = trading_days("2026-12-03")
    bars = bars[bars["ts"] >= ny("2026-12-02", "20:00")]  # the data starts inside Asia
    gap = (bars["ts"] >= ny("2026-12-03", "11:30")) & (bars["ts"] < ny("2026-12-03", "13:00"))
    bars = bars[~gap]

    names = {lv.name for lv in sweeper_levels(bars.reset_index(drop=True))}

    assert "LO A H" in names and "AM D L" in names
    assert not {"Asia H", "Asia L", "PM A H", "PM A L", "PD H"} & names


def test_the_liquidity_table_shows_the_taken_times_before_as_of():
    bars = trading_days("2026-12-02", "2026-12-03")
    put(bars, "2026-12-02", "18:05", low=98.0)
    put(bars, "2026-12-03", "03:10", low=97.9)
    levels = sweeper_levels(bars)

    before = liquidity_table(levels, ny("2026-12-03", "03:05"))
    after = liquidity_table(levels, ny("2026-12-03", "03:11")).set_index("row")

    assert list(before["row"]) == ["PD", "Asia"]  # PPD needs Dec. 1; LO A ends at 04:00
    assert before.set_index("row").loc["Asia", "low_taken_ts"] == -1
    assert after.loc["Asia", "low_taken_ts"] == ny("2026-12-03", "03:10")
    assert (after.loc["Asia", "low"], after.loc["Asia", "high_taken_ts"]) == (98.0, -1)


def test_untaken_lists_the_ready_unswept_levels_of_a_side_nearest_first():
    bars = trading_days("2026-12-02", "2026-12-03")
    put(bars, "2026-12-02", "18:05", low=98.0)
    put(bars, "2026-12-03", "03:00", low=97.0)  # LO A L
    put(bars, "2026-12-03", "04:30", low=97.5)  # LO M L
    levels = sweeper_levels(bars)

    lows = untaken(levels, ny("2026-12-03", "06:00"), -1)

    # Asia L (98) and PD L were swept at 03:00; London L is ready at 07:00; the 30m and swing
    # lows are not target kinds.
    assert [(lv.name, lv.price) for lv in lows] == [("LO M L", 97.5), ("LO A L", 97.0)]
    assert all(lv.kind in ("session", "cycle", "day") for lv in lows)


def test_cycle_frame_gives_the_previous_cycles_high_and_low():
    bars = trading_days("2026-12-02", "2026-12-03")
    put(bars, "2026-12-03", "03:00", high=101.0, low=99.0)

    frame = cycle_frame(bars)

    at = dict(zip(bars["ts"], range(len(bars))))
    lo_a, lo_m = at[ny("2026-12-03", "03:00")], at[ny("2026-12-03", "04:10")]
    evening = at[ny("2026-12-02", "20:00")]
    assert frame.loc[lo_a, "label"] == "LO A" and math.isnan(frame.loc[lo_a, "pch"])
    assert frame.loc[lo_m, ["label", "pch", "pcl"]].tolist() == ["LO M", 101.0, 99.0]
    assert frame.loc[lo_m, "cycle_ts"] == ny("2026-12-03", "04:00")
    assert frame.loc[evening, "cycle_ts"] == -1


def chart_and_correlate():
    chart = trading_days("2026-12-02", "2026-12-03")
    corr = trading_days("2026-12-02", "2026-12-03", price=50.0)
    put(chart, "2026-12-02", "18:05", high=101.0)  # Asia H 101 / 50.75
    put(corr, "2026-12-02", "18:05", high=50.75)
    return chart, corr


def test_only_the_chart_sweeping_marks_a_possible_smt():
    chart, corr = chart_and_correlate()
    put(chart, "2026-12-03", "08:00", high=101.5)  # the chart takes its Asia H, the correlate not
    levels = sweeper_levels(chart)

    marks = correlate_sweeps(levels, [sweeper_levels(corr)])

    asia = one(levels, "Asia H", "2026-12-03")
    corr_ts = marks[levels.index(asia)]
    assert corr_ts == (-1,)
    assert smt_mark(asia, corr_ts, ny("2026-12-03", "07:59")) == ""
    assert smt_mark(asia, corr_ts, ny("2026-12-03", "08:00")) == "chart"


def test_only_the_correlate_sweeping_marks_the_reverse_case():
    chart, corr = chart_and_correlate()
    put(corr, "2026-12-03", "08:00", high=51.0)
    levels = sweeper_levels(chart)

    marks = correlate_sweeps(levels, [sweeper_levels(corr)])

    asia = one(levels, "Asia H", "2026-12-03")
    assert marks[levels.index(asia)] == (ny("2026-12-03", "08:00"),)
    assert smt_mark(asia, marks[levels.index(asia)], ny("2026-12-03", "08:00")) == "correlate"


def test_both_sweeping_is_no_mark():
    chart, corr = chart_and_correlate()
    put(chart, "2026-12-03", "08:00", high=101.5)
    put(corr, "2026-12-03", "08:01", high=51.0)
    levels = sweeper_levels(chart)

    marks = correlate_sweeps(levels, [sweeper_levels(corr)])

    asia = one(levels, "Asia H", "2026-12-03")
    assert smt_mark(asia, marks[levels.index(asia)], ny("2026-12-03", "08:00")) == "chart"
    assert smt_mark(asia, marks[levels.index(asia)], ny("2026-12-03", "08:01")) == ""


def test_an_inverted_correlate_answers_with_the_opposite_side():
    chart, corr = chart_and_correlate()
    put(corr, "2026-12-02", "18:05", low=49.0)  # the inverted correlate's Asia L
    put(corr, "2026-12-03", "08:00", low=48.5)
    levels = sweeper_levels(chart)

    marks = correlate_sweeps(levels, [sweeper_levels(corr)], inverted=[True])

    asia = one(levels, "Asia H", "2026-12-03")
    assert marks[levels.index(asia)] == (ny("2026-12-03", "08:00"),)


def test_swings_have_no_counterpart():
    chart, corr = chart_and_correlate()
    put(chart, "2026-12-03", "09:05", high=102.0)
    put(corr, "2026-12-03", "09:05", high=52.0)
    put(corr, "2026-12-03", "10:00", high=52.5)  # the correlate's own swing is swept
    levels = sweeper_levels(chart)

    marks = correlate_sweeps(levels, [sweeper_levels(corr)])

    swing = one(levels, "Swing 15 09:00 H", "2026-12-03")
    assert marks[levels.index(swing)] == (-1,)


def test_30m_candles_expire_at_their_sessions_end():
    bars = trading_days("2026-12-02", "2026-12-03")
    put(bars, "2026-12-03", "06:10", high=101.0)  # London's 06:00 candle
    put(bars, "2026-12-03", "07:05", high=101.5)  # NY AM

    level = one(sweeper_levels(bars), "30m 06:00 H", "2026-12-03")

    assert level.expires_ts == ny("2026-12-03", "07:00")
    assert level.swept_ts == -1


def test_only_the_nearest_day_level_of_a_side_stays_a_target():
    def low(name, kind, price):
        return Level(name, kind, -1, price, 0, 0, 10, -1, -1, 1)

    book = [low("PD L", "day", 99.5), low("PPD L", "day", 99.2), low("LO A L", "cycle", 99.0),
            low("PW L", "day", 98.0)]  # fmt: skip

    assert [lv.name for lv in nearest_only(book)] == ["PD L", "LO A L"]


def test_swings_off_leaves_no_swing_levels():
    bars = trading_days("2026-12-02", "2026-12-03")
    put(bars, "2026-12-03", "09:20", high=101.0)  # a 15m swing high between flat candles

    on, off = sweeper_levels(bars), sweeper_levels(bars, SweeperCfg(swings=False))

    assert any(lv.kind == "swing" for lv in on)
    assert [lv for lv in on if lv.kind != "swing"] == off


def test_given_day_levels_replace_the_trackers():
    bars = trading_days("2026-12-01", "2026-12-02", "2026-12-03")
    day = date.fromisoformat("2026-12-03").toordinal()

    levels = sweeper_levels(bars, day_levels={day: {"PD H": 105.0, "PD L": 95.0, "PW H": math.nan}})

    pd_h = one(levels, "PD H", "2026-12-03")
    assert (pd_h.price, pd_h.price_ts) == (105.0, -1)
    assert (pd_h.ready_ts, pd_h.expires_ts) == (ny("2026-12-02", "18:00"), ny("2026-12-03", "17:00"))
    assert {lv.name for lv in levels if lv.kind == "day"} == {"PD H", "PD L"}


def test_a_given_day_level_is_swept_and_purged_by_the_bars():
    bars = trading_days("2026-12-02", "2026-12-03")
    put(bars, "2026-12-03", "09:14", high=105.5, close=105.2)
    day = date.fromisoformat("2026-12-03").toordinal()

    pd_h = one(sweeper_levels(bars, day_levels={day: {"PD H": 105.0}}), "PD H", "2026-12-03")

    assert (pd_h.swept_ts, pd_h.purged_ts) == (ny("2026-12-03", "09:14"), ny("2026-12-03", "09:15"))


def test_on_2m_bars_a_15m_candle_closes_on_the_bar_that_reaches_its_end():
    bars = trading_days("2026-12-02", "2026-12-03")
    put(bars, "2026-12-03", "09:15", high=105.5, close=105.2)  # inside the 2m bar 09:14-09:16
    day = date.fromisoformat("2026-12-03").toordinal()

    levels = sweeper_levels(to_bars(bars, 120), tf_s=120, day_levels={day: {"PD H": 105.0}})

    pd_h = one(levels, "PD H", "2026-12-03")
    assert (pd_h.swept_ts, pd_h.purged_ts) == (ny("2026-12-03", "09:14"), ny("2026-12-03", "09:16"))


def test_on_5m_bars_the_purge_is_the_15m_close():
    bars = trading_days("2026-12-02", "2026-12-03")
    put(bars, "2026-12-03", "09:14", high=105.5, close=105.2)
    day = date.fromisoformat("2026-12-03").toordinal()

    levels = sweeper_levels(to_bars(bars, 300), tf_s=300, day_levels={day: {"PD H": 105.0}})

    pd_h = one(levels, "PD H", "2026-12-03")
    assert (pd_h.swept_ts, pd_h.purged_ts) == (ny("2026-12-03", "09:10"), ny("2026-12-03", "09:15"))


def test_a_15m_candle_without_its_last_minute_has_no_close():
    bars = trading_days("2026-12-02", "2026-12-03")
    put(bars, "2026-12-03", "09:13", high=105.5, close=105.2)
    put(bars, "2026-12-03", "09:29", high=105.5, close=105.3)
    bars = bars[bars["ts"] != ny("2026-12-03", "09:14")].reset_index(drop=True)
    day = date.fromisoformat("2026-12-03").toordinal()

    pd_h = one(sweeper_levels(bars, day_levels={day: {"PD H": 105.0}}), "PD H", "2026-12-03")

    assert pd_h.purged_ts == ny("2026-12-03", "09:30")


def test_on_30s_bars_the_second_half_minute_closes_the_15m_candle():
    bars = trading_days("2026-12-02", "2026-12-03")
    put(bars, "2026-12-03", "09:14", high=105.5, close=105.2)  # both 30s bars of 09:14
    day = date.fromisoformat("2026-12-03").toordinal()

    levels = sweeper_levels(to_bars(bars, 30), tf_s=30, day_levels={day: {"PD H": 105.0}})

    pd_h = one(levels, "PD H", "2026-12-03")
    assert (pd_h.swept_ts, pd_h.purged_ts) == (ny("2026-12-03", "09:14"), ny("2026-12-03", "09:15"))


def test_level_state_reads_the_purge_at_the_bars_close_time():
    bars = trading_days("2026-12-02", "2026-12-03")
    put(bars, "2026-12-03", "09:15", high=105.5, close=105.2)
    day = date.fromisoformat("2026-12-03").toordinal()
    levels = sweeper_levels(to_bars(bars, 120), tf_s=120, day_levels={day: {"PD H": 105.0}})
    pd_h = one(levels, "PD H", "2026-12-03")

    assert level_state(pd_h, ny("2026-12-03", "09:12"), 120) == "untapped"
    assert level_state(pd_h, ny("2026-12-03", "09:14"), 120) == "purged"


@pytest.mark.parametrize("tf_s", [0, 2700, 3600])
def test_bar_lengths_that_do_not_divide_30_minutes_are_refused(tf_s):
    with pytest.raises(ValueError, match="divides 30 minutes"):
        sweeper_levels(trading_days("2026-12-03"), tf_s=tf_s)
