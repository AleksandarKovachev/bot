from datetime import datetime, timedelta

import pandas as pd
import pytest

from fixtures.ny_bars import ny, put, to_bars, trading_days
from po3bt.cfd.matrix import MatrixCfg, build_matrix_inputs, find_matrix_setups, select

DAY = "2026-12-03"


def at(hhmm: str, minutes: int) -> str:
    return (datetime.strptime(hhmm, "%H:%M") + timedelta(minutes=minutes)).strftime("%H:%M")


def purge_day(start: str = "04:10") -> pd.DataFrame:
    """LO A holds H 101 / L 99.0; LO M purges the high at `start` and turns down: the close back
    below 101 (reclaim) at +2, below the run's open 100 (CISD) at +3, below the swing low 99.65
    (MSS) at +4."""
    bars = trading_days("2026-12-02", DAY)
    put(bars, "2026-12-02", "20:00", low=98.0)  # Asia L
    put(bars, DAY, "02:40", low=99.0)  # LO A L
    put(bars, DAY, "03:00", high=101.0)  # LO A H
    put(bars, DAY, "03:10", low=99.6)  # the 03:00 30m candle's low, untaken
    put(bars, DAY, at(start, -5), low=99.65)  # the last swing low before the purge
    rows = [(100.0, 101.5, 99.9, 101.2), (101.2, 101.8, 101.0, 101.4),
            (101.4, 101.5, 100.6, 100.8), (100.8, 100.9, 99.8, 99.9),
            (99.9, 100.0, 99.3, 99.4)]  # fmt: skip
    for k, (o, h, lo, c) in enumerate(rows):
        put(bars, DAY, at(start, k), open=o, high=h, low=lo, close=c)
    return bars


def mirror(bars: pd.DataFrame) -> pd.DataFrame:
    return bars.assign(open=200 - bars["open"], high=200 - bars["low"], low=200 - bars["high"],
                       close=200 - bars["close"])  # fmt: skip


def purges(bars: pd.DataFrame, **cfg) -> pd.DataFrame:
    setups = find_matrix_setups(build_matrix_inputs(bars), MatrixCfg(**cfg))
    return setups[setups["setup"] == "purge"].reset_index(drop=True)


def test_purge_and_revert_confirms_at_the_first_of_mss_and_reclaim():
    row = purges(purge_day()).iloc[0]

    assert (row.dir, row.label, row.level) == (-1, "LO M", "LO A H")
    assert row.sweep_ts == ny(DAY, "04:10")
    assert row.decision_ts == ny(DAY, "04:13")  # the 04:12 close back below 101
    assert (row.extreme, row.extreme_ts) == (101.8, ny(DAY, "04:11"))
    assert row.depth == pytest.approx(0.8)
    assert (row.t1, row.t1_name, row.t2, row.t2_name) == (99.0, "LO A L", 98.0, "Asia L")


def test_purge_and_revert_long_mirrors_the_short():
    row = purges(mirror(purge_day())).iloc[0]

    assert (row.dir, row.level, row.decision_ts) == (1, "LO A L", ny(DAY, "04:13"))
    assert (row.extreme, row.t1, row.t1_name) == (pytest.approx(98.2), 101.0, "LO A H")


def test_mss_only_waits_for_the_close_below_the_swing():
    row = purges(purge_day(), confirm="mss").iloc[0]

    assert row.decision_ts == ny(DAY, "04:15")


def test_cisd_is_a_close_through_the_open_of_the_run_into_the_high():
    row = purges(purge_day(), confirm="cisd").iloc[0]

    assert row.decision_ts == ny(DAY, "04:14")  # 04:13 closes 99.9 below the 04:10 open 100


def test_no_confirmation_before_the_cycle_ends_is_no_setup():
    bars = purge_day("05:25")
    for hhmm in ("05:29", "05:30"):  # still above 101 when LO M ends at 05:30
        put(bars, DAY, hhmm, open=101.4, high=101.6, low=101.3, close=101.4)

    assert purges(bars, confirm="mss").empty


def test_an_invalidated_purge_re_arms_and_fires_again():
    bars = purge_day()
    put(bars, DAY, "04:20", open=100.0, high=103.0, low=100.0, close=102.5)
    put(bars, DAY, "04:21", open=102.5, high=102.6, low=100.5, close=100.7)

    rows = purges(bars)

    assert len(rows) == 2
    assert rows["invalid_ts"].tolist() == [ny(DAY, "04:20"), -1]
    assert (rows["decision_ts"].iat[1], rows["extreme"].iat[1]) == (ny(DAY, "04:22"), 103.0)


def test_the_stop_is_the_extreme_plus_the_atr_buffer():
    bars = purge_day()
    m = build_matrix_inputs(bars)

    row = find_matrix_setups(m, MatrixCfg(stop_atr=0.5)).query("setup == 'purge'").iloc[0]

    j = int((m.bars["ts"] == ny(DAY, "04:12")).to_numpy().argmax())
    assert row.stop == pytest.approx(101.8 + 0.5 * m.atr[j])


def test_targets_skip_30m_and_swing_levels():
    row = purges(purge_day()).iloc[0]

    # The 03:00 30m candle's low 99.6 and the 99.65 swing sit between the entry and LO A L.
    assert (row.t1, row.t1_name) == (99.0, "LO A L")


def test_the_entry_limit_is_the_reclaim_gaps_near_edge_or_middle():
    row = purges(purge_day()).iloc[0]

    # The newest bearish gap up to the decision + 2 bars: 04:14's high 100.0 under 04:12's low.
    assert (row.limit_edge, row.limit_ce) == (100.0, pytest.approx(100.3))
    assert row.gap_ts == ny(DAY, "04:15")


def test_the_entry_limit_is_none_without_a_gap():
    bars = purge_day()
    put(bars, DAY, "04:13", high=101.1)
    put(bars, DAY, "04:14", high=100.7)

    row = purges(bars).iloc[0]

    assert pd.isna(row.limit_edge) and pd.isna(row.limit_ce) and row.gap_ts == -1


def test_the_phase_is_the_30m_third_of_the_cycle_holding_the_extreme():
    early = purges(purge_day("04:10")).iloc[0]
    middle = purges(purge_day("04:40")).iloc[0]

    assert (early.phase, early.macro) == ("A", True)  # 04:11: LO M's first third, xx:45-xx:15
    assert (middle.phase, middle.macro) == ("M", False)  # 04:41


def test_select_filters_smt_phase_and_order_flow():
    setups = pd.DataFrame({
        "setup": ["purge", "purge", "purge", "sweep"], "dir": [-1, 1, -1, -1],
        "smt": ["30m+", "any", "", "30m+"], "phase": ["A", "D", "M", "A"], "flow": [-1, 0, 1, -1],
    })  # fmt: skip

    assert len(select(setups, "purge", "none", "any", False)) == 3
    assert select(setups, "purge", "30m+", "any", False).index.tolist() == [0]
    assert select(setups, "purge", "any", "any", False).index.tolist() == [0, 1]
    assert select(setups, "purge", "none", "AM", False).index.tolist() == [0, 2]
    assert select(setups, "purge", "none", "any", True).index.tolist() == [0]


def sweep_day() -> pd.DataFrame:
    """Asia's low 98.0 (Dec. 2 20:00) and high 103 (21:00, the longs' T1); London takes the low
    at 03:00."""
    bars = trading_days("2026-12-02", DAY)
    put(bars, "2026-12-02", "20:00", low=98.0)
    put(bars, "2026-12-02", "21:00", high=103.0)
    return bars


def sweeps(bars: pd.DataFrame, level: str, **cfg) -> pd.DataFrame:
    setups = find_matrix_setups(build_matrix_inputs(bars), MatrixCfg(**cfg))
    mine = setups["level"].str.split(" · ").map(lambda names: level in names)
    return setups[(setups["setup"] == "sweep") & mine].reset_index(drop=True)


def test_a_swept_level_stays_armed_until_a_close_back_inside():
    bars = sweep_day()
    put(bars, DAY, "03:00", open=99.0, high=99.0, low=97.8, close=97.9)
    for minute in range(1, 12):
        put(bars, DAY, f"03:{minute:02d}", open=97.9, high=97.95, low=97.85, close=97.9)
    put(bars, DAY, "03:12", open=97.9, high=98.4, low=97.9, close=98.3)

    row = sweeps(bars, "Asia L").iloc[0]

    assert (row.dir, row.sweep_ts, row.decision_ts) == (1, ny(DAY, "03:00"), ny(DAY, "03:13"))
    assert (row.extreme, row.depth, row.label) == (97.8, pytest.approx(0.2), "LO A")


def test_a_15m_close_beyond_kills_the_armed_level():
    bars = sweep_day()
    put(bars, DAY, "03:00", open=99.0, high=99.0, low=97.8, close=97.9)
    for minute in range(1, 16):  # the 03:00 15m candle closes at 97.9: purged at 03:15
        put(bars, DAY, f"03:{minute:02d}", open=97.9, high=97.95, low=97.85, close=97.9)
    put(bars, DAY, "03:16", open=97.9, high=98.4, low=97.9, close=98.3)

    assert sweeps(bars, "Asia L").empty


def test_the_session_end_disarms_a_sweep():
    bars = sweep_day()
    put(bars, DAY, "06:50", open=98.0, high=98.1, low=97.8, close=98.0)
    for minute in range(51, 60):  # closes at the level: neither back inside nor beyond
        put(bars, DAY, f"06:{minute:02d}", open=98.0, high=98.1, low=97.9, close=98.0)
    put(bars, DAY, "07:00", open=98.0, high=98.4, low=97.9, close=98.3)  # NY AM: too late

    assert sweeps(bars, "Asia L").empty


def test_a_level_fires_again_only_after_its_setup_is_invalidated():
    bars = sweep_day()
    put(bars, DAY, "03:00", open=99.0, high=99.0, low=97.8, close=97.9)
    put(bars, DAY, "03:01", open=97.9, high=98.4, low=97.9, close=98.3)  # setup 1
    put(bars, DAY, "03:05", open=98.3, high=98.3, low=97.85, close=97.9)  # inside the stop
    put(bars, DAY, "03:06", open=97.9, high=98.4, low=97.9, close=98.3)
    put(bars, DAY, "03:20", open=98.3, high=98.3, low=97.0, close=97.5)  # beyond the stop
    put(bars, DAY, "03:21", open=97.5, high=98.5, low=97.4, close=98.4)  # setup 2

    rows = sweeps(bars, "Asia L")

    assert rows["decision_ts"].tolist() == [ny(DAY, "03:02"), ny(DAY, "03:22")]
    assert rows["invalid_ts"].tolist() == [ny(DAY, "03:20"), -1]
    assert rows["extreme"].tolist() == [97.8, 97.0]


def test_an_invalidated_setup_leaves_a_failed_level_that_can_be_swept():
    bars = sweep_day()
    put(bars, DAY, "03:00", open=99.0, high=99.0, low=97.8, close=97.9)
    put(bars, DAY, "03:01", open=97.9, high=98.4, low=97.9, close=98.3)  # long, stop ~97.8
    put(bars, DAY, "03:20", open=98.3, high=98.3, low=97.0, close=97.5)  # invalidated: 97.0
    put(bars, DAY, "03:21", open=97.5, high=97.6, low=97.4, close=97.5)
    put(bars, DAY, "03:23", open=97.5, high=97.6, low=96.9, close=97.2)  # below 97.0, back above

    row = sweeps(bars, "Failed L").iloc[0]

    assert (row.dir, row.sweep_ts, row.decision_ts) == (1, ny(DAY, "03:23"), ny(DAY, "03:24"))
    assert (row.extreme, row.level_smt) == (96.9, False)


def test_equal_levels_make_one_setup_with_merged_names():
    bars = trading_days("2026-12-02", DAY)
    put(bars, DAY, "06:00", low=99.0)  # LO D's low is London's low
    put(bars, DAY, "07:30", open=99.5, high=99.5, low=98.9, close=99.2)

    rows = sweeps(bars, "LO D L")

    assert len(rows) == 1 and rows["sweep_ts"].iat[0] == ny(DAY, "07:30")
    assert rows["level"].iat[0].split(" · ")[:2] == ["London L", "LO D L"]


def test_an_unfilled_sweep_reversal_is_spent_even_after_a_breach():
    bars = sweep_day()
    put(bars, DAY, "03:00", open=99.0, high=99.0, low=97.8, close=97.9)
    put(bars, DAY, "03:01", open=97.9, high=98.4, low=97.9, close=98.3)  # setup, no gap after it
    put(bars, DAY, "03:02", open=98.3, high=98.4, low=98.2, close=98.3)
    put(bars, DAY, "03:03", open=98.3, high=98.4, low=98.3, close=98.3)
    put(bars, DAY, "03:20", open=98.3, high=98.3, low=97.0, close=97.5)  # beyond the stop
    put(bars, DAY, "03:21", open=97.5, high=98.5, low=97.4, close=98.4)
    put(bars, DAY, "03:23", open=98.4, high=98.4, low=96.9, close=97.2)

    rows = sweeps(bars, "Asia L")

    # Never filled: no invalidation, no re-arm (unlike Purge & Revert), no failed level.
    assert rows["decision_ts"].tolist() == [ny(DAY, "03:02")]
    assert rows["invalid_ts"].tolist() == [-1]
    assert sweeps(bars, "Failed L").empty


def test_a_deeper_sweep_replaces_the_armed_level():
    bars = sweep_day()
    put(bars, DAY, "02:40", low=99.0)  # LO A L
    put(bars, DAY, "04:10", open=99.5, high=99.5, low=98.9, close=98.95)  # takes LO A L
    put(bars, DAY, "04:11", open=98.95, high=99.0, low=97.9, close=97.95)  # and Asia L 98
    put(bars, DAY, "04:12", open=97.95, high=98.6, low=97.95, close=98.5)  # back above 98 only

    setups = find_matrix_setups(build_matrix_inputs(bars))
    longs = setups[(setups["setup"] == "sweep") & (setups["dir"] > 0)
                   & (setups["sweep_ts"] >= ny(DAY, "04:10"))]  # fmt: skip

    assert len(longs) == 1  # no second setup when 04:13 closes back above LO A L's 99
    assert "Asia L" in longs["level"].iat[0].split(" · ")
    assert longs["decision_ts"].iat[0] == ny(DAY, "04:13")


def test_a_wick_through_the_purged_level_is_no_reclaim():
    bars = purge_day()
    put(bars, DAY, "04:10", open=100.0, high=101.5, low=99.9, close=100.9)  # back inside at once
    put(bars, DAY, "04:11", open=100.9, high=101.8, low=100.7, close=100.95)  # a wick again

    first = purges(bars).iloc[0]
    reclaim = purges(bars, confirm="reclaim")

    assert first.decision_ts == ny(DAY, "04:15")  # no close above 101 yet: the MSS decides
    assert reclaim.empty


def test_a_missed_purge_re_arms_when_price_breaks_its_stop():
    bars = purge_day()
    put(bars, DAY, "04:13", high=101.1)  # no gap: the 04:12 setup is missed
    put(bars, DAY, "04:14", high=100.7)
    put(bars, DAY, "04:20", open=100.0, high=103.0, low=100.0, close=102.5)  # beyond its stop
    put(bars, DAY, "04:21", open=102.5, high=102.6, low=100.5, close=100.7)

    rows = purges(bars)

    assert rows["decision_ts"].tolist() == [ny(DAY, "04:13"), ny(DAY, "04:22")]
    assert rows["invalid_ts"].tolist() == [-1, -1]  # never filled: not invalidated
    assert sweeps(bars, "Failed H").empty  # and no failed level


def test_the_entry_window_starts_at_the_decision_when_the_gap_came_first():
    bars = purge_day()
    put(bars, DAY, "04:14", open=99.9, high=100.0, low=99.3, close=99.7)  # no MSS yet
    put(bars, DAY, "04:20", open=99.7, high=99.9, low=99.4, close=99.5)  # MSS: decided 04:21
    for minute in range(21, 46):  # under the 04:14 gap's edge 100.0 for 25 minutes
        put(bars, DAY, f"04:{minute:02d}", open=99.8, high=99.9, low=99.6, close=99.8)
    put(bars, DAY, "04:46", open=99.8, high=100.1, low=99.7, close=100.0)  # filled
    put(bars, DAY, "04:50", open=100.0, high=103.0, low=100.0, close=102.5)  # stopped

    row = purges(bars, confirm="mss").iloc[0]

    assert (row.decision_ts, row.gap_ts) == (ny(DAY, "04:21"), ny(DAY, "04:15"))
    assert row.invalid_ts == ny(DAY, "04:50")  # the 30 minutes ran from 04:21, not 04:15


def test_equal_target_prices_merge_their_names():
    bars = purge_day()
    put(bars, "2026-12-02", "20:00", low=99.0)  # Asia L at LO A L's price

    row = purges(bars).iloc[0]

    assert (row.t1, row.t1_name) == (99.0, "Asia L · LO A L")


def test_on_5m_bars_the_purge_day_decides_at_the_5m_close():
    bars = to_bars(purge_day(), 300)  # the 04:10 bar: h 101.8, l 99.3, c 99.4 under the swing low 99.6

    setups = find_matrix_setups(build_matrix_inputs(bars, tf_s=300))

    row = setups[setups["setup"] == "purge"].iloc[0]
    assert (row.sweep_ts, row.decision_ts, row.label) == (ny(DAY, "04:10"), ny(DAY, "04:15"), "LO M")
    assert row.gap_ts == -1 or row.gap_ts % 300 == 0


def test_build_matrix_inputs_refuses_an_hour():
    with pytest.raises(ValueError, match="divides 30 minutes"):
        build_matrix_inputs(trading_days(DAY), tf_s=3600)
