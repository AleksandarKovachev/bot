import math

import numpy as np
import pytest

from po3bt.cfd.research import Strategy, baseline_signals, benjamini_hochberg, research, signals
from po3bt.cfd.sim import TradeCfg
from po3bt.signals.smt_signal import SmtCfg

CYCLES = frozenset({"30M", "90M", "AM/PM", "SESS", "D"})


def strategy(**over):
    return Strategy(**{"tfs": ("5m",), "smt": SmtCfg(cycles=CYCLES, state="new"), **over})


def test_signals_put_the_stop_beyond_the_smt_extreme(market):
    chart, frames = market

    sig = signals(strategy(), frames)

    assert len(sig) > 20
    assert set(sig["dir"]) == {-1, 1}
    close = frames["5m"].bars.set_index("close_ts")["close"]
    at_decision = close.loc[sig["decision_ts"]].to_numpy()
    # A bearish SMT's extreme is the window's high, at or above the close it is read at.
    assert (sig.loc[sig["dir"] < 0, "extreme"].to_numpy() >= at_decision[sig["dir"] < 0]).all()
    assert (sig.loc[sig["dir"] > 0, "extreme"].to_numpy() <= at_decision[sig["dir"] > 0]).all()


def test_all_and_bias_only_remove_signals(market):
    _, frames = market
    any_ = signals(strategy(tfs=("5m", "15m")), frames)
    all_ = signals(strategy(tfs=("5m", "15m"), rule="all"), frames)
    biased = signals(strategy(bias_tf="1h"), frames)
    plain = signals(strategy(), frames)

    assert set(all_["decision_ts"]) <= set(any_["decision_ts"])
    assert (all_["tfs"] == "5m+15m").all()
    assert set(biased["decision_ts"]) < set(plain["decision_ts"])
    merged = biased.merge(plain, on="decision_ts", suffixes=("_b", "_p"))
    assert (merged["dir_b"] == merged["dir_p"]).all()


def test_baseline_keeps_the_decisions_and_the_risk(market):
    chart, frames = market
    sig = signals(strategy(), frames)

    base = baseline_signals(sig, chart)

    assert (base["decision_ts"] == sig["decision_ts"]).all()
    i = np.searchsorted(chart["ts"].to_numpy(), sig["decision_ts"].to_numpy())
    entry = chart["open"].to_numpy()[i]
    np.testing.assert_allclose(np.abs(entry - base["extreme"]), np.abs(entry - sig["extreme"]))
    assert set(base["dir"]) == {-1, 1}


def test_research_keeps_the_holdout_out_of_every_choice(market):
    chart, frames = market
    grid = [strategy(trade=TradeCfg(target_r=r)) for r in (1.0, 2.0)] + [strategy(tfs=("15m",))]

    report = research(grid, frames, chart, holdout_weeks=2)

    lo, hi = report.holdout_span
    assert hi - lo == 2 * 7 * 86_400
    # 4 weekly folds before the holdout; the walk-forward picks from the 3rd fold on.
    assert len(report.walk_forward) == 4 - 2
    assert (report.oos_trades["start_ts"] < lo).all()
    assert report.oos_trades["start_ts"].min() >= report.walk_forward["lo"].min()
    assert list(report.candidates.columns[:2]) == ["strategy", "n"]
    assert report.candidates["p_holm"].ge(report.candidates["p_value"]).all()
    assert report.final_pick in set(report.candidates["strategy"])
    assert report.holdout["n"] >= 0 and report.baseline["n"] > 0


def test_research_needs_three_folds_before_the_holdout(market):
    chart, frames = market

    with pytest.raises(ValueError, match="folds"):
        research([strategy()], frames, chart, holdout_weeks=4)


def test_benjamini_hochberg():
    adjusted = benjamini_hochberg([0.01, 0.04, 0.03, math.nan, 0.5])

    # Sorted 0.01, 0.03, 0.04, 0.5 of m = 4: 0.04, then min(0.06, 0.0533), 0.0533, 0.5.
    assert adjusted[:3] == pytest.approx([0.04, 0.04 * 4 / 3, 0.04 * 4 / 3])
    assert math.isnan(adjusted[3]) and adjusted[4] == pytest.approx(0.5)


def test_baseline_mirrors_a_level_target_at_the_same_distance(market):
    chart, frames = market
    sig = signals(strategy(), frames)
    i = np.searchsorted(chart["ts"].to_numpy(), sig["decision_ts"].to_numpy())
    entry = chart["open"].to_numpy()[i]
    sig = sig.assign(target=entry + 3.0 * sig["dir"])

    base = baseline_signals(sig, chart)

    np.testing.assert_allclose(base["target"] - entry, 3.0 * base["dir"])
