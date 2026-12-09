import math

import numpy as np
import pandas as pd
import pytest

from po3bt.cfd.setup import (
    INPUT_COLUMNS,
    SETUP_COLUMNS,
    SetupCfg,
    build_inputs,
    find_setups,
    last_swings,
    manage_trade,
    order_flow,
)

BASE = 1_800_000_000 // 86_400 * 86_400
NO_COST = SetupCfg()


def minutes(rows, start=BASE):
    # 1m candles from (open, high, low, close) tuples.
    return pd.DataFrame({
        "ts": [start + 60 * i for i in range(len(rows))],
        "open": [r[0] for r in rows], "high": [r[1] for r in rows],
        "low": [r[2] for r in rows], "close": [r[3] for r in rows],
    })  # fmt: skip


def test_last_swings_are_known_n_bars_after_they_print():
    low = np.array([5.0, 4.0, 3.0, 4.0, 5.0, 2.5, 4.0])
    high = low + 1.0

    swing_high, swing_low = last_swings(high, low, 1)

    assert np.isnan(swing_low[:3]).all()
    assert swing_low[3:6].tolist() == [3.0, 3.0, 3.0]  # bar 2's low, confirmed by bar 3
    assert swing_low[6] == 2.5
    assert np.isnan(swing_high[4]) and swing_high[5] == 6.0  # bar 4's high, confirmed by bar 5


def test_order_flow_reads_the_last_two_completed_cycles():
    cycle_ts = np.array([0, 0, 1, 1, 2, -1, 3, 4])
    pch = np.array([np.nan, np.nan, 10.0, 10.0, 9.0, np.nan, 8.0, 9.0])
    pcl = np.array([np.nan, np.nan, 5.0, 5.0, 4.0, np.nan, 3.0, 3.5])

    flow = order_flow(cycle_ts, pch, pcl)

    # 10/5 then 9/4: lower high, lower low; the gap (-1) keeps it; 8/3 then 9/3.5 is higher.
    assert flow.tolist() == [0, 0, 0, 0, -1, -1, -1, 1]


def test_a_market_short_takes_half_at_t1_and_the_rest_at_t2():
    candles = minutes([(100.0, 100.5, 99.0, 99.5), (99.5, 99.6, 95.8, 96.0),
                       (96.0, 96.5, 93.9, 94.0)])  # fmt: skip

    trade = manage_trade(-1, BASE, None, 102.0, 96.0, 94.0, candles, NO_COST)

    assert (trade["status"], trade["entry"], trade["risk"]) == ("filled", 100.0, 2.0)
    assert trade["exit_reason"] == "t2" and trade["exit_ts"] == BASE + 180
    assert trade["r"] == pytest.approx(0.5 * 4 / 2 + 0.5 * 6 / 2)


def test_after_t1_the_rest_is_stopped_at_the_entry():
    candles = minutes([(100.0, 100.5, 99.0, 99.5), (99.5, 99.6, 95.8, 96.0),
                       (96.0, 100.2, 95.9, 100.0)])  # fmt: skip

    trade = manage_trade(-1, BASE, None, 102.0, 96.0, 94.0, candles, NO_COST)

    assert trade["exit_reason"] == "be" and trade["r"] == pytest.approx(1.0)


def test_a_minute_that_reaches_the_stop_and_t1_is_the_stop():
    candles = minutes([(100.0, 102.5, 95.0, 99.0)])

    trade = manage_trade(-1, BASE, None, 102.0, 96.0, 94.0, candles, NO_COST)

    assert trade["exit_reason"] == "stop" and trade["r"] == pytest.approx(-1.0)


def test_a_limit_at_the_ce_fills_when_price_trades_back_to_it():
    candles = minutes([(100.0, 100.5, 99.5, 100.0), (100.0, 101.2, 99.8, 100.5),
                       (100.5, 100.6, 95.5, 96.0)])  # fmt: skip

    trade = manage_trade(-1, BASE, 101.0, 102.0, 96.0, math.nan, candles, NO_COST)

    assert (trade["entry_kind"], trade["entry"], trade["start_ts"]) == ("ce", 101.0, BASE + 60)
    assert trade["exit_reason"] == "t1" and trade["exit_ts"] == BASE + 180
    assert trade["r"] == pytest.approx(5.0)  # no T2: all of it at T1


def test_a_limit_is_missed_when_t1_trades_first_or_the_window_ends():
    ran = minutes([(100.0, 101.5, 95.5, 98.0)])  # reaches the limit and T1: T1 counts first
    late = minutes([(100.0, 100.5, 99.5, 100.0)] * 3 + [(100.0, 101.2, 99.8, 100.5)] * 2)
    short_window = SetupCfg(entry_window_s=120)

    first = manage_trade(-1, BASE, 101.0, 102.0, 96.0, math.nan, ran, NO_COST)
    never = manage_trade(-1, BASE, 101.0, 102.0, 96.0, math.nan, late, short_window)
    filled = manage_trade(-1, BASE, 101.0, 102.0, 96.0, math.nan, late, NO_COST)

    assert (first["status"], first["reason"]) == ("missed", "target_ran")
    assert (never["status"], never["reason"]) == ("missed", "no_fill")
    assert (filled["status"], filled["start_ts"]) == ("filled", BASE + 180)


def test_r_is_measured_on_the_planned_risk_when_the_fill_gaps_past_the_limit():
    candles = minutes([(100.0, 100.5, 99.5, 100.0), (101.8, 101.9, 101.0, 101.2),
                       (101.2, 101.3, 95.5, 96.0)])  # fmt: skip

    trade = manage_trade(-1, BASE, 101.0, 102.0, 96.0, math.nan, candles, NO_COST)

    assert (trade["entry"], trade["risk"]) == (101.8, 1.0)
    assert trade["r"] == pytest.approx(5.8)  # not 5.8 / 0.2


def test_a_minute_opening_beyond_the_stop_exits_at_its_open():
    candles = minutes([(100.0, 100.5, 99.0, 99.5), (103.0, 103.5, 102.5, 103.2)])

    trade = manage_trade(-1, BASE, None, 102.0, 96.0, math.nan, candles, NO_COST)

    assert trade["exit_reason"] == "stop" and trade["r"] == pytest.approx(-1.5)


def test_one_minute_through_t1_and_t2_takes_both():
    candles = minutes([(100.0, 100.5, 99.0, 99.5), (99.5, 99.6, 93.5, 94.0),
                       (94.0, 100.5, 93.8, 100.2)])  # fmt: skip

    trade = manage_trade(-1, BASE, None, 102.0, 96.0, 94.0, candles, NO_COST)

    assert trade["exit_reason"] == "t2" and trade["exit_ts"] == BASE + 120
    assert trade["r"] == pytest.approx(2.5)


def test_costly_or_inverted_trades_are_skipped_and_the_time_stop_exits_at_the_close():
    flat = minutes([(100.0, 100.5, 99.5, 100.2)] * 5)

    costly = manage_trade(-1, BASE, None, 101.0, 96.0, math.nan, flat, SetupCfg(cost=0.3))
    gone = manage_trade(-1, BASE, None, 102.0, 100.5, math.nan, flat, NO_COST)
    timed = manage_trade(-1, BASE, None, 102.0, 96.0, math.nan, flat, SetupCfg(max_hold_s=120))

    assert (costly["status"], costly["reason"]) == ("skipped", "small_risk")
    assert (gone["status"], gone["reason"]) == ("skipped", "target_gone")
    assert timed["exit_reason"] == "time" and timed["r"] == pytest.approx(-0.2 / 2)


T5 = 300
CYCLE = BASE + 9 * 3600  # one LO M cycle; the bars are 5m


def bars(overrides, n=6, label="LO M", cycle=CYCLE):
    """Inputs of one short scenario: bar 1 takes pch 110 in premium with bearish order flow."""
    rows = []
    for i in range(n):
        ts = cycle + T5 * i
        rows.append({
            "ts": ts, "close_ts": ts + T5, "high": 109.0, "low": 108.0, "close": 108.5,
            "label": label, "cycle_ts": cycle, "pch": 110.0, "pcl": 100.0,
            "pch_taken_ts": -1 if i < 1 else cycle + T5, "pcl_taken_ts": -1, "eq": 105.0,
            "midnight_open": 104.0, "flow": -1, "smt_dir": 0, "smt_cycles": "",
            "csd_long": False, "csd_short": False, "swing_high": math.nan, "swing_low": 107.0,
            "untaken_highs": (), "untaken_lows": (101.0, 98.0, 95.0),
        })  # fmt: skip
    for i, values in overrides.items():
        rows[i].update(values)
    return pd.DataFrame(rows, columns=list(INPUT_COLUMNS))


PURGE = {"high": 111.0, "close": 109.5}
DOWN = [(106.4, 106.5, 104.0, 104.2), (104.2, 104.3, 99.9, 100.1), (100.1, 100.2, 97.9, 98.0)]


def test_purge_smt_and_mss_make_a_short_with_t1_and_t2():
    inputs = bars({1: PURGE, 2: {"high": 111.5, "smt_dir": -1, "smt_cycles": "90M"},
                   3: {"close": 106.5, "low": 106.2}})  # fmt: skip
    candles = minutes(DOWN, start=CYCLE + 4 * T5)

    result = find_setups(inputs, None, candles, SetupCfg(entry="market"))

    row = result.setups.iloc[0]
    assert (row.status, row.confirm, row.smt_cycles) == ("filled", "mss", "90M")
    assert (row.purge_ts, row.smt_ts, row.level) == (CYCLE + T5, CYCLE + 2 * T5, 110.0)
    assert (row.stop, row.t1, row.t2) == (111.5, 100.0, 98.0)
    assert row.entry == 106.4 and row.exit_reason == "t2"
    assert row.r == pytest.approx((0.5 * 6.4 + 0.5 * 8.4) / 5.1)
    assert result.funnel == {"purges": 1, "armed": 1, "smt": 1, "confirmed": 1, "filled": 1}


def test_the_confirmation_must_come_with_or_after_the_smt():
    smt_and_csd = {"smt_dir": -1, "smt_cycles": "30M", "close": 106.8, "csd_short": True}
    inputs = bars({1: PURGE, 2: {"close": 106.5}, 4: smt_and_csd})
    candles = minutes(DOWN, start=CYCLE + 5 * T5)

    row = find_setups(inputs, None, candles, SetupCfg(entry="market")).setups.iloc[0]

    assert (row.confirm_ts, row.confirm) == (CYCLE + 4 * T5, "csd")  # the MSS on bar 2 was early


def next_cycle(overrides):
    # Three bars of the following cycle (LO D) without a purge of their own.
    later = bars(overrides, n=3, label="LO D", cycle=CYCLE + 5400)
    return later.assign(pch_taken_ts=-1)


def test_a_cycle_that_ends_first_drops_the_setup_by_its_stage():
    confirms_late = {1: {"smt_dir": -1, "smt_cycles": "90M", "close": 106.0}}
    no_smt = pd.concat([bars({1: PURGE}, n=3), next_cycle(confirms_late)], ignore_index=True)
    no_confirm = pd.concat([bars({1: PURGE, 2: {"smt_dir": -1}}, n=3),
                            next_cycle({1: {"close": 106.0}})], ignore_index=True)  # fmt: skip
    pending = bars({1: PURGE})

    rows = [find_setups(x, None, minutes([]), NO_COST).setups
            for x in (no_smt, no_confirm, pending)]  # fmt: skip

    # The next cycle's SMT and MSS do not revive the dropped setup.
    assert [len(s) for s in rows] == [1, 1, 1]
    assert [(s.iloc[0].status, s.iloc[0].reason) for s in rows] == [
        ("dropped", "no_smt"), ("dropped", "no_confirm"), ("dropped", "data_end")]


def test_the_mss_swing_is_the_one_confirmed_before_the_purge_bar():
    inputs = bars({1: {**PURGE, "swing_low": 108.7},  # a swing the purge bar itself confirms
                   2: {"smt_dir": -1, "smt_cycles": "90M", "close": 108.5, "swing_low": 108.7},
                   3: {"close": 106.5, "swing_low": 108.7}})  # fmt: skip
    candles = minutes(DOWN, start=CYCLE + 4 * T5)

    row = find_setups(inputs, None, candles, SetupCfg(entry="market")).setups.iloc[0]

    assert row.confirm_ts == CYCLE + 3 * T5  # 108.5 is below 108.7 but not below 107


def test_context_filters_and_cycles_outside_the_labels():
    discount = bars({1: {**PURGE, "close": 103.0}})  # a short below the 00:00 open and the EQ
    below_eq = bars({1: {**PURGE, "close": 104.5}})  # above the 00:00 open (104), below the EQ
    bullish_flow = bars({1: PURGE}).assign(flow=1)
    a_cycle = bars({1: PURGE}, label="LO A")

    rows = [find_setups(x, None, minutes([]), NO_COST).setups
            for x in (discount, below_eq, bullish_flow)]  # fmt: skip
    off = find_setups(bullish_flow, None, minutes([]), SetupCfg(order_flow=False)).setups
    skipped = find_setups(a_cycle, None, minutes([]), NO_COST).setups

    assert [(s.iloc[0].status, s.iloc[0].reason) for s in rows] == [
        ("filtered", "premium"), ("filtered", "premium"), ("filtered", "order_flow")]
    assert off.iloc[0].status == "dropped"  # armed: the order flow is not checked
    assert skipped.empty


def test_the_ce_of_the_newest_open_fvg_of_the_leg_is_the_limit():
    inputs = bars({1: PURGE, 2: {"high": 111.5, "smt_dir": -1, "smt_cycles": "90M"},
                   3: {"close": 106.5}})  # fmt: skip
    gaps = pd.DataFrame({
        "kind": ["fvg", "fvg", "fvg", "fvg"], "direction": ["bear", "bear", "bear", "bull"],
        "formed_ts": [CYCLE, CYCLE + 2 * T5, CYCLE + 3 * T5, CYCLE + 3 * T5],
        "end_ts": [None, None, CYCLE + 3 * T5, None], "ce": [109.9, 108.0, 107.5, 106.0],
    })  # fmt: skip
    candles = minutes([(106.4, 107.0, 106.0, 106.9), (106.9, 108.2, 106.5, 107.0),
                       *DOWN[1:]], start=CYCLE + 4 * T5)  # fmt: skip

    row = find_setups(inputs, gaps, candles, NO_COST).setups.iloc[0]

    # Bar 0's gap is before the purge, bar 3's closed on the confirmation bar: 108.0 is the CE.
    assert (row.entry_kind, row.entry, row.start_ts) == ("ce", 108.0, CYCLE + 4 * T5 + 60)


def test_an_fvg_from_before_the_purge_is_not_the_leg_and_the_entry_is_at_market():
    inputs = bars({1: PURGE, 2: {"high": 111.5, "smt_dir": -1, "smt_cycles": "90M"},
                   3: {"close": 106.5}})  # fmt: skip
    old_gap = pd.DataFrame({"kind": ["fvg"], "direction": ["bear"], "formed_ts": [CYCLE],
                            "end_ts": [None], "ce": [109.9]})  # fmt: skip
    candles = minutes(DOWN, start=CYCLE + 4 * T5)

    row = find_setups(inputs, old_gap, candles, NO_COST).setups.iloc[0]

    assert (row.entry_kind, row.entry) == ("market", 106.4)


def test_build_inputs_needs_a_chart_the_90m_smt_runs_on(market_1m):
    chart, corr = market_1m

    with pytest.raises(ValueError, match="30m"):
        build_inputs(chart, [corr], "1h", "metal", 0.001)


def test_build_inputs_and_find_setups_on_a_synthetic_market(market_1m):
    chart, corr = market_1m
    loose = SetupCfg(premium=False, order_flow=False, cost=0.05)

    inputs, gaps = build_inputs(chart, [corr], "5m", "metal", 0.001)
    result = find_setups(inputs, gaps, chart, loose)

    assert list(inputs.columns) == list(INPUT_COLUMNS) and len(inputs) == len(chart) // 5
    assert list(result.setups.columns) == list(SETUP_COLUMNS)
    f = result.funnel
    assert f["purges"] >= f["armed"] >= f["smt"] >= f["confirmed"] >= f["filled"] > 0
    assert set(result.setups["label"]) <= {"LO M", "LO D", "AM M", "AM D"}
    filled = result.setups[result.setups["status"] == "filled"]
    assert np.isfinite(filled["r"]).all() and (filled["risk"] > 0).all()
    assert (filled["dir"] * (filled["t1"] - filled["entry"]) > 0).all()
    assert (filled["start_ts"] >= filled["confirm_ts"] + 300).all()  # after the 5m bar closed
