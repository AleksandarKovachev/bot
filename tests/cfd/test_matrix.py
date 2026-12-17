from datetime import datetime, timedelta

import pandas as pd
import pytest

from fixtures.ny_bars import ny, put, trading_days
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
