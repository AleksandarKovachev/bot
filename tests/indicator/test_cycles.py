from datetime import date, datetime, timezone

import numpy as np
import pytest

from po3bt.indicator.cycles import (
    CYCLE_SPAN_S,
    CYCLES,
    DEFAULT_CYCLES,
    MIN_OK_MINUTES,
    NC,
    cycle_id_matrix,
    cycle_ids,
    mfo_of,
    runs_on,
    trading_day,
)
from po3bt.timeutil import NY

# Pine cid_arr rows 0-5: the sess_day multiplier of the intra-day cycles (no year term since v29.6).
_WINDOW_BASE = (500, 200, 100, 20, 10, 10)


def ny_ts(year, month, day, hour=0, minute=0):
    return int(datetime(year, month, day, hour, minute, tzinfo=NY).timestamp())


def window_parts(ts):
    # Cycle ids 0-5 minus their date-dependent base: the position inside the window.
    # The base is rebuilt from the calendar date, independently of the module under test.
    local = datetime.fromtimestamp(ts, tz=NY)
    day_key = (local.date() - date(1970, 1, 1)).days
    sess_day = day_key + 1 if local.hour * 60 + local.minute >= 1140 else day_key
    ids = cycle_ids(ts)
    return tuple(ids[ci] - sess_day * day_mult for ci, day_mult in enumerate(_WINDOW_BASE))


def test_constants_are_consistent():
    assert len(CYCLES) == NC == 11
    assert len(MIN_OK_MINUTES) == NC
    assert set(CYCLE_SPAN_S) == set(CYCLES)
    assert DEFAULT_CYCLES <= set(CYCLES)
    assert "M" not in DEFAULT_CYCLES


@pytest.mark.parametrize(
    "hour, minute, mfo",
    [(19, 0, 0), (0, 0, 300), (18, 59, 1439), (16, 0, 1260)],
)
def test_mfo_is_0_at_19_ny_and_300_at_midnight_ny(hour, minute, mfo):
    ts = ny_ts(2026, 10, 22, hour, minute)

    assert cycle_ids(ts)[1] % 200 == mfo // 10


@pytest.mark.parametrize(
    "month, day, hour, minute, mfo",
    [
        (10, 22, 19, 0, 0),
        (10, 22, 0, 0, 300),
        (10, 22, 2, 30, 450),
        (10, 22, 7, 0, 720),
        (10, 22, 16, 0, 1260),
        (10, 22, 18, 59, 1439),
        (3, 8, 19, 0, 0),
        (3, 8, 7, 0, 720),
        (11, 1, 7, 0, 720),
    ],
)
def test_mfo_of_counts_minutes_from_19_ny(month, day, hour, minute, mfo):
    assert mfo_of(ny_ts(2026, month, day, hour, minute)) == mfo


def test_session_day_rolls_at_19_ny():
    before = cycle_ids(ny_ts(2026, 10, 22, 18, 59))[6]
    at_roll = cycle_ids(ny_ts(2026, 10, 22, 19, 0))[6]
    next_midnight = cycle_ids(ny_ts(2026, 10, 23, 0, 0))[6]

    assert at_roll - before == 1
    assert next_midnight == at_roll


def test_session_day_follows_calendar_across_short_month():
    last_evening = cycle_ids(ny_ts(2026, 2, 28, 19, 0))[6]
    next_midnight = cycle_ids(ny_ts(2026, 3, 1, 0, 0))[6]
    midday = cycle_ids(ny_ts(2026, 3, 1, 12, 0))[6]

    assert last_evening == next_midnight == midday


def test_the_new_year_session_does_not_split_at_midnight():
    # v29.6: the intra-day and Day ids carry no year term, so the session opening on Dec 31 at
    # 19:00 is one window through Jan 1 (v27.11 added the calendar year and split it at 00:00).
    evening = cycle_ids(ny_ts(2026, 12, 31, 19, 0))
    after_midnight = cycle_ids(ny_ts(2027, 1, 1, 0, 0))

    for ci in (2, 4, 5, 6):  # 30M slot 10 = 00:00-00:29 differs; AM/PM, SESS and D must not
        assert (after_midnight[ci] == evening[ci]) is (ci != 2)
    assert after_midnight[2] - evening[2] == 10   # 00:00 is 300 minutes after 19:00: 300 // 30


def test_week_id_uses_the_iso_week_year_across_new_year():
    # 2025-12-29 (Mon) .. 2026-01-04 (Sun) is ISO week 1 of 2026: one Week id across Jan 1.
    monday = cycle_ids(ny_ts(2025, 12, 29, 12, 0))[7]
    new_year = cycle_ids(ny_ts(2026, 1, 1, 12, 0))[7]
    next_monday = cycle_ids(ny_ts(2026, 1, 5, 0, 0))[7]

    assert monday == new_year == 1 + 2026 * 60
    assert next_monday - new_year == 1


@pytest.mark.parametrize(
    "ci, before, after",
    [
        (0, (19, 2), (19, 3)),
        (1, (19, 9), (19, 10)),
        (2, (19, 29), (19, 30)),
        (3, (20, 29), (20, 30)),
    ],
)
def test_ids_change_exactly_at_window_boundaries(ci, before, after):
    window_start = cycle_ids(ny_ts(2026, 10, 22, 19, 0))[ci]
    last_inside = cycle_ids(ny_ts(2026, 10, 22, *before))[ci]
    first_outside = cycle_ids(ny_ts(2026, 10, 22, *after))[ci]

    assert last_inside == window_start
    assert first_outside == window_start + 1


@pytest.mark.parametrize(
    "hour, minute, am_pm, sess",
    [
        (19, 0, -1, 0),
        (2, 29, -1, 0),
        (2, 30, -1, 1),
        (7, 0, 0, 2),
        (11, 29, 0, 2),
        (11, 30, 1, 2),
        (15, 59, 1, 2),
        (16, 0, -1, -1),
        (18, 59, -1, -1),
    ],
)
def test_am_pm_and_session_ids(hour, minute, am_pm, sess):
    parts = window_parts(ny_ts(2026, 10, 22, hour, minute))

    assert parts[4] == am_pm
    assert parts[5] == sess


@pytest.mark.parametrize(
    "month, day, utc_hour",
    [(3, 7, 0), (3, 8, 23), (10, 31, 23), (11, 1, 0)],
)
def test_clock_follows_dst(month, day, utc_hour):
    ts = ny_ts(2026, month, day, 19, 0)

    assert datetime.fromtimestamp(ts, tz=NY).hour == 19
    assert (ts // 3600) % 24 == utc_hour
    assert cycle_ids(ts)[1] % 200 == 0
    assert window_parts(ts) == (0, 0, 0, 0, -1, 0)


W, D, M, Q, Y = (CYCLES.index(name) for name in ("W", "D", "M", "Q", "Y"))


def test_a_crypto_week_rolls_with_the_session_day_at_19_ny_on_sunday():
    sunday_before = cycle_ids(ny_ts(2026, 10, 25, 18, 59))
    sunday_roll = cycle_ids(ny_ts(2026, 10, 25, 19, 0))
    monday = cycle_ids(ny_ts(2026, 10, 26, 12, 0))

    assert sunday_roll[W] - sunday_before[W] == 1
    assert sunday_roll[W] == monday[W] and sunday_roll[D] == monday[D]


def test_an_oanda_monday_daily_bar_that_opens_on_sunday_is_in_mondays_week():
    # The user's chart: OANDA daily bars open at 17:00 NY the evening before their date.
    friday = cycle_ids(ny_ts(2026, 12, 3, 17, 0), crypto=False)
    monday = cycle_ids(ny_ts(2026, 12, 6, 17, 0), crypto=False)
    wednesday = cycle_ids(ny_ts(2026, 12, 8, 17, 0), crypto=False)

    assert monday[W] - friday[W] == 1
    assert monday[W] == wednesday[W]
    assert trading_day(ny_ts(2026, 12, 6, 17, 0), crypto=False) == (
        date(2026, 12, 7) - date(1970, 1, 1)).days  # fmt: skip


def test_the_cfd_sunday_open_is_part_of_mondays_day_not_a_day_of_its_own():
    sunday_open = cycle_ids(ny_ts(2026, 12, 6, 17, 0), crypto=False)
    sunday_18 = cycle_ids(ny_ts(2026, 12, 6, 18, 0), crypto=False)
    monday_10 = cycle_ids(ny_ts(2026, 12, 7, 10, 0), crypto=False)
    friday_16 = cycle_ids(ny_ts(2026, 12, 4, 16, 0), crypto=False)

    assert sunday_open[D] == sunday_18[D] == monday_10[D]
    assert monday_10[D] - friday_16[D] == 3  # the previous Day window is Friday's
    assert sunday_open[W] == monday_10[W] != friday_16[W]


def test_the_first_daily_bar_of_a_month_quarter_and_year_belongs_to_it():
    december_1 = cycle_ids(ny_ts(2026, 11, 30, 17, 0), crypto=False)
    january_1 = cycle_ids(ny_ts(2026, 12, 31, 17, 0), crypto=False)
    binance_jan_1 = cycle_ids(int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp()))

    assert (december_1[M], december_1[Q]) == (12 + 2026 * 20, 4 + 2026 * 10)
    assert (january_1[M], january_1[Q], january_1[Y]) == (1 + 2027 * 20, 1 + 2027 * 10, 2027)
    assert binance_jan_1[Y] == 2027  # 00:00 UTC, 19:00 NY on Dec 31: the session of Jan 1


def test_a_cfd_trading_day_on_a_weekend_joins_the_monday():
    saturday = trading_day(ny_ts(2026, 12, 5, 10, 0), crypto=False)
    friday_evening = trading_day(ny_ts(2026, 12, 4, 18, 0), crypto=False)

    monday = (date(2026, 12, 7) - date(1970, 1, 1)).days
    assert saturday == friday_evening == monday


def test_month_quarter_and_year_ids():
    ids = cycle_ids(ny_ts(2026, 10, 22, 12, 0))

    assert ids[8] == 10 + 2026 * 20
    assert ids[9] == 4 + 2026 * 10
    assert ids[10] == 2026


@pytest.mark.parametrize(
    "month, quarter",
    [(1, 1), (3, 1), (4, 2), (6, 2), (7, 3), (9, 3), (10, 4), (12, 4)],
)
def test_quarter_id_groups_months_in_threes(month, quarter):
    assert cycle_ids(ny_ts(2026, month, 15, 12, 0))[9] == quarter + 2026 * 10


@pytest.mark.parametrize(
    "cycle, tf_secs, expected",
    [
        ("3M", 60, True),
        ("3M", 120, True),
        ("3M", 180, False),
        ("10M", 300, True),
        ("10M", 600, False),
        ("90M", 900, True),
        ("90M", 1800, True),
        ("90M", 3600, False),
        ("AM/PM", 3600, True),
        ("AM/PM", 7200, False),
        ("SESS", 3600, True),
        ("D", 86400, True),
        ("W", 604800, True),
        ("Y", 604800, True),
    ],
)
def test_runs_on(cycle, tf_secs, expected):
    assert runs_on(cycle, tf_secs) is expected


def test_runs_on_rejects_unknown_cycle():
    with pytest.raises(ValueError):
        runs_on("2M", 60)


@pytest.mark.parametrize("crypto", [True, False])
def test_cycle_id_matrix_matches_cycle_ids(crypto):
    rng = np.random.default_rng(7)
    first = ny_ts(2026, 1, 1) // 60
    last = ny_ts(2027, 1, 1) // 60
    ts = rng.integers(first, last, 500) * 60

    matrix = cycle_id_matrix(ts, crypto)

    assert matrix.shape == (500, NC)
    assert matrix.dtype == np.int64
    for i, value in enumerate(ts.tolist()):
        assert tuple(matrix[i].tolist()) == cycle_ids(value, crypto)


@pytest.mark.parametrize("crypto", [True, False])
def test_cycle_id_matrix_matches_cycle_ids_at_calendar_edges(crypto):
    edges = [
        ny_ts(2026, 3, 8, 1, 59),
        ny_ts(2026, 3, 8, 3, 0),
        ny_ts(2026, 3, 8, 19, 0),
        ny_ts(2026, 11, 1, 0, 59),
        ny_ts(2026, 11, 1, 1, 0) + 3600,
        ny_ts(2026, 11, 1, 18, 59),
        ny_ts(2026, 11, 1, 19, 0),
        ny_ts(2026, 12, 31, 18, 59),
        ny_ts(2026, 12, 31, 19, 0),
        ny_ts(2027, 1, 1, 0, 0),
        ny_ts(2027, 1, 3, 23, 59),
        ny_ts(2027, 1, 4, 0, 0),
        ny_ts(2026, 2, 28, 19, 0),
        ny_ts(2026, 3, 1, 0, 0),
        ny_ts(2026, 12, 6, 16, 59),
        ny_ts(2026, 12, 6, 17, 0),
        ny_ts(2026, 12, 31, 17, 0),
        ny_ts(2026, 12, 5, 10, 0),
    ]

    matrix = cycle_id_matrix(np.array(edges, dtype=np.int64), crypto)

    for i, value in enumerate(edges):
        assert tuple(matrix[i].tolist()) == cycle_ids(value, crypto)


def test_cycle_id_matrix_of_empty_input_has_no_rows():
    matrix = cycle_id_matrix(np.array([], dtype=np.int64))

    assert matrix.shape == (0, NC)
    assert matrix.dtype == np.int64
