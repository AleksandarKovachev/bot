import math
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest

from po3bt.indicator.liquidity import (
    EVENT_COLUMNS,
    IN_LEVEL,
    OUTSIDE,
    RESPECTED,
    Level,
    LiquidityCfg,
    LiquidityTracker,
    level_class,
    levels_frame,
    liquidity_events,
    parity_frame,
    standing_at,
    trading_date,
    visible_levels,
)
from po3bt.timeutil import NY

H = 3600
NY_ONLY = (("NY", 7 * 60, 16 * 60),)
ASIA_ONLY = (("Asia", 19 * 60, 2 * 60 + 30),)
NY_SESSION = {"sessions": NY_ONLY, "day": False, "week": False, "engineered": False}
SWINGS_1H = {"projected": False, "swing_strength": 2, "swing_tfs": ("1H",)}
# Hourly highs / lows with a 2-bar swing high at hour 2 and a swing low at hour 4.
HIGHS = [90.0, 91.0, 97.0, 92.0, 91.0, 90.0, 90.0, 90.0]
LOWS = [88.0, 88.0, 88.0, 87.0, 85.0, 87.0, 88.0, 88.0]


def ny(month, day, hour, minute=0, year=2026):
    return int(datetime(year, month, day, hour, minute, tzinfo=NY).timestamp())


def utc(month, day, hour, minute=0, year=2026):
    return int(datetime(year, month, day, hour, minute, tzinfo=timezone.utc).timestamp())


def frame(rows):
    # (ts, high, low) rows; open and close at the middle, inside the dealing range 81-108 (PO3 27).
    return pd.DataFrame([(ts, (hi + lo) / 2, hi, lo, (hi + lo) / 2) for ts, hi, lo in rows],
                        columns=["ts", "open", "high", "low", "close"])  # fmt: skip


def run(rows, tf_secs=H, kind="crypto", **cfg):
    return liquidity_events(frame(rows), tf_secs, kind=kind, po3=27, cfg=LiquidityCfg(**cfg))


def hourly(start, highs, lows):
    return [(start + k * H, hi, lo) for k, (hi, lo) in enumerate(zip(highs, lows))]


def quarters(rows):
    # Each hourly bar as four 15m bars, its high and low printed by the :15 bar.
    out = []
    for ts, hi, lo in rows:
        out += [(ts, 89.5, 88.5), (ts + 900, hi, lo), (ts + 1800, 89.5, 88.5),
                (ts + 2700, 89.5, 88.5)]  # fmt: skip
    return out


def picked(table, *columns, event=None, side=None):
    if event is not None:
        table = table[table["event"] == event]
    if side is not None:
        table = table[table["side"] == side]
    return list(table[list(columns)].itertuples(index=False, name=None))


@pytest.mark.parametrize(
    ("price", "is_high", "expected"),
    [
        (86.0, True, OUTSIDE),  # 5 units of DR/27 above RL: in no band
        (93.0, False, OUTSIDE),  # 12: between FCL 9 +-1 and EQ 13.5 +-1
        (89.0, True, IN_LEVEL),  # 8: in the FCL band, short of its mid
        (90.0, True, RESPECTED),  # on the FCL line
        (91.0, True, RESPECTED),  # beyond it
        (91.0, False, IN_LEVEL),  # a low above the line has not reached it
        (105.0, True, IN_LEVEL),  # 24: in the RH band, under the line
        (105.0, False, RESPECTED),
        (84.0, False, IN_LEVEL),  # 3: in the RL band, above the line
        (84.0, True, RESPECTED),
    ],
)
def test_a_level_is_judged_by_the_band_it_sits_in(price, is_high, expected):
    dr_low, dr_range = 81.0, 27.0

    found = level_class(price, is_high, dr_low, dr_range)

    assert found == expected


def test_the_band_grid_repeats_every_dealing_range():
    copies = (-2, -1, 1, 2)

    outside = [level_class(86.0 + 27 * k, True, 81.0, 27.0) for k in copies]
    on_fcl = [level_class(90.0 + 27 * k, True, 81.0, 27.0) for k in copies]

    assert outside == [OUTSIDE] * 4
    assert on_fcl == [RESPECTED] * 4


def test_a_high_a_float_hair_short_of_the_mid_has_reached_it():
    dr_low, dr_range = 1.0, 0.27  # (1.18 - 1.0) / (0.27 / 27) is 17.999999999999993

    found = level_class(1.18, True, dr_low, dr_range), level_class(1.179, True, dr_low, dr_range)

    assert found == (RESPECTED, IN_LEVEL)


def test_a_session_high_and_low_are_offered_on_the_first_bar_after_the_window():
    rows = [
        (ny(1, 6, 6), 99.0, 85.0),  # 06:00 New York: before the window
        (ny(1, 6, 7), 92.0, 87.0),
        (ny(1, 6, 10), 97.0, 88.0),
        (ny(1, 6, 13), 93.0, 86.0),
        (ny(1, 6, 15), 96.0, 88.0),
        (ny(1, 6, 16), 94.0, 89.0),  # 16:00: the first bar after it
    ]

    events = run(rows, **NY_SESSION)

    columns = ("event", "name", "price", "formed_ts", "period_ts", "added_ts", "cls")
    assert picked(events, *columns) == [
        ("added", "NY High", 97.0, ny(1, 6, 10), ny(1, 6, 7), ny(1, 6, 16), OUTSIDE),
        ("added", "NY Low", 86.0, ny(1, 6, 13), ny(1, 6, 7), ny(1, 6, 16), OUTSIDE),
    ]


def test_the_asia_window_runs_across_midnight_new_york():
    rows = [
        (ny(1, 5, 18), 99.0, 85.0),  # before 19:00
        (ny(1, 5, 19), 92.0, 87.0),
        (ny(1, 5, 23), 93.0, 88.0),
        (ny(1, 6, 1), 96.0, 86.0),  # past midnight, still Asia
        (ny(1, 6, 2), 94.0, 88.0),
        (ny(1, 6, 3), 93.0, 88.0),  # the first bar after 02:30
    ]

    events = run(rows, sessions=ASIA_ONLY, day=False, week=False, engineered=False)

    assert picked(events, "name", "price", "formed_ts", "period_ts", "added_ts") == [
        ("Asia High", 96.0, ny(1, 6, 1), ny(1, 5, 19), ny(1, 6, 3)),
        ("Asia Low", 86.0, ny(1, 6, 1), ny(1, 5, 19), ny(1, 6, 3)),
    ]


def test_the_windows_follow_new_york_time_across_the_dst_switch():
    rows = [
        (utc(3, 6, 11), 99.0, 86.0),  # Fri 06:00 EST: before NY
        (utc(3, 6, 12), 96.0, 87.0),  # 07:00 EST
        (utc(3, 6, 21), 92.0, 88.0),  # 16:00 EST
        (utc(3, 9, 10), 99.0, 86.0),  # Mon 06:00 EDT: before NY
        (utc(3, 9, 11), 97.0, 87.0),  # 07:00 EDT
        (utc(3, 9, 20), 92.0, 88.0),  # 16:00 EDT
    ]

    events = run(rows, **NY_SESSION)

    assert picked(events, "price", "formed_ts", "added_ts", event="added", side="high") == [
        (96.0, utc(3, 6, 12), utc(3, 6, 21)),
        (97.0, utc(3, 9, 11), utc(3, 9, 20)),
    ]


def test_a_session_high_on_its_band_line_was_respected_and_is_not_kept():
    rows = [
        (ny(1, 6, 7), 90.0, 87.0),  # 90: the FCL line, 9 units above RL
        (ny(1, 6, 10), 89.0, 86.0),
        (ny(1, 6, 16), 88.0, 87.0),
    ]

    events = run(rows, **NY_SESSION)

    assert picked(events, "event", "name", "price") == [("added", "NY Low", 86.0)]


def test_a_wick_beyond_a_level_takes_it_and_a_touch_does_not():
    rows = [
        (ny(1, 6, 10), 97.0, 86.0),
        (ny(1, 6, 16), 94.0, 89.0),  # offers NY High 97 and NY Low 86
        (ny(1, 6, 17), 97.0, 86.0),  # touches both
        (ny(1, 6, 18), 97.5, 87.0),
        (ny(1, 6, 19), 92.0, 85.99),
    ]

    levels = levels_frame(run(rows, **NY_SESSION, states=False))  # v28.2: a wick deletes it

    assert picked(levels, "name", "end", "taken_ts") == [
        ("NY High", "taken", ny(1, 6, 18)),
        ("NY Low", "taken", ny(1, 6, 19)),
    ]


def test_a_level_offered_on_a_bar_that_trades_through_it_is_taken_on_that_bar():
    rows = [
        (ny(1, 6, 10), 97.0, 86.0),
        (ny(1, 6, 16), 98.0, 89.0),  # offers NY High 97 and trades above it
    ]

    events = run(rows, **NY_SESSION, states=False)

    assert picked(events, "event", "ts", side="high") == [
        ("added", ny(1, 6, 16)),
        ("taken", ny(1, 6, 16)),
    ]
    assert standing_at(events, ny(1, 6, 16))["name"].tolist() == ["NY Low"]


NY_THEN_DAY = [
    (utc(1, 5, 23), 92.0, 88.0),  # bar 0: Jan 5 is partial
    (utc(1, 6, 0), 92.0, 87.0),  # Jan 6 opens (19:00 New York)
    (utc(1, 6, 14), 97.0, 88.0),  # 09:00 New York
    (utc(1, 6, 18), 93.0, 86.0),  # 13:00
    (utc(1, 6, 21), 92.0, 88.0),  # 16:00: offers NY High 97 and NY Low 86
    (utc(1, 7, 0), 92.0, 87.0),  # Jan 7: offers PDH 97 and PDL 86, the same prices
]


def test_the_previous_day_high_on_the_ny_high_is_one_level_tagged_with_both():
    rows = NY_THEN_DAY

    events = run(rows, sessions=NY_ONLY, week=False, engineered=False)

    assert picked(events, "ts", "event", "name", "tags") == [
        (utc(1, 6, 21), "added", "NY High", ("NY",)),
        (utc(1, 6, 21), "added", "NY Low", ("NY",)),
        (utc(1, 7, 0), "tagged", "NY High", ("NY", "D")),
        (utc(1, 7, 0), "tagged", "NY Low", ("NY", "D")),
    ]


def test_standing_at_shows_each_level_as_it_stood_after_that_bar():
    rows = [*NY_THEN_DAY, (utc(1, 7, 14), 98.0, 87.0)]  # takes the high
    events = run(rows, sessions=NY_ONLY, week=False, engineered=False)

    snapshots = [picked(standing_at(events, ts), "name", "tags")
                 for ts in (utc(1, 6, 18), utc(1, 6, 21), utc(1, 7, 0), utc(1, 7, 14))]  # fmt: skip

    assert snapshots == [
        [],
        [("NY High", ("NY",)), ("NY Low", ("NY",))],
        [("NY High", ("NY", "D")), ("NY Low", ("NY", "D"))],
        [("NY Low", ("NY", "D"))],
    ]


def test_the_previous_utc_day_is_offered_on_the_midnight_bar():
    rows = [
        (utc(1, 5, 23), 99.0, 80.0),  # bar 0: Jan 5 is partial
        (utc(1, 6, 0), 92.0, 87.0),
        (utc(1, 6, 12), 97.0, 86.0),
        (utc(1, 6, 23), 93.0, 88.0),
        (utc(1, 7, 0), 92.0, 88.0),
    ]

    events = run(rows, sessions=(), week=False, engineered=False)

    assert picked(events, "name", "price", "formed_ts", "period_ts", "added_ts") == [
        ("PDH", 97.0, utc(1, 6, 12), utc(1, 6, 0), utc(1, 7, 0)),
        ("PDL", 86.0, utc(1, 6, 12), utc(1, 6, 0), utc(1, 7, 0)),
    ]


def test_the_first_period_is_partial_and_never_offered_even_from_its_open():
    rows = [
        (utc(1, 6, 0), 97.0, 86.0),  # the data starts on Jan 6's first bar
        (utc(1, 6, 12), 92.0, 87.0),
        (utc(1, 7, 0), 92.0, 88.0),
    ]

    events = run(rows, sessions=(), week=False, engineered=False)

    assert events.empty


def test_a_crypto_day_is_the_utc_date():
    stamps = [utc(3, 5, 23, 59), utc(3, 6, 0)]

    found = [trading_date(ts, crypto=True) for ts in stamps]

    assert found == [date(2026, 3, 5), date(2026, 3, 6)]


def test_a_cfd_day_opens_at_17_new_york_in_winter_and_in_summer():
    # 17:00 New York is 22:00 UTC on Mar 5 (EST) and 21:00 UTC on Mar 9 (EDT).
    stamps = [ny(3, 5, 16, 59), ny(3, 5, 17), ny(3, 9, 16, 59), ny(3, 9, 17)]

    found = [trading_date(ts, crypto=False) for ts in stamps]

    assert found == [date(2026, 3, 5), date(2026, 3, 6), date(2026, 3, 9), date(2026, 3, 10)]


def test_after_the_weekend_gap_the_sunday_open_offers_fridays_high_and_low():
    rows = [
        (ny(3, 5, 16), 99.0, 80.0),  # bar 0: Thursday's trading day, partial
        (ny(3, 5, 17), 92.0, 85.0),  # Thu 17:00 EST opens Friday's trading day
        (ny(3, 6, 10), 97.0, 87.0),
        (ny(3, 6, 16), 93.0, 88.0),  # the last bar before the weekend
        (ny(3, 8, 18), 93.0, 88.0),  # Sun 18:00 EDT, past the DST switch: Monday's trading day
    ]

    events = run(rows, kind="metal", sessions=(), week=False, engineered=False)

    assert picked(events, "name", "price", "formed_ts", "period_ts", "added_ts") == [
        ("PDH", 97.0, ny(3, 6, 10), ny(3, 5, 17), ny(3, 8, 18)),
        ("PDL", 85.0, ny(3, 5, 17), ny(3, 5, 17), ny(3, 8, 18)),
    ]


def test_the_previous_week_is_offered_on_the_first_bar_of_the_next_week():
    rows = [
        (utc(3, 1, 0), 99.0, 80.0),  # bar 0: Sunday, the partial week of Feb 23
        (utc(3, 2, 0), 92.0, 87.0),  # Monday: the week of Mar 2 opens
        (utc(3, 4, 8), 97.0, 86.0),
        (utc(3, 8, 20), 93.0, 88.0),  # Sunday
        (utc(3, 9, 0), 92.0, 88.0),  # Monday
    ]

    events = run(rows, tf_secs=4 * H, sessions=(), day=False, engineered=False)

    assert picked(events, "name", "price", "formed_ts", "period_ts", "added_ts") == [
        ("PWH", 97.0, utc(3, 4, 8), utc(3, 2, 0), utc(3, 9, 0)),
        ("PWL", 86.0, utc(3, 4, 8), utc(3, 2, 0), utc(3, 9, 0)),
    ]


def test_the_previous_month_is_offered_only_when_month_is_switched_on():
    rows = [
        (utc(1, 31, 0), 99.0, 80.0),  # bar 0: January is partial
        (utc(2, 1, 0), 92.0, 87.0),
        (utc(2, 15, 0), 97.0, 86.0),
        (utc(3, 1, 0), 92.0, 88.0),
    ]
    only_periods = {"sessions": (), "day": False, "week": False, "engineered": False}

    on = run(rows, tf_secs=4 * H, month=True, **only_periods)
    by_default = run(rows, tf_secs=4 * H, **only_periods)

    assert picked(on, "name", "price", "added_ts") == [
        ("PMH", 97.0, utc(3, 1, 0)),
        ("PML", 86.0, utc(3, 1, 0)),
    ]
    assert by_default.empty


def test_past_the_cap_the_oldest_level_drops_off():
    rows = [
        (ny(1, 6, 10), 97.0, 86.0),
        (ny(1, 6, 16), 94.0, 89.0),  # NY High 97, NY Low 86
        (ny(1, 7, 10), 96.0, 87.0),
        (ny(1, 7, 16), 94.0, 89.0),  # NY High 96, NY Low 87: one level per side fits
    ]

    events = run(rows, max_per_source=1, **NY_SESSION)

    assert picked(events, "ts", "event", "price") == [
        (ny(1, 6, 16), "added", 97.0),
        (ny(1, 6, 16), "added", 86.0),
        (ny(1, 7, 16), "added", 96.0),
        (ny(1, 7, 16), "capped", 97.0),
        (ny(1, 7, 16), "added", 87.0),
        (ny(1, 7, 16), "capped", 86.0),
    ]


def test_a_1h_swing_registers_with_the_hour_after_the_one_that_confirmed_it():
    rows = hourly(utc(1, 6, 0), HIGHS, LOWS)

    events = run(rows, **SWINGS_1H)

    # The 02:00 high is a swing once 04:00 closes; Pine's [1] shows it on the 05:00 bar.
    columns = ("event", "name", "price", "formed_ts", "added_ts", "tags", "rank")
    assert picked(events, *columns) == [
        ("added", "1H Swing High", 97.0, utc(1, 6, 2), utc(1, 6, 5), ("1H",), 1),
        ("added", "1H Swing Low", 85.0, utc(1, 6, 4), utc(1, 6, 7), ("1H",), 1),
    ]
    assert standing_at(events, utc(1, 6, 4)).empty


def test_on_a_15m_chart_the_swing_registers_on_the_last_bar_of_the_revealing_hour():
    rows = quarters(hourly(utc(1, 6, 0), HIGHS, LOWS))

    events = run(rows, tf_secs=900, **SWINGS_1H)

    # formed_ts is the swing's 1h bar (Pine time[lb + 1] on the HTF), not the 15m bar.
    assert picked(events, "name", "formed_ts", "added_ts") == [
        ("1H Swing High", utc(1, 6, 2), utc(1, 6, 5, 45)),
        ("1H Swing Low", utc(1, 6, 4), utc(1, 6, 7, 45)),
    ]


def test_a_swing_the_revealing_hour_already_traded_through_still_registers():
    rows = quarters(hourly(utc(1, 6, 0), HIGHS[:6], LOWS[:6]))
    rows[21] = (utc(1, 6, 5, 15), 98.0, 88.5)  # above the 97 swing, before it shows at 05:45

    events = run(rows, tf_secs=900, **SWINGS_1H)

    assert picked(events, "event", "price", "added_ts") == [("added", 97.0, utc(1, 6, 5, 45))]


def test_the_same_swing_on_1h_and_4h_is_one_level_with_both_tags():
    highs = [90.0] * 24
    highs[9] = 97.0
    rows = hourly(utc(1, 6, 0), highs, [88.0] * 24)

    events = run(rows, projected=False, swing_strength=2)

    # 4H: the 08:00-12:00 bar is a swing once 16:00-20:00 closes; it shows with the 23:00 bar.
    assert picked(events, "ts", "event", "tags", "rank", "formed_ts") == [
        (utc(1, 6, 12), "added", ("1H",), 1, utc(1, 6, 9)),
        (utc(1, 6, 23), "tagged", ("1H", "4H"), 2, utc(1, 6, 9)),
    ]


def test_an_htf_bar_the_data_starts_inside_is_not_used():
    highs = [90.0] * 24
    highs[9] = 97.0
    rows = hourly(utc(1, 6, 0), highs, [88.0] * 24)[1:]  # from 01:00, inside 00:00-04:00

    events = run(rows, projected=False, swing_strength=2)

    assert picked(events, "ts", "event", "tags") == [(utc(1, 6, 12), "added", ("1H",))]


def test_a_swing_tf_below_the_chart_tf_is_not_used():
    highs = [90.0, 91.0, 97.0, 92.0, 91.0, 90.0]
    rows = [(utc(1, 6, 4 * k), hi, 88.0) for k, hi in enumerate(highs)]

    events = run(rows, tf_secs=4 * H, projected=False, swing_strength=2)

    assert picked(events, "ts", "event", "tags", "rank") == [(utc(1, 6, 20), "added", ("4H",), 2)]


def test_a_session_high_absorbs_the_swing_at_its_price():
    highs = [90.0, 90.0, 91.0, 97.0, 92.0, 90.0, 90.0, 90.0, 90.0, 90.0]
    rows = hourly(ny(1, 6, 7), highs, [88.0] * 10)  # 07:00 to 16:00 New York

    events = run(rows, sessions=NY_ONLY, day=False, week=False, swing_strength=2,
                 swing_tfs=("1H",))  # fmt: skip

    assert picked(events, "ts", "event", "kind", "tags", side="high") == [
        (ny(1, 6, 13), "added", "engineered", ("1H",)),
        (ny(1, 6, 16), "absorbed", "engineered", ("1H",)),
        (ny(1, 6, 16), "added", "projected", ("NY", "1H")),
    ]


def test_a_swing_at_a_standing_session_level_tags_it():
    highs = [90.0, 90.0, 90.0, 91.0, 97.0, 92.0, 90.0, 90.0]
    rows = hourly(ny(1, 5, 22), highs, [88.0] * 8)  # 22:00 to 05:00 New York

    events = run(rows, sessions=ASIA_ONLY, day=False, week=False, swing_strength=2,
                 swing_tfs=("1H",))  # fmt: skip

    assert picked(events, "ts", "event", "kind", "tags", side="high") == [
        (ny(1, 6, 3), "added", "projected", ("Asia",)),
        (ny(1, 6, 5), "tagged", "projected", ("Asia", "1H")),
    ]


def test_the_tracker_reports_the_standing_levels_bar_by_bar():
    tracker = LiquidityTracker(H, crypto=True, cfg=LiquidityCfg(**SWINGS_1H, states=False))
    rows = hourly(utc(1, 6, 0), [*HIGHS[:6], 98.0], LOWS[:7])

    seen = [(tracker.update(ts, hi, lo, 81.0, 27.0), tracker.standing()) for ts, hi, lo in rows]

    assert all(not events and not standing for events, standing in seen[:5])
    events_5, standing_5 = seen[5]
    assert [(e.event, e.level.price) for e in events_5] == [("added", 97.0)]
    assert [level.name for level in standing_5] == ["1H Swing High"]
    events_6, standing_6 = seen[6]
    assert [(e.event, e.level.taken_ts) for e in events_6] == [("taken", utc(1, 6, 6))]
    assert standing_6 == []


def test_events_up_to_a_bar_do_not_depend_on_the_bars_after_it():
    rng = np.random.default_rng(7)
    n, cut = 3000, 1700  # 5m bars over ten days: sessions, days and 1H / 4H swings
    close = 60000 + np.cumsum(rng.normal(0, 40, n))
    bars = pd.DataFrame({"ts": utc(1, 5, 0) + 300 * np.arange(n), "open": close,
                         "high": close + rng.uniform(0, 60, n),
                         "low": close - rng.uniform(0, 60, n), "close": close})  # fmt: skip

    full = liquidity_events(bars, 300)
    prefix = liquidity_events(bars.iloc[:cut], 300)

    assert set().union(*prefix["tags"]) >= {"Asia", "London", "NY AM", "NY PM", "D", "1H"}
    upto = full[full["ts"] <= bars["ts"].iloc[cut - 1]].reset_index(drop=True)
    pd.testing.assert_frame_equal(prefix, upto)


def test_an_unknown_swing_tf_is_rejected():
    swing_tfs = ("2H",)

    with pytest.raises(ValueError, match="swing_tfs"):
        LiquidityCfg(swing_tfs=swing_tfs)


def test_no_bars_give_an_empty_frame_with_every_column():
    bars = frame([])

    events = liquidity_events(bars, H)

    assert events.empty
    assert list(events.columns) == list(EVENT_COLUMNS)


M30 = 1800
Q = 900
NO_HTF = {"day": False, "week": False, "engineered": False}


def bars_every(step, start, stop, base=(89.5, 88.5), at=None):
    """Bars of `step` seconds in [start, stop) at base high / low, with `at` {ts: (high, low)}."""
    at = at or {}
    return [(ts, *at.get(ts, base)) for ts in range(start, stop, step)]


def test_the_default_sessions_are_asia_from_18_00_and_ny_am_and_pm():
    rows = bars_every(M30, ny(1, 5, 17, 30), ny(1, 6, 16, 30), at={
        ny(1, 5, 18): (96.0, 88.0), ny(1, 6, 3): (93.0, 88.0), ny(1, 6, 9): (97.0, 88.0),
        ny(1, 6, 13): (101.0, 88.0)})  # fmt: skip

    events = run(rows, tf_secs=M30, **NO_HTF)

    assert picked(events, "name", "price", "added_ts", event="added", side="high") == [
        ("Asia High", 96.0, ny(1, 6, 2, 30)), ("London High", 93.0, ny(1, 6, 7)),
        ("NY AM High", 97.0, ny(1, 6, 11, 30)), ("NY PM High", 101.0, ny(1, 6, 16)),
    ]  # fmt: skip


def test_a_90m_cycle_is_offered_after_its_window():
    rows = bars_every(Q, ny(1, 6, 2, 30), ny(1, 6, 6), at={ny(1, 6, 4, 45): (97.0, 88.0)})

    events = run(rows, tf_secs=Q, sessions=(), cycles=True, **NO_HTF)

    assert ("LO M High", 97.0, ny(1, 6, 5, 30)) in picked(events, "name", "price", "added_ts")


def test_cycles_and_30m_are_off_by_default():
    rows = bars_every(Q, ny(1, 6, 2, 30), ny(1, 6, 6), at={ny(1, 6, 4, 45): (97.0, 88.0)})

    events = run(rows, tf_secs=Q, sessions=(), **NO_HTF)

    assert events.empty


def test_a_30m_candle_expires_after_three_newer_candles():
    rows = bars_every(Q, ny(1, 6, 3), ny(1, 6, 5, 30), at={ny(1, 6, 3, 15): (97.0, 88.0)})

    events = run(rows, tf_secs=Q, sessions=(), candles_30m=3, **NO_HTF)

    mine = events[(events["price"] == 97.0) & (events["side"] == "high")]
    assert picked(mine, "event", "name", "ts") == [
        ("added", "30m High", ny(1, 6, 3, 30)), ("expired", "30m High", ny(1, 6, 5)),
    ]  # fmt: skip


def test_a_30m_candle_expires_at_its_sessions_end_and_the_last_one_is_not_offered():
    rows = bars_every(Q, ny(1, 6, 5, 30), ny(1, 6, 7, 30), at={ny(1, 6, 5, 45): (101.0, 88.0),
        ny(1, 6, 6, 15): (97.0, 88.0), ny(1, 6, 6, 45): (96.0, 88.0)})  # fmt: skip
    london = (("London", 150, 420),)

    events = run(rows, tf_secs=Q, sessions=london, candles_30m=3, **NO_HTF)

    thirty = events[events["source"] == "30m"]
    assert picked(thirty, "event", "price", "ts", side="high") == [
        ("added", 101.0, ny(1, 6, 6)),  # the 05:30 candle: also London's high
        ("added", 97.0, ny(1, 6, 6, 30)),  # the 06:00 candle
        ("tagged", 101.0, ny(1, 6, 7)),  # London's high tags it: it stays
        ("expired", 97.0, ny(1, 6, 7)),  # London ends
    ]  # the 06:30 candle (96.0) closes at 07:00 with London: never offered  # fmt: skip


def test_a_30m_level_tagged_by_a_session_stops_expiring():
    rows = bars_every(Q, ny(1, 6, 5, 30), ny(1, 6, 8), at={ny(1, 6, 5, 45): (97.0, 88.0)})
    london = (("London", 150, 420),)

    events = run(rows, tf_secs=Q, sessions=london, candles_30m=3, **NO_HTF)

    high = events[(events["price"] == 97.0) & (events["side"] == "high")]
    assert picked(high, "event", "tags") == [("added", ("30m",)), ("tagged", ("30m", "London"))]
    assert 97.0 in standing_at(events, ny(1, 6, 7, 45))["price"].tolist()


def test_cycle_windows_follow_new_york_time_across_the_dst_switch():
    rows = (bars_every(M30, utc(3, 6, 7), utc(3, 6, 10), at={utc(3, 6, 8): (96.0, 88.0)})
            + bars_every(M30, utc(3, 9, 6), utc(3, 9, 9), at={utc(3, 9, 7): (97.0, 88.0)}))

    events = run(rows, tf_secs=M30, sessions=(), cycles=True, **NO_HTF)

    lo_a = picked(events, "price", "added_ts", event="added", side="high")
    assert (96.0, utc(3, 6, 9)) in lo_a  # 04:00 EST = 09:00 UTC
    assert (97.0, utc(3, 9, 8)) in lo_a  # 04:00 EDT = 08:00 UTC


LONDON = (("London", 150, 420),)


def run_ohlc(rows, tf_secs, kind="crypto", **cfg):
    """(ts, high, low, close) rows; the dealing range 81-108 as in frame()."""
    bars = pd.DataFrame([(ts, close, hi, lo, close) for ts, hi, lo, close in rows],
                        columns=["ts", "open", "high", "low", "close"])  # fmt: skip
    return liquidity_events(bars, tf_secs, kind=kind, po3=27,
                            cfg=LiquidityCfg(**{**NO_HTF, **cfg}))  # fmt: skip


def series(step, start, stop, at=None):
    """Bars at 89.5 / 88.5 closing 89, with `at` {ts: (high, low, close)}."""
    at = at or {}
    return [(ts, *at.get(ts, (89.5, 88.5, 89.0))) for ts in range(start, stop, step)]


def london_97(step, stop, at):
    """London's high 97.0 at 06:00 NY (offered at 07:00), then `at`."""
    return series(step, ny(1, 6, 5), stop, at={ny(1, 6, 6): (97.0, 88.5, 89.0), **at})


def history(events, price=97.0, side="high"):
    mine = events[(events["price"] == price) & (events["side"] == side)]
    return picked(mine, "event", "ts")


def test_a_wick_beyond_sweeps_and_a_15m_close_purges():
    rows = london_97(300, ny(1, 6, 8), at={
        ny(1, 6, 7, 20): (97.5, 96.0, 96.5),  # a wick: swept
        ny(1, 6, 7, 25): (96.8, 95.5, 96.0),  # the 07:15 bucket closes inside
        ny(1, 6, 7, 40): (98.0, 96.5, 97.6)})  # the 07:30 bucket closes above: purged

    events = run_ohlc(rows, 300, sessions=LONDON)

    assert history(events) == [("added", ny(1, 6, 7)), ("swept", ny(1, 6, 7, 20)),
                               ("purged", ny(1, 6, 7, 40))]  # fmt: skip


def test_a_close_beyond_mid_bucket_does_not_purge():
    rows = london_97(300, ny(1, 6, 8), at={
        ny(1, 6, 7, 20): (97.5, 96.0, 96.5),
        ny(1, 6, 7, 30): (98.0, 96.5, 97.6),  # above 97 but 07:35 ends no 15m bucket
        ny(1, 6, 7, 40): (97.2, 96.0, 96.5)})  # the bucket closes back inside

    events = run_ohlc(rows, 300, sessions=LONDON)

    assert [e for e, _ in history(events)] == ["added", "swept"]


def test_a_level_swept_and_purged_by_the_same_bar_gets_both_events():
    rows = london_97(900, ny(1, 6, 8), at={ny(1, 6, 7, 15): (98.0, 96.5, 97.5)})

    events = run_ohlc(rows, 900, sessions=LONDON)

    assert history(events) == [("added", ny(1, 6, 7)), ("swept", ny(1, 6, 7, 15)),
                               ("purged", ny(1, 6, 7, 15))]  # fmt: skip


def test_on_charts_of_15m_and_above_every_close_is_a_purge_check():
    rows = london_97(1200, ny(1, 6, 8), at={ny(1, 6, 7, 20): (98.0, 96.5, 97.5)})  # 20m bars

    events = run_ohlc(rows, 1200, sessions=LONDON)

    assert ("purged", ny(1, 6, 7, 20)) in history(events)  # 07:40 ends no 15m bucket


def test_swept_levels_expire_at_the_trading_days_end():
    rows = london_97(3600, ny(1, 6, 20), at={ny(1, 6, 10): (98.0, 95.0, 96.0)})

    events = run_ohlc(rows, 3600, sessions=LONDON)

    assert history(events) == [("added", ny(1, 6, 7)), ("swept", ny(1, 6, 10)),
                               ("expired", ny(1, 6, 17))]  # 17:00 opens the next trading day


def test_fridays_swept_levels_expire_on_sundays_first_bar():
    friday = series(3600, ny(1, 9, 5), ny(1, 9, 17), at={ny(1, 9, 6): (97.0, 88.5, 89.0),
                                                        ny(1, 9, 10): (98.0, 95.0, 96.0)})
    sunday = series(3600, ny(1, 11, 18), ny(1, 11, 21))

    events = run_ohlc(friday + sunday, 3600, kind="index", sessions=LONDON)

    assert history(events)[-1] == ("expired", ny(1, 11, 18))


def test_past_the_swept_cap_the_oldest_swept_level_leaves():
    sessions = (("London", 150, 420), ("NY AM", 420, 690))
    rows = london_97(3600, ny(1, 6, 15), at={
        ny(1, 6, 9): (96.0, 88.5, 89.0),  # NY AM's high 96 (offered 11:30 -> 12:00 bar)
        ny(1, 6, 12): (96.5, 95.0, 95.5),  # sweeps 96
        ny(1, 6, 13): (97.5, 95.0, 96.0)})  # sweeps 97: the oldest swept (96) leaves

    events = run_ohlc(rows, 3600, sessions=sessions, swept_cap=1)

    assert ("capped", ny(1, 6, 13)) in history(events, price=96.0)
    assert history(events)[-1] == ("swept", ny(1, 6, 13))


def test_states_off_keep_the_old_taken_behavior():
    rows = london_97(900, ny(1, 6, 8), at={ny(1, 6, 7, 15): (98.0, 96.5, 97.5)})

    events = run_ohlc(rows, 900, sessions=LONDON, states=False)

    assert history(events) == [("added", ny(1, 6, 7)), ("taken", ny(1, 6, 7, 15))]


def test_nearest_only_draws_one_period_level_per_side():
    def level(k, source, side, price):
        return Level(k, "projected", side, source, price, 0, 0, 0, OUTSIDE, (source,))

    book = [level(0, "D", "high", 102.0), level(1, "D", "high", 100.0),
            level(2, "W", "high", 101.0), level(3, "Asia", "high", 103.0),
            level(4, "Asia", "high", 99.0), level(5, "D", "low", 90.0),
            level(6, "D", "low", 95.0)]  # fmt: skip

    shown = visible_levels(book, close=98.0)

    assert [lv.id for lv in shown] == [1, 2, 3, 4, 6]


def test_the_parity_frame_reports_the_nearest_untapped_levels_and_swept_counts():
    rows = london_97(900, ny(1, 6, 8), at={ny(1, 6, 7, 30): (97.5, 96.0, 96.5)})
    bars = pd.DataFrame([(ts, c, h, lo, c) for ts, h, lo, c in rows],
                        columns=["ts", "open", "high", "low", "close"])  # fmt: skip
    n = len(bars)

    frame = parity_frame(bars, 900, "crypto", [81.0] * n, [27.0] * n,
                         cfg=LiquidityCfg(**NO_HTF, sessions=LONDON))

    at = frame.set_index("ts")
    assert (at.loc[ny(1, 6, 7), "liq_hi"], at.loc[ny(1, 6, 7), "liq_swept_hi"]) == (97.0, 0)
    assert math.isnan(at.loc[ny(1, 6, 7, 30), "liq_hi"])
    assert at.loc[ny(1, 6, 7, 30), "liq_swept_hi"] == 1
    assert at.loc[ny(1, 6, 7), "liq_lo"] == 88.5


def test_a_30m_candle_that_absorbs_a_swing_keeps_the_swing_alive():
    # 15m bars: a 1H swing high 97 (02:15) registers at 05:45, after its own 30m level expired
    # at 04:00; the 06:00 candle prints 97 again and absorbs the swing at 06:30.
    rows = quarters(hourly(utc(1, 6, 0), HIGHS[:6], LOWS[:6]))
    rows += [(utc(1, 6, 6), 89.5, 88.5), (utc(1, 6, 6) + 900, 97.0, 88.5)]
    rows += [(utc(1, 6, 6) + 900 * k, 89.5, 88.5) for k in range(2, 10)]

    events = run(rows, tf_secs=Q, sessions=(), candles_30m=3, swing_strength=2,
                 swing_tfs=("1H",), day=False, week=False)  # fmt: skip

    high = events[(events["price"] == 97.0) & (events["side"] == "high")]
    assert high["event"].tolist()[-2:] == ["absorbed", "added"]  # it does not expire at 08:00
    assert 97.0 in standing_at(events, utc(1, 6, 8, 15))["price"].tolist()
