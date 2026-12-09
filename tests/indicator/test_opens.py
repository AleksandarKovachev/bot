from datetime import datetime, timezone

import pandas as pd
import pytest

from po3bt.indicator.opens import (
    OpeningGap,
    PeriodCandle,
    event_horizon,
    gaps_in_force,
    ohl_kind,
    opening_gaps,
    period_ohl,
    session_ohl,
    true_opens,
)
from po3bt.timeutil import NY

H1 = 3600
M1 = 60


def ny(month, day, hour=0, minute=0, year=2026):
    return int(datetime(year, month, day, hour, minute, tzinfo=NY).timestamp())


def utc(month, day, hour=0, minute=0, year=2026):
    return int(datetime(year, month, day, hour, minute, tzinfo=timezone.utc).timestamp())


def frame(rows):
    # rows: (ts, open, high, low, close)
    columns = ["ts", "open", "high", "low", "close"]
    return pd.DataFrame(rows, columns=columns).astype({"ts": "int64"})


def flat(times, opens):
    # The opens do not read the candle body: one unchanged bar per open.
    return frame([(t, o, o + 1.0, o - 1.0, o) for t, o in zip(times, opens)])


def plain(series):
    return [None if pd.isna(v) else v for v in series.tolist()]


def gap(kind, ts, bottom, top):
    return OpeningGap(kind, ts, bottom, top, top, bottom, (top + bottom) / 2.0)


# ---------------------------------------------------------------- true opens


def test_the_midnight_open_is_the_first_bar_of_each_new_york_day():
    times = [ny(1, 5, 22), ny(1, 5, 23), ny(1, 6, 0), ny(1, 6, 1)]
    bars = flat(times, [10.0, 11.0, 12.0, 13.0])

    opens = true_opens(bars)

    # The data's first bar starts a day too (Pine na(ny_h[1])), even at 22:00.
    assert plain(opens["midnight_open"]) == [10.0, 10.0, 12.0, 12.0]
    assert plain(opens["midnight_ts"]) == [times[0], times[0], times[2], times[2]]


def test_the_midnight_open_follows_new_york_midnight_across_the_dst_change():
    # DST starts on Sun 8 Mar 2026: midnight is 05:00Z on the 8th and 04:00Z on the 9th.
    times = [utc(3, 8, 4), utc(3, 8, 5), utc(3, 8, 6), utc(3, 9, 3), utc(3, 9, 4), utc(3, 9, 5)]
    bars = flat(times, [1.0, 2.0, 3.0, 4.0, 5.0, 6.0])

    opens = true_opens(bars, crypto=True)

    assert plain(opens["midnight_open"]) == [1.0, 2.0, 2.0, 2.0, 5.0, 5.0]


def test_the_0930_open_is_the_first_bar_at_or_after_0930_and_holds_into_the_next_day():
    times = [ny(1, 5, 8), ny(1, 5, 9), ny(1, 5, 10), ny(1, 5, 11), ny(1, 6, 8), ny(1, 6, 10)]
    bars = flat(times, [1.0, 2.0, 3.0, 4.0, 5.0, 6.0])

    opens = true_opens(bars)

    # On 1h bars no bar starts at 09:30: the 10:00 bar takes it.
    assert plain(opens["ny930_open"]) == [None, None, 3.0, 3.0, 3.0, 6.0]
    assert plain(opens["ny930_ts"]) == [None, None, times[2], times[2], times[2], times[5]]


def test_a_day_whose_first_bar_is_after_0930_takes_the_0930_open_from_it():
    times = [ny(1, 5, 15), ny(1, 6, 11), ny(1, 6, 12)]
    bars = flat(times, [1.0, 2.0, 3.0])

    opens = true_opens(bars)

    # Bar 0 counts too: Pine reads nz(ny_mins[1], 0) = 0, which is before 09:30.
    assert plain(opens["ny930_open"]) == [1.0, 2.0, 2.0]


def test_the_0930_open_is_0930_new_york_on_both_sides_of_dst():
    # 09:00 / 10:00 NY: 14:00Z / 15:00Z on Fri 6 Mar (EST), 13:00Z / 14:00Z on Mon 9 Mar (EDT).
    times = [utc(3, 6, 14), utc(3, 6, 15), utc(3, 9, 13), utc(3, 9, 14)]
    bars = flat(times, [1.0, 2.0, 3.0, 4.0])

    opens = true_opens(bars, crypto=True)

    assert plain(opens["ny930_ts"]) == [None, times[1], times[1], times[3]]


def test_the_cycle_open_restarts_every_90_minutes_from_new_york_midnight():
    times = [ny(1, 6, 0) + k * 30 * M1 for k in range(8)]  # 00:00 ... 03:30
    bars = flat(times, [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0])

    opens = true_opens(bars)

    # 00:00, 01:30 and 03:00 start a cycle; 02:30 (where TMU's slots start) does not.
    assert plain(opens["cycle_open"]) == [1.0, 1.0, 1.0, 4.0, 4.0, 4.0, 7.0, 7.0]


def test_a_new_day_starts_a_cycle_open_in_the_same_slot():
    bars = flat([ny(1, 5, 0, 30), ny(1, 6, 0, 45)], [1.0, 2.0])

    opens = true_opens(bars)

    assert plain(opens["cycle_open"]) == [1.0, 2.0]


def test_a_period_open_is_known_only_when_the_period_starts_in_the_data():
    # Crypto daily bars, Mon 29 Dec 2025 ... Tue 6 Jan 2026.
    times = [utc(12, 29, year=2025) + k * 86_400 for k in range(9)]
    bars = flat(times, [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0])

    opens = true_opens(bars, crypto=True)

    # Bar 0 opens the ISO week 2026-W01 at Monday 00:00 UTC, so that open is known, and Jan 1
    # does not start a second week. December began before the data: no month or year open.
    assert plain(opens["week_open"]) == [1.0] * 7 + [8.0, 8.0]
    assert plain(opens["month_open"]) == [None] * 3 + [4.0] * 6
    assert plain(opens["year_open"]) == [None] * 3 + [4.0] * 6
    assert plain(opens["year_ts"]) == [None] * 3 + [times[3]] * 6


def test_a_cfd_week_opens_on_sunday_1700_new_york_which_also_sets_the_midnight_open():
    times = [ny(1, 9, 15), ny(1, 9, 16), ny(1, 11, 17), ny(1, 11, 18), ny(1, 12, 0), ny(1, 12, 1)]
    bars = flat(times, [1.0, 2.0, 3.0, 4.0, 5.0, 6.0])

    opens = true_opens(bars)

    assert plain(opens["week_open"]) == [None, None, 3.0, 3.0, 3.0, 3.0]
    # Sunday is a new New York day, so its 17:00 open is the 00:00 open until Monday 00:00.
    assert plain(opens["midnight_open"]) == [1.0, 1.0, 3.0, 3.0, 5.0, 5.0]


def test_a_cfd_month_opens_with_the_trading_day_that_starts_the_evening_before():
    # Wed 1 Apr 2026 trades from Tue 31 Mar 17:00 NY.
    times = [ny(3, 31, 15), ny(3, 31, 16), ny(3, 31, 17), ny(3, 31, 18), ny(4, 1, 0)]
    bars = flat(times, [1.0, 2.0, 3.0, 4.0, 5.0])

    opens = true_opens(bars)

    assert plain(opens["month_open"]) == [None, None, 3.0, 3.0, 3.0]


def test_above_midnight_is_the_close_strictly_above_the_midnight_open():
    bars = frame([
        (ny(1, 6, 0), 100.0, 102.0, 99.0, 101.0),
        (ny(1, 6, 1), 101.0, 101.5, 98.0, 99.0),
        (ny(1, 6, 2), 99.0, 100.5, 98.5, 100.0),
    ])  # fmt: skip

    opens = true_opens(bars)

    assert opens["above_midnight"].tolist() == [True, False, False]


def test_empty_bars_give_empty_outputs():
    bars = frame([])

    opens = true_opens(bars)
    track = period_ohl(bars, "D", H1)
    gaps = opening_gaps(bars, H1)

    assert len(opens) == 0 and "above_midnight" in opens.columns
    assert track.closed == () and len(track.live) == 0
    assert gaps == []


# ---------------------------------------------------------------- OH / OL


@pytest.mark.parametrize(
    ("candle", "kind"),
    [
        ((1.0, 10.0, 0.0, 8.0), 2),  # closed up, opened in the lower third: clean OL
        ((5.0, 10.0, 0.0, 8.0), 1),  # closed up: OL
        ((9.0, 10.0, 0.0, 2.0), -2),  # closed down, opened in the upper third: clean OH
        ((5.0, 10.0, 0.0, 2.0), -1),  # closed down: OH
        ((5.0, 10.0, 0.0, 5.0), 0),  # doji
        ((33.0, 100.0, 0.0, 50.0), 2),  # exactly 0.33 of the range is still the outer third
        ((34.0, 100.0, 0.0, 50.0), 1),
        ((67.0, 100.0, 0.0, 50.0), -2),
        ((5.0, 5.0, 5.0, 5.0), 0),  # no range
    ],
)
def test_ohl_kind_classifies_a_candle_by_its_close_and_where_it_opened(candle, kind):
    result = ohl_kind(*candle)

    assert int(result) == kind


def test_the_shape_follows_the_close_so_an_open_near_the_high_that_closed_up_is_an_ol():
    result = ohl_kind(11.5, 12.0, 0.0, 11.8)

    assert int(result) == 1


def test_a_day_is_classified_on_the_next_days_first_bar_and_the_partial_first_day_is_skipped():
    six = 6 * H1
    bars = frame([
        (utc(1, 1, 12), 5.0, 6.0, 4.0, 5.5),  # Jan 1 began before the data
        (utc(1, 1, 18), 5.5, 9.0, 5.0, 8.0),
        (utc(1, 2, 0), 10.0, 11.0, 9.5, 10.5),
        (utc(1, 2, 0) + six, 10.5, 15.0, 10.0, 14.0),
        (utc(1, 2, 0) + 2 * six, 14.0, 21.0, 13.0, 20.0),
        (utc(1, 2, 0) + 3 * six, 20.0, 20.5, 19.0, 20.0),
        (utc(1, 3, 0), 20.0, 22.0, 18.0, 19.0),
    ])  # fmt: skip

    track = period_ohl(bars, "D", six, crypto=True)

    # Jan 2: open 10 at 0.5 / 11.5 of the range from its low, closed up at 20: a clean OL.
    assert track.closed == (PeriodCandle("D", utc(1, 2), utc(1, 3), 10.0, 21.0, 9.5, 20.0, 2),)
    # Live: the forming day so far, with each bar's close; (10 - 9.5) / 1.5 is above 0.33.
    assert plain(track.live) == [None, None, 1, 2, 2, 2, -1]


def test_a_cfd_week_runs_from_sunday_1700_to_friday_and_is_classified_on_the_next_sunday():
    bars = frame([
        (ny(1, 9, 16), 98.0, 99.0, 97.0, 98.5),  # the week before began before the data
        (ny(1, 11, 17), 100.0, 101.0, 99.0, 100.5),
        (ny(1, 14, 10), 100.5, 110.0, 100.0, 108.0),
        (ny(1, 16, 16), 108.0, 109.0, 104.0, 105.0),
        (ny(1, 18, 17), 105.5, 106.0, 105.0, 105.2),
    ])  # fmt: skip

    track = period_ohl(bars, "W", H1)

    candle = PeriodCandle("W", ny(1, 11, 17), ny(1, 18, 17), 100.0, 110.0, 99.0, 105.0, 2)
    assert track.closed == (candle,)


def test_a_period_not_above_the_chart_timeframe_is_off():
    times = [ny(1, 5, 17) + k * 86_400 for k in range(4)]
    bars = frame([(t, 1.0, 3.0, 0.5, 2.0) for t in times])

    track = period_ohl(bars, "D", 86_400)

    assert track.closed == ()
    assert plain(track.live) == [None] * 4


SESSION_ROWS = [
    (ny(1, 5, 18, 30), 10.0, 10.0, 10.0, 10.0),  # no session
    (ny(1, 5, 19), 10.0, 12.0, 9.0, 11.0),  # Asia
    (ny(1, 6, 1), 11.0, 13.0, 10.5, 12.5),
    (ny(1, 6, 2, 30), 12.5, 13.0, 8.0, 9.0),  # London
    (ny(1, 6, 6, 30), 9.0, 9.5, 7.0, 7.5),
    (ny(1, 6, 7), 7.5, 8.0, 7.2, 8.0),  # 07:00 - 09:30: no session
    (ny(1, 6, 9, 30), 8.0, 9.0, 7.9, 8.5),  # NY
    (ny(1, 6, 15, 30), 8.5, 8.6, 6.0, 6.5),
    (ny(1, 6, 16), 6.5, 6.6, 6.4, 6.5),  # no session
]  # fmt: skip


def test_sessions_are_asia_london_and_ny_from_0930_with_the_gaps_unclassified():
    bars = frame(SESSION_ROWS)
    t = bars["ts"].tolist()

    track = session_ohl(bars, 30 * M1)

    assert track.closed == (
        PeriodCandle("Asia", t[1], t[3], 10.0, 13.0, 9.0, 12.5, 2),
        PeriodCandle("London", t[3], t[5], 12.5, 13.0, 7.0, 7.5, -2),
        PeriodCandle("NY", t[6], t[8], 8.0, 9.0, 6.0, 6.5, -1),  # (9 - 8) / 3 is above 0.33
    )
    assert plain(track.live) == [None, 1, 2, -2, -2, None, 2, -1, None]


def test_the_ny_session_can_open_at_0700():
    bars = frame(SESSION_ROWS)
    t = bars["ts"].tolist()

    track = session_ohl(bars, 30 * M1, ny_open="07:00")

    assert track.closed[-1] == PeriodCandle("NY", t[5], t[8], 7.5, 9.0, 6.0, 6.5, -1)


def test_the_session_the_data_starts_in_is_skipped():
    bars = frame(SESSION_ROWS[2:])

    track = session_ohl(bars, 30 * M1)

    assert [c.period for c in track.closed] == ["London", "NY"]


def test_sessions_are_off_above_a_4h_chart():
    bars = frame(SESSION_ROWS)

    track = session_ohl(bars, 6 * H1)

    assert track.closed == ()
    assert plain(track.live) == [None] * len(SESSION_ROWS)


# ---------------------------------------------------------------- opening gaps

CFD_WEEKEND_ROWS = [
    (ny(1, 9, 16, 58), 100.4, 100.5, 100.1, 100.2),
    (ny(1, 9, 16, 59), 100.2, 100.3, 99.9, 100.0),  # Friday's last close
    (ny(1, 11, 17), 101.5, 101.6, 101.2, 101.4),  # Sunday's first open
]  # fmt: skip


def test_cfd_gaps_open_at_the_1700_new_york_breaks_not_at_midnight():
    bars = frame([
        *CFD_WEEKEND_ROWS,
        (ny(1, 12, 0), 101.0, 101.3, 100.8, 101.2),  # NY midnight: a jump but no gap
        (ny(1, 12, 16, 59), 101.8, 102.1, 101.7, 102.0),
        (ny(1, 12, 17), 101.5, 101.6, 101.4, 101.5),  # Tuesday's trading day opens
        (ny(1, 13, 16, 59), 101.5, 101.6, 100.9, 101.0),
        (ny(1, 13, 17), 101.0, 101.2, 100.9, 101.1),  # opens at the close: zero-size
    ])  # fmt: skip

    gaps = opening_gaps(bars, M1)

    # On Sunday the NWOG is the day's gap, so there is no NDOG.
    assert gaps == [
        OpeningGap("NWOG", ny(1, 11, 17), 100.0, 101.5, 101.5, 100.0, 100.75),
        OpeningGap("NDOG", ny(1, 12, 17), 102.0, 101.5, 102.0, 101.5, 101.75),
    ]


def test_without_nwogs_the_weekend_gap_is_an_ndog():
    bars = frame(CFD_WEEKEND_ROWS)

    gaps = opening_gaps(bars, M1, nwog=False)

    assert gaps == [OpeningGap("NDOG", ny(1, 11, 17), 100.0, 101.5, 101.5, 100.0, 100.75)]


def test_cfd_gaps_stay_at_1700_new_york_across_dst():
    bars = frame([
        (utc(3, 6, 21), 100.0, 100.0, 100.0, 100.0),  # Fri 16:00 EST
        (utc(3, 6, 21, 59), 99.0, 99.0, 99.0, 99.0),  # Fri 16:59 EST
        (utc(3, 8, 21), 101.0, 101.0, 101.0, 101.0),  # Sun 17:00 EDT
        (utc(3, 9, 20, 59), 103.0, 103.0, 103.0, 103.0),  # Mon 16:59 EDT
        (utc(3, 9, 21), 102.0, 102.0, 102.0, 102.0),  # Mon 17:00 EDT
    ])  # fmt: skip

    gaps = opening_gaps(bars, M1)

    assert [(g.kind, g.ts, g.prev_close) for g in gaps] == [
        ("NWOG", utc(3, 8, 21), 99.0),
        ("NDOG", utc(3, 9, 21), 103.0),
    ]


def test_a_daily_chart_has_nwogs_but_no_ndogs():
    # CFD daily bars open at 17:00 NY the evening before their date: Thu, Fri, Mon, Tue.
    bars = frame([
        (ny(1, 7, 17), 100.0, 101.0, 99.0, 100.5),
        (ny(1, 8, 17), 100.75, 101.0, 99.0, 100.25),
        (ny(1, 11, 17), 101.0, 102.0, 100.5, 101.5),
        (ny(1, 12, 17), 101.75, 102.0, 101.0, 101.25),
    ])  # fmt: skip

    gaps = opening_gaps(bars, 86_400)

    assert gaps == [OpeningGap("NWOG", ny(1, 11, 17), 100.25, 101.0, 101.0, 100.25, 100.625)]


def test_crypto_gaps_open_at_utc_midnight_and_the_week_on_monday():
    bars = frame([
        (utc(1, 4, 23), 10.0, 10.0, 10.0, 10.0),  # Sunday
        (utc(1, 5, 0), 12.0, 12.0, 12.0, 12.0),  # Monday 00:00 UTC: NWOG
        (utc(1, 5, 23), 14.0, 14.0, 14.0, 14.0),
        (utc(1, 6, 0), 13.0, 13.0, 13.0, 13.0),  # Tuesday 00:00 UTC: NDOG
    ])  # fmt: skip

    gaps = opening_gaps(bars, H1, crypto=True)

    assert gaps == [
        OpeningGap("NWOG", utc(1, 5), 10.0, 12.0, 12.0, 10.0, 11.0),
        OpeningGap("NDOG", utc(1, 6), 14.0, 13.0, 14.0, 13.0, 13.5),
    ]


def test_gaps_in_force_are_the_newest_of_a_kind_formed_so_far():
    gaps = [gap("NWOG" if t == 3 else "NDOG", t, float(t), t + 0.5) for t in range(1, 8)]

    ndogs = gaps_in_force(gaps, 6, "NDOG")
    nwogs = gaps_in_force(gaps, 6, "NWOG")
    two = gaps_in_force(gaps, 6, "NDOG", keep=2)

    assert [g.ts for g in ndogs] == [6, 5, 4, 2]
    assert [g.ts for g in nwogs] == [3]
    assert [g.ts for g in two] == [6, 5]


def test_the_event_horizon_is_the_middle_of_the_space_between_two_nwogs():
    low = gap("NWOG", 1, 100.0, 104.0)
    high = gap("NWOG", 2, 110.0, 112.0)
    overlapping = gap("NWOG", 3, 103.0, 111.0)

    above = event_horizon(high, low)
    below = event_horizon(low, high)
    none = event_horizon(overlapping, low)

    assert above == below == 107.0
    assert none is None
