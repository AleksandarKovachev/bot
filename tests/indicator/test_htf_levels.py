from datetime import datetime, timezone

import pandas as pd
import pytest

from po3bt.indicator.htf_levels import (
    LevelSmt,
    NearLevel,
    level_smts,
    merge_levels,
    near_levels,
    period_key,
    period_tag,
    periods,
)


def utc(month, day=15, hour=0, year=2026):
    return int(datetime(year, month, day, hour, tzinfo=timezone.utc).timestamp())


def monthly(highs, lows, first_month=1):
    # One bar on the 15th of each month from first_month on; None leaves the month without data.
    rows = [(utc(first_month + i), hi, lo) for i, (hi, lo) in enumerate(zip(highs, lows))
            if hi is not None]  # fmt: skip
    return pd.DataFrame(rows, columns=["ts", "high", "low"])


RISING_LOWS = [90.0, 95.0, 96.0, 97.0]  # no low is ever taken
ASOF_APR = utc(4, 20)


def months(chart, corr, asof=ASOF_APR, **kwargs):
    return level_smts(chart, [corr], ["AG"], asof, "M", 12, crypto=True, **kwargs)


def test_the_chart_took_a_monthly_high_the_correlate_did_not():
    chart = monthly([100.0, 110.0, 105.0, 112.0], RISING_LOWS)
    corr = monthly([50.0, 55.0, 52.0, 54.0], [40.0, 45.0, 46.0, 47.0])

    found = months(chart, corr)

    # Feb's high is taken by April on the chart only; March's is taken by both (no SMT).
    assert found == [LevelSmt("M", "Feb 26", "high", 110.0, utc(2), True, ("AG",), utc(4), 112.0)]


def test_the_correlate_took_a_level_the_chart_did_not():
    chart = monthly([100.0, 110.0, 105.0, 108.0], RISING_LOWS)
    corr = monthly([50.0, 55.0, 52.0, 56.0], [40.0, 45.0, 46.0, 47.0])

    found = months(chart, corr)

    assert len(found) == 1
    smt = found[0]
    assert (smt.tag, smt.side, smt.chart_took, smt.who) == ("Feb 26", "high", False, ("AG",))
    # The line ends on the chart's high of the month the correlate took the level in.
    assert (smt.end_ts, smt.end_price) == (utc(4), 108.0)


def test_recent_keeps_only_takes_of_this_or_the_previous_period():
    chart = monthly([100.0, 110.0, 115.0, 108.0, 107.0], [*RISING_LOWS, 98.0])
    corr = monthly([50.0, 55.0, 53.0, 52.0, 51.0], [40.0, 45.0, 46.0, 47.0, 48.0])
    asof = utc(5, 20)

    recent = months(chart, corr, asof)
    every = months(chart, corr, asof, recent=False)

    assert recent == []  # Feb's high was taken in March, two months before May
    assert [(s.tag, s.end_ts, s.end_price) for s in every] == [("Feb 26", utc(3), 115.0)]


def test_the_oldest_period_began_before_the_data_and_is_never_a_level():
    chart = monthly([120.0, 100.0, 125.0], RISING_LOWS[:3])
    corr = monthly([60.0, 50.0, 55.0], [40.0, 45.0, 46.0])

    found = months(chart, corr, utc(3, 20))

    assert found == []  # January would be an SMT, but it is partial


def test_an_inverted_correlate_is_read_on_its_opposite_side():
    chart = monthly([100.0, 110.0, 105.0, 112.0], RISING_LOWS)
    dxy_holds = monthly([103.0, 102.0, 101.0, 100.0], [95.0, 90.0, 92.0, 91.0])
    dxy_breaks = monthly([103.0, 102.0, 101.0, 100.0], [95.0, 90.0, 92.0, 89.0])

    def run(dxy):
        return level_smts(chart, [dxy], ["DXY"], ASOF_APR, "M", 12, crypto=True, inverted=[True])

    held, broke = run(dxy_holds), run(dxy_breaks)

    # Gold took Feb's high; the dollar's mirror level is Feb's LOW, which it held: an SMT.
    assert [(s.tag, s.side, s.who) for s in held] == [("Feb 26", "high", ("DXY",))]
    assert broke == []  # the dollar broke Feb's low as gold broke its high: no divergence


def test_a_correlate_without_data_for_a_period_is_left_out_of_it():
    chart = monthly([100.0, 110.0, 105.0, 112.0], RISING_LOWS)
    corr = monthly([50.0, None, 52.0, 51.0], [40.0, None, 46.0, 47.0])

    found = months(chart, corr)

    # Feb has no correlate data; March's high was taken by the chart only (112 > 105, 51 < 52).
    assert [(s.tag, s.who) for s in found] == [("Mar 26", ("AG",))]


def test_two_correlates_diverge_on_the_same_level():
    chart = monthly([100.0, 110.0, 105.0, 112.0], RISING_LOWS)
    lagging = monthly([50.0, 55.0, 52.0, 54.0], [40.0, 45.0, 46.0, 47.0])

    found = level_smts(chart, [lagging, lagging], ["AG", "PL"], ASOF_APR, "M", 12, crypto=True)

    assert [s.who for s in found] == [("AG", "PL")]


def test_n_back_limits_the_completed_periods_read():
    chart = monthly([100.0, 110.0, 105.0, 112.0], RISING_LOWS)
    corr = monthly([50.0, 55.0, 52.0, 54.0], [40.0, 45.0, 46.0, 47.0])

    found = level_smts(chart, [corr], ["AG"], ASOF_APR, "M", 1, crypto=True)

    assert found == []  # only March is read, and both took it


def test_cfd_periods_start_with_the_trading_day_that_opens_at_17_ny():
    friday_close = utc(1, 30, 21)  # 16:00 New York on Friday 30 Jan, part of January
    sunday_open = utc(2, 1, 23)  # 18:00 New York on Sunday 1 Feb, the Monday 2 Feb session
    jan_31_evening = utc(1, 31, 22)  # 17:00 New York on 31 Jan: the 1 Feb trading day

    keys = [period_key(ts, "M", crypto=False) for ts in (friday_close, sunday_open, jan_31_evening)]
    crypto_key = period_key(jan_31_evening, "M", crypto=True)

    assert keys == [202601, 202602, 202602]
    assert crypto_key == 202601


def test_period_keys_and_tags():
    ts = utc(9, 30, 12, year=2025)

    keys = [period_key(ts, p, crypto=True) for p in ("Y", "Q", "M")]

    assert keys == [2025, 202503, 202509]
    assert [period_tag(k, p) for k, p in zip(keys, ("Y", "Q", "M"))] == ["2025", "Q3-25", "Sep 25"]
    with pytest.raises(ValueError, match="period"):
        period_key(ts, "W", crypto=True)


def test_periods_track_each_extreme_and_stop_before_asof():
    frame = pd.DataFrame({
        "ts": [utc(1, 5), utc(1, 20), utc(2, 3), utc(2, 10)],
        "high": [10.0, 12.0, 11.0, 99.0],
        "low": [5.0, 6.0, 4.0, 1.0],
    })  # fmt: skip

    found = periods(frame, "M", True, utc(2, 10))

    assert [(p.key, p.high, p.high_ts, p.low, p.low_ts) for p in found] == [
        (202601, 12.0, utc(1, 20), 5.0, utc(1, 5)),
        (202602, 11.0, utc(2, 3), 4.0, utc(2, 3)),
    ]


def level(period, tag, who=("AG",), price=110.0, end_ts=utc(4)):
    return LevelSmt(period, tag, "high", price, utc(2), True, who, end_ts, 112.0)


def test_merge_joins_the_same_line_in_year_quarter_month_order():
    found = [level("Y", "2025"), level("Q", "Q4-25", price=110.004), level("M", "Dec 25"),
             level("M", "Nov 25", who=("PL",)), level("M", "Oct 25", end_ts=utc(3))]  # fmt: skip

    merged = merge_levels(found, mintick=0.01)

    assert [m.tag for m in merged] == ["2025+Q4-25+Dec 25", "Nov 25", "Oct 25"]
    assert merged[0].period == "Y" and merged[0].level == 110.0


def quarterly(highs, lows, first_year=2025):
    # One bar in the middle month of each quarter from Q1 of first_year on.
    rows = [(utc(2 + 3 * (i % 4), year=first_year + i // 4), hi, lo)
            for i, (hi, lo) in enumerate(zip(highs, lows))]  # fmt: skip
    return pd.DataFrame(rows, columns=["ts", "high", "low"])


Q_RISING_LOWS = [10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0, 17.0]  # Q1-25 ... Q4-26, never taken
ASOF_DEC_26 = utc(12, 10, year=2026)
SILVER_Q = [40.0, 42.0, 50.0, 48.0, 44.0, 45.0, 46.0, 49.0]  # Q3-25 stands; Q4-25 taken now


def quarters(chart, corr, recent=True, short="AU"):
    return level_smts(chart, [corr], [short], ASOF_DEC_26, "Q", 8, crypto=True, recent=recent)


def test_gold_taking_q3_25_now_while_silver_only_took_q4_25_is_a_quarter_smt():
    silver = quarterly(SILVER_Q, Q_RISING_LOWS)
    gold = quarterly([3000.0, 3200.0, 3800.0, 3700.0, 3600.0, 3650.0, 3750.0, 3900.0],
                     [x * 100 for x in Q_RISING_LOWS])  # fmt: skip

    found = quarters(silver, gold)

    # On the silver chart: gold took its Q3-25 high this quarter, silver did not (49 < 50);
    # Q4-25 was taken by both, so it is no SMT.
    assert found == [LevelSmt("Q", "Q3-25", "high", 50.0, utc(8, year=2025), False, ("AU",),
                              utc(11, year=2026), 49.0)]  # fmt: skip


def test_a_q3_25_level_gold_swept_in_q1_26_is_an_old_smt_shown_only_with_all():
    silver = quarterly(SILVER_Q, Q_RISING_LOWS)
    gold = quarterly([3000.0, 3200.0, 3800.0, 3700.0, 3850.0, 3650.0, 3750.0, 3900.0],
                     [x * 100 for x in Q_RISING_LOWS])  # fmt: skip

    recent = quarters(silver, gold)
    every = quarters(silver, gold, recent=False)

    assert recent == []  # gold's first take was three quarters ago; trading there again is no take
    assert [(s.tag, s.end_ts, s.end_price) for s in every] == [
        ("Q3-25", utc(2, year=2026), 44.0)]


SILVER_NEAR = [30.0, 31.0, 50.0, 32.0, 33.0, 34.0, 35.0]  # Q3-25's 50 stands, the rest is below


def near_quarters(silver_now, gold_now, near_pct=0.5):
    silver = quarterly([*SILVER_NEAR, silver_now], Q_RISING_LOWS)
    gold = quarterly([3000.0, 3010.0, 3800.0, 3020.0, 3030.0, 3040.0, 3050.0, gold_now],
                     [x * 100 for x in Q_RISING_LOWS])  # fmt: skip
    return near_levels(silver, [gold], ["AU"], ASOF_DEC_26, "Q", 8, near_pct, crypto=True)


def test_gold_close_to_its_q3_25_high_while_silver_is_far_is_an_almost_smt():
    found = near_quarters(silver_now=46.0, gold_now=3790.0)  # 8 % and 0.26 % below

    assert found == [NearLevel("Q", "Q3-25", "high", 50.0, utc(8, year=2025), ("AU",), (False,),
                               utc(11, year=2026), 46.0)]  # fmt: skip


def test_the_chart_can_be_the_near_side():
    found = near_quarters(silver_now=49.9, gold_now=3700.0)

    assert [(n.tag, n.who, n.chart_near) for n in found] == [("Q3-25", ("AU",), (True,))]


@pytest.mark.parametrize("silver_now, gold_now, near_pct", [
    (49.9, 3790.0, 0.5),  # both near: nothing between them
    (46.0, 3700.0, 0.5),  # both far
    (46.0, 3790.0, 0.0),  # off
    (46.0, 3810.0, 0.5),  # gold took it: a real SMT, not an almost one
])  # fmt: skip
def test_no_almost_smt_when_both_or_neither_are_near_or_a_side_took_it(silver_now, gold_now,
                                                                       near_pct):
    assert near_quarters(silver_now, gold_now, near_pct) == []


def test_near_pct_must_not_be_negative():
    with pytest.raises(ValueError, match="near_pct"):
        near_quarters(46.0, 3790.0, near_pct=-1.0)
