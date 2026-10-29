import dataclasses

import pandas.testing as pdt
from fixtures.synthetic_cache import ASSET, DURATION, build_synthetic_cache

from po3bt.data.store import data_stamp, save_trades, trades_frame
from po3bt.sim import backtest
from po3bt.sim.backtest import run_backtest
from po3bt.sim.memo import SeriesMemo


def test_get_computes_once_per_key():
    memo = SeriesMemo()
    calls = []

    def compute():
        calls.append(1)
        return "value"

    assert memo.get(("a",), compute) == "value"
    assert memo.get(("a",), compute) == "value"
    assert len(calls) == 1


def test_get_evicts_the_least_recently_used_entry_at_max_entries():
    memo = SeriesMemo(max_entries=2)
    memo.get(("a",), lambda: 1)
    memo.get(("b",), lambda: 2)
    memo.get(("a",), lambda: 99)  # touches a, so b is the oldest
    memo.get(("c",), lambda: 3)

    recomputed = []
    memo.get(("a",), lambda: recomputed.append("a") or 1)
    memo.get(("b",), lambda: recomputed.append("b") or 2)

    assert recomputed == ["b"]


def _assert_same(a, b):
    pdt.assert_frame_equal(a.bets, b.bets)
    assert a.counts == b.counts


def test_run_backtest_with_a_memo_equals_without_for_mid_smt_and_confluence(tmp_path):
    base = build_synthetic_cache(tmp_path, correlates=True)

    for signal in ("mid", "smt", "confluence"):
        s = dataclasses.replace(base, signal=signal)
        memo = SeriesMemo()

        plain = run_backtest(s, tmp_path)
        first = run_backtest(s, tmp_path, memo)
        again = run_backtest(s, tmp_path, memo)

        _assert_same(plain, first)
        _assert_same(plain, again)


def test_smt_series_is_computed_once_for_configs_sharing_tf_cycles_and_tol(tmp_path, monkeypatch):
    base = dataclasses.replace(build_synthetic_cache(tmp_path, correlates=True), signal="smt")
    other = dataclasses.replace(base, smt=dataclasses.replace(base.smt, state="on_chart"))
    assert other.smt != base.smt
    calls = []
    real = backtest.smt_series

    def spy(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(backtest, "smt_series", spy)
    memo = SeriesMemo()

    run_backtest(base, tmp_path, memo)
    run_backtest(other, tmp_path, memo)

    assert len(calls) == len(base.smt_tfs)


def test_data_stamp_changes_when_a_trades_file_is_written(tmp_path):
    build_synthetic_cache(tmp_path)
    before = data_stamp(tmp_path, ASSET, DURATION)

    save_trades(tmp_path, ASSET, DURATION, trades_frame([("x", 1, 1, "BUY", 0.5, 1.0)]))
    after = data_stamp(tmp_path, ASSET, DURATION)

    assert len(before) == 4
    assert before != after
    assert after[2] > 0


def test_data_stamp_is_zero_for_missing_files(tmp_path):
    assert data_stamp(tmp_path, ASSET, DURATION) == (0, 0, 0, 0)


