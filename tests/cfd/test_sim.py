import math

import pandas as pd
import pytest

from po3bt.cfd.metrics import breakdown, summary
from po3bt.cfd.sim import TradeCfg, simulate

BASE = 1_800_000_000 // 86_400 * 86_400


def minutes(rows, start=BASE):
    # 1m candles from (open, high, low, close) tuples.
    return pd.DataFrame({
        "ts": [start + 60 * i for i in range(len(rows))],
        "open": [r[0] for r in rows], "high": [r[1] for r in rows],
        "low": [r[2] for r in rows], "close": [r[3] for r in rows],
    })  # fmt: skip


def signal(ts, direction, extreme, dr_low=90.0, dr_range=30.0):
    return pd.DataFrame([{"decision_ts": ts, "dir": direction, "extreme": extreme,
                          "dr_low": dr_low, "dr_range": dr_range, "tfs": "5m",
                          "cycles": "5m:D"}])  # fmt: skip


FLAT = (100.0, 100.0, 100.0, 100.0)


def test_short_hits_its_2r_target():
    candles = minutes([FLAT, (100.0, 100.5, 97.0, 97.5), (97.5, 97.6, 95.5, 96.0)])

    result = simulate(signal(BASE, -1, 102.0), candles, TradeCfg(target_r=2.0))

    trade = result.trades.iloc[0]
    assert (trade.entry, trade.stop, trade.target, trade.exit) == (100.0, 102.0, 96.0, 96.0)
    assert trade.exit_reason == "target" and trade.r == pytest.approx(2.0)
    assert trade.exit_ts == BASE + 180


def test_a_minute_that_reaches_both_counts_as_the_stop():
    candles = minutes([(100.0, 103.0, 95.0, 99.0)])

    trade = simulate(signal(BASE, -1, 102.0), candles, TradeCfg()).trades.iloc[0]

    assert trade.exit_reason == "stop" and trade.r == pytest.approx(-1.0)


def test_cost_is_charged_in_r_and_the_time_stop_exits_at_the_close():
    candles = minutes([FLAT, (100.0, 100.0, 99.0, 99.0), (99.0, 99.5, 98.5, 99.0)])
    cfg = TradeCfg(max_hold_s=120, cost=0.2)

    trade = simulate(signal(BASE, 1, 98.0), candles, cfg).trades.iloc[0]

    assert trade.exit_reason == "time" and trade.exit == 99.0
    assert trade.r == pytest.approx((-1.0 - 0.2) / 2.0)


@pytest.mark.parametrize("target, expected", [("eq", 105.0), ("dr", 120.0)])
def test_dealing_range_targets(target, expected):
    candles = minutes([FLAT, (100.0, 121.0, 100.0, 120.0)])

    trade = simulate(signal(BASE, 1, 95.0), candles, TradeCfg(target=target)).trades.iloc[0]

    assert trade.target == expected and trade.exit_reason == "target"


def test_skips_are_counted():
    candles = minutes([FLAT] * 10)
    sigs = pd.concat([
        signal(BASE, 1, 99.0),  # trades until the 4h hold ends with the data
        signal(BASE + 60, 1, 99.0),  # still in that trade
    ], ignore_index=True)  # fmt: skip

    result = simulate(sigs, candles, TradeCfg())
    later = simulate(signal(BASE + 7200, 1, 99.0), candles, TradeCfg())
    wrong_side = simulate(signal(BASE, 1, 101.0), candles, TradeCfg())
    small = simulate(signal(BASE, 1, 99.9), candles, TradeCfg(min_risk=0.5))
    costly = simulate(signal(BASE, 1, 99.0), candles, TradeCfg(cost=0.3))  # 0.3 of a 1.0 risk
    eq_signal = signal(BASE, 1, 99.0, dr_low=80.0, dr_range=30.0)
    eq_behind = simulate(eq_signal, candles, TradeCfg(target="eq"))

    assert len(result.trades) == 1 and result.skipped["in_trade"] == 1
    assert result.trades.iloc[0].exit_reason == "end"
    assert later.skipped["no_candle"] == 1
    assert wrong_side.skipped["bad_stop"] == 1
    assert small.skipped["small_risk"] == 1
    assert costly.skipped["small_risk"] == 1 and costly.trades.empty
    assert eq_behind.skipped["bad_target"] == 1


def test_trade_cfg_validates():
    with pytest.raises(ValueError, match="target"):
        TradeCfg(target="moon")
    with pytest.raises(ValueError, match="target_r"):
        TradeCfg(target_r=0)
    with pytest.raises(ValueError, match="max_cost_r"):
        TradeCfg(max_cost_r=0)


def test_summary_in_r():
    trades = pd.DataFrame({"start_ts": [BASE, BASE + 60, BASE + 86_400, BASE + 86_460],
                           "r": [2.0, -1.0, -1.0, 2.0]})  # fmt: skip

    stats = summary(trades)

    assert stats["n"] == 4 and stats["wins"] == 2
    assert stats["avg_r"] == pytest.approx(0.5) and stats["total_r"] == pytest.approx(2.0)
    assert stats["profit_factor"] == pytest.approx(2.0)
    assert stats["max_drawdown_r"] == pytest.approx(2.0)  # 2 -> 1 -> 0
    assert stats["longest_losing_streak"] == 2
    assert 0 < stats["p_value"] < 1 and 0 <= stats["p_boot"] <= 1


def test_summary_of_no_trades():
    stats = summary(pd.DataFrame({"start_ts": [], "r": []}))

    assert stats["n"] == 0 and stats["total_r"] == 0.0 and math.isnan(stats["avg_r"])


def test_breakdown_by_a_column():
    trades = pd.DataFrame({"r": [2.0, -1.0, 1.0], "tfs": ["5m", "5m", "15m"]})

    table = breakdown(trades, "tfs").set_index("tfs")

    assert table.loc["5m", "n"] == 2 and table.loc["5m", "avg_r"] == pytest.approx(0.5)
    assert table.loc["15m", "win_rate"] == 1.0


def test_a_level_target_is_read_from_the_signal():
    candles = minutes([FLAT, (100.0, 104.5, 99.5, 104.0)])
    sig = signal(BASE, 1, 98.0).assign(target=104.0)

    trade = simulate(sig, candles, TradeCfg(target="level")).trades.iloc[0]
    missing = simulate(signal(BASE, 1, 98.0), candles, TradeCfg(target="level"))

    assert (trade.target, trade.exit, trade.exit_reason) == (104.0, 104.0, "target")
    assert missing.skipped["bad_target"] == 1  # no target column: nothing to trade toward
