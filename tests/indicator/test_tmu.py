from dataclasses import astuple
from datetime import UTC, datetime

import numpy as np
import pandas as pd
import pytest

from po3bt.indicator.cycles import CYCLES, cycle_id_matrix
from po3bt.indicator.tmu import (
    CYCLE_SIZES,
    TmuConfig,
    TmuEngine,
    tmu_frames,
)
from po3bt.timeutil import NY

# 2026-01-05 is a Monday; Jan 6 and Jan 7 are the usual Tuesday and Wednesday below.
TUE, WED = 6, 7


def ny(month, day, hour=0, minute=0, second=0, year=2026):
    return int(datetime(year, month, day, hour, minute, second, tzinfo=NY).timestamp())


def utc(month, day, hour=0, minute=0, year=2026):
    return int(datetime(year, month, day, hour, minute, tzinfo=UTC).timestamp())


def bars(rows):
    frame = pd.DataFrame(rows, columns=["ts", "high", "low"])
    frame = frame.assign(open=frame["low"], close=frame["high"])
    return frame[["ts", "open", "high", "low", "close"]]


def run(rows, tf_secs=900, **config):
    return tmu_frames(bars(rows), tf_secs, TmuConfig(**config))


def one_bar(ts, tf_secs=60, **config):
    return run([(ts, 10.0, 9.0)], tf_secs, **config)


def col(frame, name):
    return frame[name].tolist()


# --- cycles -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "hour, minute, slot, phase, label",
    [
        (2, 30, 0, "A", "LO A"),
        (3, 59, 0, "A", "LO A"),
        (4, 0, 1, "M", "LO M"),
        (8, 30, 4, "M", "AM M"),
        (14, 30, 8, "D", "PM D"),
        (15, 59, 8, "D", "PM D"),
        (16, 0, -1, "", ""),
        (2, 29, -1, "", ""),
    ],
)
def test_a_bar_is_in_the_90m_cycle_of_its_ny_open_time(hour, minute, slot, phase, label):
    ts = ny(1, TUE, hour, minute)

    cycle = one_bar(ts).cycles["90m"].iloc[0]

    assert (cycle["slot"], cycle["phase"], cycle["label"]) == (slot, phase, label)


@pytest.mark.parametrize(
    "hour, minute, slot, phase, label",
    [(2, 30, 0, "A", "London"), (6, 59, 0, "A", "London"), (7, 0, 1, "M", "NY AM"),
     (11, 30, 2, "D", "NY PM"), (15, 59, 2, "D", "NY PM")],
)  # fmt: skip
def test_the_270m_macro_cycles_are_london_ny_am_and_ny_pm(hour, minute, slot, phase, label):
    ts = ny(1, TUE, hour, minute)

    cycle = one_bar(ts).cycles["270m"].iloc[0]

    assert (cycle["slot"], cycle["phase"], cycle["label"]) == (slot, phase, label)


def test_three_3_20_cycles_make_a_10m_cycle_and_three_10m_cycles_a_30m_cycle():
    seconds = [0, 200, 400, 600, 1200, 1800]  # after 02:30:00
    rows = [(ny(1, TUE, 2, 30) + s, 10.0, 9.0) for s in seconds]

    found = run(rows, 20, sizes=CYCLE_SIZES).cycles

    assert col(found["3:20"], "slot") == [0, 1, 2, 3, 6, 9]
    assert col(found["3:20"], "phase") == ["A", "M", "D", "A", "A", "A"]
    assert col(found["10m"], "slot") == [0, 0, 0, 1, 2, 3]
    assert col(found["10m"], "phase") == ["A", "A", "A", "M", "D", "A"]
    assert col(found["30m"], "phase") == ["A", "A", "A", "A", "A", "M"]


def test_a_1m_bar_is_in_the_3_20_cycle_its_open_is_in():
    rows = [(ny(1, TUE, 2, 33), 10.0, 9.0), (ny(1, TUE, 2, 34), 10.0, 9.0)]

    found = run(rows, 60, sizes=("3:20",)).cycles["3:20"]

    # 02:33 opens in 02:30:00-02:33:20; 02:34 opens 40 s into 02:33:20-02:36:40.
    assert col(found, "slot") == [0, 1]
    assert col(found, "start_ts") == [ny(1, TUE, 2, 30), ny(1, TUE, 2, 33, 20)]


def test_a_cycle_widens_its_running_high_and_low_from_its_start():
    rows = [
        (ny(1, TUE, 4, 30), 10.0, 8.0),
        (ny(1, TUE, 4, 45), 12.0, 9.0),
        (ny(1, TUE, 5, 15), 11.0, 7.0),
    ]

    found = run(rows).cycles["90m"]

    assert col(found, "high") == [10.0, 12.0, 12.0]
    assert col(found, "low") == [8.0, 8.0, 7.0]
    assert col(found, "eq") == [9.0, 10.0, 9.5]
    assert col(found, "start_ts") == [ny(1, TUE, 4, 0)] * 3  # LO M began before its first bar


def test_a_new_cycle_projects_the_previous_cycles_high_low_and_their_midpoint():
    rows = [
        (ny(1, TUE, 4, 0), 10.0, 8.0),  # LO M, the first cycle: no previous one
        (ny(1, TUE, 5, 0), 12.0, 9.0),
        (ny(1, TUE, 5, 30), 11.0, 10.0),  # LO D
        (ny(1, TUE, 6, 0), 10.5, 9.5),
    ]

    found = run(rows).cycles["90m"]

    assert found["pch"].iloc[:2].isna().all()
    assert col(found, "pch")[2:] == [12.0, 12.0]
    assert col(found, "pcl")[2:] == [8.0, 8.0]
    assert col(found, "peq")[2:] == [10.0, 10.0]


def test_the_cycle_purges_its_pch_on_its_first_bar_above_it():
    rows = [
        (ny(1, TUE, 4, 0), 12.0, 8.0),  # LO M: high 12, low 8
        (ny(1, TUE, 5, 30), 12.0, 10.0),  # LO D: equal to the PCH is not above it
        (ny(1, TUE, 5, 45), 12.5, 10.0),
        (ny(1, TUE, 6, 0), 11.0, 9.0),
        (ny(1, TUE, 7, 0), 12.0, 10.0),  # AM A: its PCH is LO D's high, 12.5
    ]

    found = run(rows).cycles["90m"]

    assert col(found, "pch_taken_ts") == [-1, -1, ny(1, TUE, 5, 45), ny(1, TUE, 5, 45), -1]
    assert col(found, "pcl_taken_ts") == [-1] * 5
    assert found["pch"].iloc[4] == 12.5


def test_a_days_first_cycle_reads_the_last_cycle_of_the_previous_day():
    rows = [
        (ny(1, TUE, 14, 30), 20.0, 18.0),  # PM D
        (ny(1, TUE, 15, 45), 21.0, 17.0),
        (ny(1, TUE, 17, 0), 30.0, 10.0),  # outside 02:30-16:00: no cycle, nothing changes
        (ny(1, WED, 2, 30), 19.0, 18.5),  # LO A
    ]

    found = run(rows).cycles["90m"]

    outside = found.iloc[2]
    assert (outside["slot"], outside["start_ts"], outside["phase"]) == (-1, -1, "")
    assert outside[["high", "low", "pch", "pcl"]].isna().all()
    assert (found["pch"].iloc[3], found["pcl"].iloc[3]) == (21.0, 17.0)


def test_mondays_first_cycle_reads_fridays_last_across_the_cfd_weekend_gap():
    rows = [
        (ny(1, 9, 14, 30), 20.0, 18.0),  # Friday PM D
        (ny(1, 9, 16, 30), 25.0, 15.0),
        (ny(1, 11, 18, 0), 26.0, 14.0),  # Sunday's reopen
        (ny(1, 12, 2, 30), 19.0, 18.5),  # Monday LO A
    ]

    found = run(rows).cycles["90m"]

    assert (found["pch"].iloc[3], found["pcl"].iloc[3]) == (20.0, 18.0)


def test_the_cycle_the_data_began_inside_is_partial_and_never_a_pch():
    late = [(ny(1, TUE, 4, 30), 10.0, 8.0), (ny(1, TUE, 5, 30), 11.0, 9.0),
            (ny(1, TUE, 7, 0), 12.0, 10.0)]  # fmt: skip
    on_time = [(ny(1, TUE, 4, 0), 10.0, 8.0), *late[1:]]

    partial = run(late).cycles["90m"]
    whole = run(on_time).cycles["90m"]

    assert partial["pch"].iloc[:2].isna().all()  # LO M began at 04:00, before the data
    assert partial["pch"].iloc[2] == 11.0
    assert whole["pch"].iloc[1] == 10.0


def test_cycles_follow_the_ny_clock_through_dst():
    summer = ny(7, 7, 2, 30)  # 06:30 UTC
    winter_same_utc = utc(1, TUE, 6, 30)  # 01:30 EST
    winter = utc(1, TUE, 7, 30)  # 02:30 EST

    slots = [one_bar(ts).cycles["90m"]["slot"].iloc[0] for ts in (summer, winter_same_utc, winter)]

    assert summer == utc(7, 7, 6, 30)
    assert slots == [0, -1, 0]


def test_the_90m_30m_and_10m_cycles_change_where_the_smt_cycle_ids_do():
    ts = [ny(1, TUE, 2, 30) + 60 * k for k in range(810)]  # 02:30 to 15:59, every minute
    rows = [(t, 10.0, 9.0) for t in ts]

    found = run(rows, 60, sizes=CYCLE_SIZES).cycles
    smt = cycle_id_matrix(np.array(ts))

    def changes(values):
        return np.flatnonzero(np.diff(values) != 0).tolist()

    for size, name, count in (("90m", "90M", 8), ("30m", "30M", 26), ("10m", "10M", 80)):
        tmu_changes = changes(found[size]["start_ts"].to_numpy())
        assert len(tmu_changes) == count
        assert tmu_changes == changes(smt[:, CYCLES.index(name)])
    # 270m: London is SMT's SESS window, NY AM / NY PM its AM/PM windows.
    sess_or_am_pm = changes(smt[:, CYCLES.index("SESS")]) + changes(smt[:, CYCLES.index("AM/PM")])
    assert changes(found["270m"]["start_ts"].to_numpy()) == sorted(set(sess_or_am_pm))


# --- sessions -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "hour, minute, session",
    [(19, 0, "Asia"), (2, 29, "Asia"), (2, 30, "London"), (6, 59, "London"), (7, 0, "NY AM"),
     (11, 29, "NY AM"), (11, 30, "NY PM"), (15, 59, "NY PM"), (16, 0, None), (18, 59, None)],
)  # fmt: skip
def test_a_bar_is_in_the_session_of_its_ny_open_time(hour, minute, session):
    ts = ny(1, TUE, hour, minute)

    found = one_bar(ts).sessions

    active = [name for name, frame in found.items() if frame["active"].iloc[0]]
    assert active == ([session] if session else [])


def test_a_session_keeps_the_first_bar_that_printed_its_high_and_its_low():
    rows = [
        (ny(1, TUE, 2, 30), 10.0, 8.0),
        (ny(1, TUE, 3, 0), 12.0, 9.0),
        (ny(1, TUE, 3, 30), 12.0, 7.0),  # ties the high
        (ny(1, TUE, 4, 0), 11.0, 7.0),  # ties the low
    ]

    london = run(rows).sessions["London"].iloc[3]

    assert (london["start_ts"], london["active"]) == (ny(1, TUE, 2, 30), True)
    assert (london["high"], london["high_ts"]) == (12.0, ny(1, TUE, 3, 0))
    assert (london["low"], london["low_ts"]) == (7.0, ny(1, TUE, 3, 30))
    assert not london["high_untaken"]  # still forming


def test_a_session_level_is_taken_by_the_first_bar_beyond_it_after_the_session():
    rows = [
        (ny(1, TUE, 2, 30), 10.0, 8.0),
        (ny(1, TUE, 6, 45), 11.0, 9.0),  # London: high 11, low 8
        (ny(1, TUE, 7, 0), 11.0, 8.5),  # equal is not beyond
        (ny(1, TUE, 7, 15), 11.5, 9.0),
        (ny(1, TUE, 7, 30), 10.0, 7.5),
    ]

    london = run(rows).sessions["London"]

    assert col(london, "high_taken_ts") == [-1, -1, -1, ny(1, TUE, 7, 15), ny(1, TUE, 7, 15)]
    assert col(london, "low_taken_ts") == [-1, -1, -1, -1, ny(1, TUE, 7, 30)]
    assert col(london, "high_untaken") == [False, False, True, False, False]
    assert col(london, "low_untaken") == [False, False, True, True, False]


def test_asia_crosses_midnight_as_one_session():
    rows = [
        (ny(1, TUE, 19, 0), 10.0, 9.0),
        (ny(1, TUE, 23, 0), 11.0, 9.5),
        (ny(1, WED, 1, 0), 12.0, 9.2),
        (ny(1, WED, 2, 15), 11.0, 8.5),
        (ny(1, WED, 2, 30), 13.0, 10.0),  # London
    ]

    found = run(rows).sessions
    asia = found["Asia"]

    assert col(asia, "active") == [True, True, True, True, False]
    assert col(asia, "start_ts") == [ny(1, TUE, 19, 0)] * 5
    assert (asia["high"].iloc[4], asia["high_ts"].iloc[4]) == (12.0, ny(1, WED, 1, 0))
    assert (asia["low"].iloc[4], asia["low_ts"].iloc[4]) == (8.5, ny(1, WED, 2, 15))
    assert asia["high_taken_ts"].iloc[4] == ny(1, WED, 2, 30)
    assert found["London"]["active"].iloc[4]


def test_asia_spans_the_fall_back_night_as_one_session():
    rows = [
        (utc(10, 31, 23, 0), 10.0, 9.0),  # Sat 19:00 EDT
        (utc(11, 1, 5, 30), 11.0, 9.0),  # Sun 01:30 EDT
        (utc(11, 1, 6, 30), 12.0, 9.0),  # Sun 01:30 EST, the clock's second 01:30
        (utc(11, 1, 7, 15), 11.0, 8.0),  # 02:15 EST
        (utc(11, 1, 7, 30), 9.5, 9.0),  # 02:30 EST: London
    ]

    found = run(rows, crypto=True)
    asia = found.sessions["Asia"]

    assert col(asia, "active") == [True, True, True, True, False]
    assert col(asia, "start_ts") == [utc(10, 31, 23, 0)] * 5
    assert (asia["high"].iloc[4], asia["high_ts"].iloc[4]) == (12.0, utc(11, 1, 6, 30))
    assert found.sessions["London"]["start_ts"].iloc[4] == utc(11, 1, 7, 30)
    assert found.cycles["90m"]["start_ts"].iloc[4] == utc(11, 1, 7, 30)


def test_a_new_session_replaces_the_previous_one_of_its_name():
    rows = [
        (ny(1, TUE, 2, 30), 10.0, 8.0),
        (ny(1, TUE, 7, 0), 11.0, 9.0),  # takes Tuesday's London high
        (ny(1, WED, 2, 30), 9.0, 8.5),
        (ny(1, WED, 7, 0), 8.8, 8.6),
    ]

    london = run(rows).sessions["London"]

    assert col(london, "start_ts") == [ny(1, TUE, 2, 30)] * 2 + [ny(1, WED, 2, 30)] * 2
    assert col(london, "high_taken_ts") == [-1, ny(1, TUE, 7, 0), -1, -1]
    assert (london["high"].iloc[3], london["high_untaken"].iloc[3]) == (9.0, True)
    assert london["low_untaken"].iloc[3]


def test_the_session_the_data_began_inside_is_partial_and_never_a_level():
    rows = [
        (ny(1, TUE, 20, 0), 10.0, 9.0),  # Asia began at 19:00
        (ny(1, WED, 1, 0), 11.0, 8.0),
        (ny(1, WED, 2, 30), 12.0, 7.0),
        (ny(1, WED, 19, 0), 10.0, 9.0),  # the next Asia is whole
    ]

    asia = run(rows).sessions["Asia"]

    assert col(asia, "active") == [True, True, False, True]
    assert col(asia, "start_ts") == [-1, -1, -1, ny(1, WED, 19, 0)]
    assert asia["high"].iloc[:3].isna().all()
    assert col(asia, "high_untaken") == [False] * 4
    assert col(asia, "high_taken_ts") == [-1] * 4


def test_fridays_sessions_stand_over_the_cfd_weekend_until_taken():
    rows = [
        (ny(1, 9, 11, 30), 20.0, 18.0),  # Friday NY PM
        (ny(1, 9, 15, 45), 21.0, 17.5),
        (ny(1, 11, 18, 0), 21.5, 19.0),  # Sunday's reopen takes the NY PM high
        (ny(1, 11, 19, 0), 20.0, 19.5),  # Sunday's Asia
    ]

    found = run(rows).sessions

    ny_pm = found["NY PM"]
    assert col(ny_pm, "high_taken_ts")[2:] == [ny(1, 11, 18, 0)] * 2
    assert col(ny_pm, "low_untaken")[2:] == [True, True]
    assert found["Asia"]["start_ts"].iloc[3] == ny(1, 11, 19, 0)


# --- previous day / week / month ----------------------------------------------------------------


def test_pdh_and_pdl_are_the_previous_completed_days_and_the_oldest_day_is_partial():
    rows = [
        (utc(1, TUE, 0), 10.0, 9.0),  # the oldest day
        (utc(1, TUE, 12), 11.0, 8.0),
        (utc(1, WED, 0), 12.0, 9.5),
        (utc(1, WED, 6), 13.0, 9.8),
        (utc(1, WED, 18), 12.5, 9.0),
        (utc(1, 8, 0), 12.0, 10.0),
    ]

    day = run(rows, 3600, crypto=True).levels["D"]

    assert day["high"].iloc[:5].isna().all()
    assert col(day, "high_untaken")[:5] == [False] * 5
    last = day.iloc[5]
    assert (last["high"], last["high_ts"]) == (13.0, utc(1, WED, 6))
    assert (last["low"], last["low_ts"]) == (9.0, utc(1, WED, 18))
    assert (last["high_untaken"], last["low_untaken"]) == (True, True)


def test_the_first_bar_of_the_day_beyond_pdh_or_pdl_takes_it():
    rows = [
        (utc(1, TUE, 0), 10.0, 9.0),
        (utc(1, WED, 0), 13.0, 9.0),  # Wednesday: high 13, low 9
        (utc(1, 8, 0), 13.0, 10.0),  # equal is not beyond
        (utc(1, 8, 1), 13.5, 10.0),
        (utc(1, 8, 2), 12.0, 8.5),
        (utc(1, 9, 0), 12.0, 11.0),  # Friday: PDH is Thursday's 13.5, not taken yet
    ]

    day = run(rows, 3600, crypto=True).levels["D"]

    assert col(day, "high_taken_ts")[2:] == [-1, utc(1, 8, 1), utc(1, 8, 1), -1]
    assert col(day, "low_taken_ts")[2:] == [-1, -1, utc(1, 8, 2), -1]
    assert col(day, "high")[5] == 13.5


def test_a_cfd_trading_day_opens_at_17_ny():
    rows = [
        (ny(1, 5, 10), 5.0, 4.0),  # Monday's trading day, the oldest
        (ny(1, 5, 17), 10.0, 9.0),  # Tuesday's trading day
        (ny(1, TUE, 16), 11.0, 8.0),
        (ny(1, TUE, 17), 10.5, 9.5),  # Wednesday's trading day
    ]

    day = run(rows, 3600).levels["D"]

    assert day["high"].iloc[:3].isna().all()
    assert (day["high"].iloc[3], day["high_ts"].iloc[3]) == (11.0, ny(1, TUE, 16))
    assert day["low"].iloc[3] == 8.0


def test_the_cfd_monday_reads_friday_across_the_weekend():
    rows = [
        (ny(1, 8, 10), 5.0, 4.0),  # Thursday, the oldest
        (ny(1, 9, 10), 20.0, 18.0),
        (ny(1, 9, 16), 21.0, 17.0),
        (ny(1, 11, 18), 21.5, 19.0),  # Sunday's reopen is Monday's trading day
    ]

    day = run(rows, 3600).levels["D"].iloc[3]

    assert (day["high"], day["low"]) == (21.0, 17.0)
    assert day["high_taken_ts"] == ny(1, 11, 18)


def test_the_previous_week_and_month_are_their_completed_periods():
    rows = [
        (utc(12, 30, year=2025), 3.0, 2.0),  # December, in the week of Mon Dec 29: both oldest
        (utc(1, 2), 5.0, 4.0),
        (utc(1, 5), 10.0, 7.0),  # the week of Mon Jan 5
        (utc(1, 11, 23), 11.0, 8.0),
        (utc(1, 12), 10.0, 9.0),
        (utc(2, 2), 9.0, 8.5),  # February
    ]

    levels = run(rows, 3600, crypto=True).levels
    week, month = levels["W"], levels["M"]

    assert week["high"].iloc[:4].isna().all()
    assert (week["high"].iloc[4], week["high_ts"].iloc[4]) == (11.0, utc(1, 11, 23))
    assert (week["low"].iloc[4], week["low_ts"].iloc[4]) == (7.0, utc(1, 5))
    assert (week["high"].iloc[5], week["low"].iloc[5]) == (10.0, 9.0)
    assert month["high"].iloc[:5].isna().all()
    assert (month["high"].iloc[5], month["low"].iloc[5]) == (11.0, 4.0)
    assert month["low_ts"].iloc[5] == utc(1, 2)


# --- higher-TF AMD ------------------------------------------------------------------------------


def test_the_weekly_amd_is_mon_tue_a_wed_m_thu_fri_d_and_no_phase_on_the_weekend():
    days = [5, 6, 7, 8, 9, 10, 11, 12]  # Mon Jan 5 ... Mon Jan 12
    ranges = [(10, 9), (12, 8), (11, 10), (13, 9), (12, 7), (14, 6), (14, 6), (10, 9)]
    rows = [(ny(1, d, 10), float(h), float(lo)) for d, (h, lo) in zip(days, ranges)]

    week = run(rows, 3600).amd["W"]

    assert col(week, "phase") == ["A", "A", "M", "D", "D", "", "", "A"]
    starts = [ny(1, 5, 10)] * 2 + [ny(1, 7, 10)] + [ny(1, 8, 10)] * 2 + [-1, -1, ny(1, 12, 10)]
    assert col(week, "start_ts") == starts
    assert col(week, "high")[:5] == [10.0, 12.0, 11.0, 13.0, 13.0]
    assert col(week, "low")[:5] == [9.0, 8.0, 10.0, 9.0, 7.0]
    assert week["high"].iloc[5:7].isna().all()


def test_the_monthly_amd_is_days_1_to_7_a_8_to_14_m_and_15_on_d():
    rows = [(ny(month, day, 12), 10.0, 9.0) for month, day in
            ((1, 7), (1, 8), (1, 14), (1, 15), (1, 31), (2, 1))]  # fmt: skip

    month = run(rows, 3600).amd["M"]

    assert col(month, "phase") == ["A", "M", "M", "D", "D", "A"]


def test_the_quarterly_amd_is_its_three_months_and_the_yearly_its_four_quarters():
    rows = [(ny(month, 15, 12), 10.0, 9.0) for month in (1, 2, 3, 4, 7, 10)]

    amd = run(rows, 3600).amd

    assert col(amd["Q"], "phase") == ["A", "M", "D", "A", "A", "A"]
    assert col(amd["Y"], "phase") == ["A", "A", "A", "M", "D", "X"]


def test_a_weekly_phase_spanning_new_year_stays_one_phase():
    rows = [(ny(12, 31, 12), 10.0, 9.0), (ny(1, 1, 12, year=2027), 11.0, 8.0)]  # Thu, Fri

    week = run(rows, 3600).amd["W"]

    assert col(week, "phase") == ["D", "D"]
    assert col(week, "start_ts") == [ny(12, 31, 12)] * 2
    assert (week["high"].iloc[1], week["low"].iloc[1]) == (11.0, 8.0)


# --- macro time zones ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "hour, minute, trading_hours, inside",
    [(3, 45, True, True), (4, 14, True, True), (4, 15, True, False), (4, 44, True, False),
     (2, 10, True, False), (15, 50, True, True), (16, 5, True, False), (16, 5, False, True),
     (2, 10, False, True)],
)  # fmt: skip
def test_a_macro_zone_runs_from_45_to_15_past_the_hour_in_trading_hours(
    hour, minute, trading_hours, inside
):
    ts = ny(1, TUE, hour, minute)

    zone = one_bar(ts, macro_zone_trading_hours=trading_hours).macro_zone

    assert zone.tolist() == [inside]


# --- timeframe gates ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "tf_secs, sizes, sessions, levels, amd",
    [
        (20, CYCLE_SIZES, True, "DWM", "WMQY"),
        (300, ("270m", "90m", "30m", "10m"), True, "DWM", "WMQY"),
        (900, ("270m", "90m", "30m"), True, "DWM", "WMQY"),
        (3600, ("270m", "90m", "30m"), True, "DWM", "WMQY"),
        (7200, (), False, "DWM", "MQY"),
        (86400, (), False, "WM", "MQY"),
        (604800, (), False, "M", "QY"),
    ],
)
def test_a_feature_runs_only_on_the_timeframes_the_pine_computes_it_on(
    tf_secs, sizes, sessions, levels, amd
):
    empty = bars([])

    found = tmu_frames(empty, tf_secs, TmuConfig(sizes=CYCLE_SIZES))

    assert tuple(found.cycles) == sizes
    assert bool(found.sessions) == sessions
    assert (found.macro_zone is not None) == sessions
    assert "".join(found.levels) == levels
    assert "".join(found.amd) == amd


def test_the_default_cycles_are_the_pines_270m_90m_and_30m():
    found = tmu_frames(bars([]), 60)

    assert tuple(found.cycles) == ("270m", "90m", "30m")


def test_the_amd_gate_can_be_turned_off():
    found = tmu_frames(bars([]), 604800, TmuConfig(amd_tf_gate=False))

    assert "".join(found.amd) == "WMQY"


def test_an_unknown_cycle_size_is_rejected():
    with pytest.raises(ValueError, match="unknown cycle sizes"):
        TmuEngine(60, TmuConfig(sizes=("45m",)))


# --- engine and frames --------------------------------------------------------------------------


def random_walk(n, start):
    rng = np.random.default_rng(7)
    close = 100 + rng.standard_normal(n).cumsum()
    rows = [(start + 60 * k, c + 0.4, c - 0.4) for k, c in enumerate(close.tolist())]
    return bars(rows)


def test_the_live_engine_steps_match_the_frame_rows():
    walk = random_walk(3 * 1440, utc(1, 9, 20))  # Friday 15:00 NY to Monday, crypto
    config = TmuConfig(sizes=CYCLE_SIZES, crypto=True)
    engine = TmuEngine(60, config)

    steps = [engine.step(t, h, lo) for t, h, lo in walk[["ts", "high", "low"]].itertuples(False)]
    frames = tmu_frames(walk, 60, config)

    for group in ("cycles", "sessions", "levels", "amd"):
        for name, frame in getattr(frames, group).items():
            stepped = pd.DataFrame([astuple(getattr(s, group)[name])[1:] for s in steps],
                                   columns=frame.columns)  # fmt: skip
            pd.testing.assert_frame_equal(stepped, frame)
    assert [s.macro_zone for s in steps] == frames.macro_zone.tolist()


def test_a_bars_values_do_not_change_when_later_bars_arrive():
    walk = random_walk(2 * 1440, utc(1, TUE, 4))
    config = TmuConfig(sizes=CYCLE_SIZES, crypto=True)
    cut = 1500

    early = tmu_frames(walk.iloc[:cut], 60, config)
    full = tmu_frames(walk, 60, config)

    for group in ("cycles", "sessions", "levels", "amd"):
        for name, frame in getattr(early, group).items():
            pd.testing.assert_frame_equal(frame, getattr(full, group)[name].iloc[:cut])
