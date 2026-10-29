import dataclasses

import numpy as np
import pandas as pd
import pandas.testing as pdt
import pytest
from fixtures.synthetic_cache import (
    ASSET,
    CORRELATE_LEVELS,
    CORRELATE_SYMBOLS,
    DURATION,
    MONTH_END_TS,
    MONTH_START_TS,
    build_synthetic_cache,
    one_minute_path,
    synthetic_market,
)

from po3bt.data.polymarket import window_starts
from po3bt.data.store import (
    data_stamp,
    markets_frame,
    prices_frame,
    save_markets,
    save_prices,
    save_trades,
    trades_frame,
)
from po3bt.search import runner
from po3bt.settings import BacktestSettings
from po3bt.signals.mid_reaction import MidReactionCfg
from po3bt.signals.smt_signal import SmtCfg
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

    assert before[2] == 0
    assert after[2] > 0
    assert after[:2] == before[:2]
    assert after[3] == before[3]


def test_data_stamp_is_zero_for_missing_files(tmp_path):
    assert data_stamp(tmp_path, ASSET, DURATION) == (0, 0, 0, 0)




def test_discard_drops_only_the_entries_the_predicate_matches():
    memo = SeriesMemo()
    memo.get(("x", "mid"), lambda: 1)
    memo.get(("x", "bars"), lambda: 2)

    memo.discard(lambda key: key[1] == "mid")

    recomputed = []
    memo.get(("x", "bars"), lambda: recomputed.append("bars") or 2)
    memo.get(("x", "mid"), lambda: recomputed.append("mid") or 1)
    assert recomputed == ["mid"]


START = MONTH_START_TS + 12 * 86400
SPAN = 6 * 3600


def walk(rng, level, step):
    ts = np.arange(MONTH_START_TS, MONTH_END_TS, 60)
    close = level + np.cumsum(rng.normal(0, step, len(ts)))
    open_ = np.concatenate(([close[0]], close[:-1]))
    wicks = np.abs(rng.normal(0, step / 2, (2, len(ts))))
    return pd.DataFrame(
        {
            "ts": ts,
            "open": open_,
            "high": np.maximum(open_, close) + wicks[0],
            "low": np.minimum(open_, close) - wicks[1],
            "close": close,
            "volume": 1.0,
        }
    )


@pytest.fixture(scope="module")
def walk_cache(tmp_path_factory):
    cache = tmp_path_factory.mktemp("walk")
    rng = np.random.default_rng(5)
    levels = {"BTCUSDT": 95_000.0, **dict(zip(CORRELATE_SYMBOLS, CORRELATE_LEVELS, strict=True))}
    for symbol, level in levels.items():
        path = one_minute_path(cache, symbol)
        path.parent.mkdir(parents=True, exist_ok=True)
        walk(rng, level, level / 3000).to_parquet(path, index=False)
    markets = [
        synthetic_market(t0, outcome=int(rng.integers(0, 2)))
        for t0 in window_starts(DURATION, START, START + SPAN)
    ]
    points = [(m.slug, m.start_ts - 30, 0.5) for m in markets]
    for asset in (ASSET, "eth"):  # eth reuses the btc windows, on its own candles
        save_markets(cache, asset, DURATION, markets_frame(markets))
        save_prices(cache, asset, DURATION, prices_frame(points))
    return cache


def walk_base(**overrides):
    return BacktestSettings(
        asset=ASSET,
        duration=DURATION,
        start_ts=START,
        end_ts=START + SPAN,
        fill="last_quote",
        smt=SmtCfg(cycles=frozenset({"3M", "10M"})),
        **overrides,
    )


def test_configs_differing_in_one_key_field_each_equal_their_plain_run_through_one_memo(
    walk_cache,
):
    base = walk_base()
    smt = dataclasses.replace(base, signal="smt")
    steps = [
        ("base", base),
        ("po3", dataclasses.replace(base, po3=40)),
        ("dr_width", dataclasses.replace(base, po3=40, dr_width="Narrower (÷3)")),
        (
            "mid cfg",
            dataclasses.replace(
                base, po3=40, dr_width="Narrower (÷3)", mid=MidReactionCfg(touch="band")
            ),
        ),
        ("tf", dataclasses.replace(base, tfs=("3m",))),
        ("warm-up start", dataclasses.replace(base, tfs=("3m",), vol_filter="low")),
        ("asset", dataclasses.replace(base, asset="eth")),
        ("intrabar", dataclasses.replace(base, mode="intrabar", max_minute=3)),
        ("baseline", dataclasses.replace(base, signal="baseline", baseline_n=2)),
        ("baseline warm-up", dataclasses.replace(base, signal="baseline", baseline_n=6)),
        ("smt", smt),
        ("smt cycles", dataclasses.replace(smt, smt=SmtCfg(cycles=frozenset({"10M", "30M"})))),
        (
            "smt tol",
            dataclasses.replace(smt, smt=SmtCfg(cycles=frozenset({"10M", "30M"}), tol_pct=0.5)),
        ),
        (
            "smt asset",
            dataclasses.replace(smt, asset="eth", smt=SmtCfg(cycles=frozenset({"10M", "30M"}))),
        ),
        ("smt tf", dataclasses.replace(smt, smt_tfs=("3m",))),
        ("confluence", dataclasses.replace(base, signal="confluence")),
    ]
    memo = SeriesMemo()
    plains = []

    for name, s in steps:
        plain = run_backtest(s, walk_cache)
        shared = run_backtest(s, walk_cache, memo)

        pdt.assert_frame_equal(shared.bets, plain.bets, obj=name)
        assert shared.counts == plain.counts, name
        plains.append(plain)

    assert any(not a.bets.equals(b.bets) for a, b in zip(plains, plains[1:]))
    assert plains[0].counts["bets"] > 0


def test_a_longer_warm_up_recomputes_the_series_on_the_longer_bars(walk_cache, monkeypatch):
    # A settled warm-up leaves the results alike, so the keys' start is pinned by the bar count.
    base = walk_base(tfs=("3m",))
    gated = dataclasses.replace(base, vol_filter="low")
    lengths = []
    real = backtest.mid_reaction_series

    def spy(bars, *args):
        lengths.append(len(bars))
        return real(bars, *args)

    monkeypatch.setattr(backtest, "mid_reaction_series", spy)
    memo = SeriesMemo()

    run_backtest(base, walk_cache, memo)
    run_backtest(gated, walk_cache, memo)

    assert len(lengths) == 2
    assert lengths[1] > lengths[0]


TFS3 = ("1m", "3m", "5m")


@pytest.fixture
def computations(monkeypatch):
    seen = {"load": [], "resample": [], "mid": [], "smt": []}
    for name, attr, key in (
        ("load_1m", "load", lambda symbol, *a: symbol),
        ("resample", "resample", lambda frame, tf: (len(frame), tf)),
        ("mid_reaction_series", "mid", lambda bars, tf_secs, *a: tf_secs),
        ("smt_series", "smt", lambda chart, corr, tf_secs, *a: tf_secs),
    ):
        real = getattr(backtest, name)

        def spy(*args, real=real, attr=attr, key=key):
            seen[attr].append(key(*args))
            return real(*args)

        monkeypatch.setattr(backtest, name, spy)
    return seen


@pytest.mark.parametrize(
    ("signal", "loads", "resamples", "mids", "smts"),
    [("smt", 4, 12, 0, 3), ("confluence", 4, 12, 3, 3)],
)
def test_a_chunk_of_one_group_computes_each_series_once(
    walk_cache, computations, signal, loads, resamples, mids, smts
):
    base = walk_base(signal=signal, tfs=TFS3, smt_tfs=TFS3)
    chunk = [dataclasses.replace(base, stake=10.0 + i).canonical_json() for i in range(4)]

    runner._run_chunk(chunk, str(walk_cache), str(walk_cache / "bets"))

    assert len(computations["load"]) == loads
    assert len(computations["resample"]) == resamples
    assert len(computations["mid"]) == mids
    assert len(computations["smt"]) == smts


def test_run_chunk_uses_the_memo_cap_and_drops_bars_and_series_on_a_group_change(
    walk_cache, computations, monkeypatch
):
    made = []

    class Spy(SeriesMemo):
        def __init__(self, max_entries=64):
            super().__init__(max_entries)
            made.append(max_entries)

    monkeypatch.setattr(runner, "SeriesMemo", Spy)
    mid = walk_base()
    smt = walk_base(signal="smt")
    assert runner.group_key(mid) != runner.group_key(smt)
    chunk = [mid.canonical_json(), smt.canonical_json()]

    runner._run_chunk(chunk, str(walk_cache), str(walk_cache / "bets"))

    assert made == [runner.MEMO_ENTRIES] == [48]
    btc_bars = [call for call in computations["resample"] if call[1] == "5m"]
    assert computations["load"].count("BTCUSDT") == 1  # the candles are kept
    assert len(btc_bars) == 1 + 4  # the chart's 5m bars twice (dropped), the 3 correlates once
    assert len(computations["mid"]) == 1
