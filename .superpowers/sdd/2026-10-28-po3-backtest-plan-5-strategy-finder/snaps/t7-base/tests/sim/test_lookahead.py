"""The lookahead guard: what a bet may and may not depend on.

A bet decided at decision_ts must not change when the candles from decision_ts on are
rewritten, and its entry must not change when the quotes and trades before
decision_ts + latency are rewritten (the fill reads only what comes after them).
"""

import dataclasses
import itertools
import shutil

import numpy as np
import pandas as pd
import pytest
import requests
from fixtures import finder_cache
from fixtures.synthetic_cache import (
    ASSET,
    DURATION,
    LOSS_OFFSET,
    START_TS,
    WIN_OFFSET,
    build_synthetic_cache,
)

from po3bt.data.polymarket import slug_for
from po3bt.data.store import load_prices, load_trades, save_prices, save_trades
from po3bt.settings import BacktestSettings
from po3bt.sim.backtest import run_backtest
from po3bt.stats.features import FeatureSource, trend_rel, vol_bucket

SAME = [
    "dir", "decision_ts", "minute", "kind", "mid", "strength", "first_touch", "smt_cycle",
    "entry", "quote_ts",
]  # fmt: skip
SIGNALS = ["mid", "smt", "confluence", "baseline"]
MODES = ["after_close", "intrabar"]
FILLS = ["next_quote", "trades"]
WIN_SLUG = slug_for(ASSET, DURATION, START_TS + WIN_OFFSET)
LOSS_SLUG = slug_for(ASSET, DURATION, START_TS + LOSS_OFFSET)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the backtest must read the cache, never the network")

    monkeypatch.setattr(requests, "get", refuse)


# The gates that read only the bet's own signal. The trend and volatility gates need a long
# candle history that the synthetic cache lacks: they come with the crafted long cache.
GATES = [{"min_strength": 1.0}, {"first_touch_only": True}]


def _build(cache_dir, signal, mode, fill, **gates):
    cache_dir.mkdir(parents=True, exist_ok=True)
    base = build_synthetic_cache(
        cache_dir,
        intrabar=mode == "intrabar",
        correlates=signal != "mid",
        trades=fill == "trades",
        smt_minute_trades=True,
    )
    return dataclasses.replace(
        base, signal=signal, mode=mode, fill=fill, baseline="momentum", **gates
    )


def _corrupt_candles_from(cache_dir, ts):
    for path in (cache_dir / "binance").glob("*/*.parquet"):
        frame = pd.read_parquet(path)
        frame.loc[frame["ts"] >= ts, ["open", "high", "low", "close"]] *= 1.5
        frame.to_parquet(path, index=False)


def _corrupt_quotes_before(cache_dir, asset, duration, ts):
    prices = load_prices(cache_dir, asset, duration)
    old = prices["t"] < ts
    prices.loc[old, "p_up"] = 1 - prices.loc[old, "p_up"]
    save_prices(cache_dir, asset, duration, prices)
    trades = load_trades(cache_dir, asset, duration)
    trades.loc[trades["t"] < ts, "price"] /= 2
    save_trades(cache_dir, asset, duration, trades)


def _same(a, b):
    return (pd.isna(a) and pd.isna(b)) or a == b


def _bets(settings, cache_dir):
    return run_backtest(settings, cache_dir).bets.set_index("slug")


CASES = pytest.mark.parametrize(
    "signal,mode,fill",
    [
        case
        for case in itertools.product(SIGNALS, MODES, FILLS)
        if case[:2] != ("baseline", "intrabar")  # a baseline is after-close only
    ],
    ids=lambda v: str(v),
)


@CASES
def test_candles_from_the_decision_never_change_the_bet(tmp_path, signal, mode, fill):
    settings = _build(tmp_path / "clean", signal, mode, fill)
    clean = _bets(settings, tmp_path / "clean")
    assert len(clean) > 0, f"no bets for {signal}/{mode}/{fill}: the guard would check nothing"

    for i, (slug, bet) in enumerate(clean.iterrows()):
        cache = tmp_path / f"candles_{i}"
        s = _build(cache, signal, mode, fill)
        _corrupt_candles_from(cache, int(bet["decision_ts"]))

        again = _bets(s, cache)

        assert slug in again.index
        for col in SAME:
            assert _same(again.loc[slug, col], bet[col]), f"{slug}: {col}"


@CASES
def test_quotes_before_decision_plus_latency_never_change_the_entry(
    tmp_path, signal, mode, fill
):
    settings = _build(tmp_path / "clean", signal, mode, fill)
    clean = _bets(settings, tmp_path / "clean")
    assert len(clean) > 0, f"no bets for {signal}/{mode}/{fill}: the guard would check nothing"

    for i, (slug, bet) in enumerate(clean.iterrows()):
        cache = tmp_path / f"quotes_{i}"
        s = _build(cache, signal, mode, fill)
        _corrupt_quotes_before(
            cache, ASSET, DURATION, int(bet["decision_ts"]) + settings.latency_s
        )

        again = _bets(s, cache)

        # other bets may legitimately change: their fills lie before this decision
        assert slug in again.index
        for col in SAME:
            assert _same(again.loc[slug, col], bet[col]), f"{slug}: {col}"


def test_last_quote_does_read_quotes_before_the_decision(tmp_path):
    clean_dir, bad_dir = tmp_path / "clean", tmp_path / "bad"
    settings = _build(clean_dir, "mid", "after_close", "last_quote")
    clean = _bets(settings, clean_dir)
    bad_settings = _build(bad_dir, "mid", "after_close", "last_quote")
    decision_ts = int(clean.loc[WIN_SLUG, "decision_ts"])
    _corrupt_quotes_before(bad_dir, ASSET, DURATION, decision_ts)

    bad = _bets(bad_settings, bad_dir)

    assert WIN_SLUG in bad.index
    assert bad.loc[WIN_SLUG, "entry"] != clean.loc[WIN_SLUG, "entry"]


@pytest.mark.parametrize("gates", GATES, ids=str)
def test_gated_bets_never_change_with_the_candles_from_the_decision(tmp_path, gates):
    settings = _build(tmp_path / "clean", "mid", "after_close", "next_quote", **gates)
    clean = _bets(settings, tmp_path / "clean")
    assert len(clean) > 0, f"no bets for {gates}: the guard would check nothing"

    for i, (slug, bet) in enumerate(clean.iterrows()):
        cache = tmp_path / f"gated_{i}"
        s = _build(cache, "mid", "after_close", "next_quote", **gates)
        _corrupt_candles_from(cache, int(bet["decision_ts"]))

        again = _bets(s, cache)

        assert slug in again.index
        for col in SAME:
            assert _same(again.loc[slug, col], bet[col]), f"{slug}: {col}"


# --- all four gates on the finder cache --------------------------------------------------------
# The synthetic cache is too short for the trend and volatility warm-up; the finder cache has it.

ALL_GATES = {
    "vol_filter": "high", "trend_filter": "with", "min_strength": 0.1, "first_touch_only": True,
}  # fmt: skip
CHECKED_BETS = 5
# The gated run loads the features' warm-up (7 days of 5m bars) before start_ts, more than the
# fixture's 26 h: starting 3 days in keeps that load inside the cached month and off the network.
GATED_START_TS = finder_cache.START_TS + 3 * 86_400
# (signal, fill): a mid reaction and a baseline, on the fills the finder cache has data for
FINDER_CASES = [("mid", "next_quote"), ("mid", "last_quote"), ("baseline", "next_quote")]


@pytest.fixture(scope="module")
def finder_clean(tmp_path_factory):
    cache = tmp_path_factory.mktemp("finder_clean")
    finder_cache.build_finder_cache(cache)
    return cache


def _finder_settings(signal, fill):
    return BacktestSettings(
        asset=finder_cache.ASSET,
        duration=finder_cache.DURATION,
        start_ts=GATED_START_TS,
        end_ts=finder_cache.END_TS,
        signal=signal,
        fill=fill,
        baseline="momentum",
        **ALL_GATES,
    )


def _spread(bets, count=CHECKED_BETS):
    """count bets spread evenly over the chronological list, the first and last included."""
    ordered = bets.sort_values("decision_ts")
    picks = sorted({round(i * (len(ordered) - 1) / (count - 1)) for i in range(count)})
    return ordered.iloc[picks]


def _check_gated_bets_survive(tmp_path, clean_cache, settings, corrupt):
    clean = _bets(settings, clean_cache)
    assert len(clean) > 0, f"no bets for {settings.signal}/{settings.fill}: nothing to guard"

    for i, (slug, bet) in enumerate(_spread(clean.reset_index()).set_index("slug").iterrows()):
        cache = tmp_path / f"corrupt_{i}"
        shutil.copytree(clean_cache, cache)
        corrupt(cache, int(bet["decision_ts"]))

        again = _bets(settings, cache)

        assert slug in again.index
        for col in SAME:
            assert _same(again.loc[slug, col], bet[col]), f"{slug}: {col}"
        shutil.rmtree(cache)


@pytest.mark.parametrize("signal,fill", FINDER_CASES, ids=str)
def test_all_gates_never_change_a_bet_with_the_candles_from_the_decision(
    tmp_path, finder_clean, signal, fill
):
    _check_gated_bets_survive(
        tmp_path, finder_clean, _finder_settings(signal, fill), _corrupt_candles_from
    )


@pytest.mark.parametrize("signal", ["mid", "baseline"])
def test_all_gates_never_change_the_entry_with_the_quotes_before_decision_plus_latency(
    tmp_path, finder_clean, signal
):
    settings = _finder_settings(signal, "next_quote")

    _check_gated_bets_survive(
        tmp_path,
        finder_clean,
        settings,
        lambda cache, ts: _corrupt_quotes_before(
            cache, finder_cache.ASSET, finder_cache.DURATION, ts + settings.latency_s
        ),
    )


# --- candles that would flip the trend and volatility gates -------------------------------------
# Scaling the prices leaves the ATR/close and the 12 h change almost as they were, so a leak of
# the candles from the decision into a gate would go unseen. These corruptions turn each surviving
# bet (vol high, trend with) into a gated one for any feature read that includes them.

REVERSE_STEP = 0.001  # of the price, per minute: 6 % an hour, far above the 12 h noise
REVERSE_MINUTES = 360
PROBE_S = 2 * 3600  # a feature read this long after the decision does read the corrupted candles


def _candle_files(cache_dir):
    return sorted((cache_dir / "binance").glob("*/*.parquet"))


def _last_close_before(cache_dir, symbol, ts):
    frames = [pd.read_parquet(p) for p in _candle_files(cache_dir) if p.parent.name == symbol]
    candles = pd.concat(frames)
    return float(candles.loc[candles["ts"] < ts].sort_values("ts")["close"].iloc[-1])


def _calm_candles_from(cache_dir, bet):
    for path in _candle_files(cache_dir):
        frame = pd.read_parquet(path)
        base = _last_close_before(cache_dir, path.parent.name, int(bet["decision_ts"]))
        frame.loc[frame["ts"] >= bet["decision_ts"], ["open", "high", "low", "close"]] = base
        frame.to_parquet(path, index=False)


def _reverse_candles_from(cache_dir, bet):
    for path in _candle_files(cache_dir):
        frame = pd.read_parquet(path)
        base = _last_close_before(cache_dir, path.parent.name, int(bet["decision_ts"]))
        late = frame["ts"] >= bet["decision_ts"]
        minutes = (frame.loc[late, "ts"] - int(bet["decision_ts"])) // 60 + 1
        minutes = minutes.clip(upper=REVERSE_MINUTES)  # then it stays put: prices stay positive
        close = base * (1 - int(bet["dir"]) * REVERSE_STEP * minutes)
        opens = close.shift(1, fill_value=base)
        frame.loc[late, "close"] = close
        frame.loc[late, "open"] = opens
        frame.loc[late, "high"] = np.maximum(opens, close)
        frame.loc[late, "low"] = np.minimum(opens, close)
        frame.to_parquet(path, index=False)


def _candles(cache_dir, symbol=finder_cache.SYMBOL):
    frames = [pd.read_parquet(p) for p in _candle_files(cache_dir) if p.parent.name == symbol]
    return pd.concat(frames).sort_values("ts").reset_index(drop=True)


def _gate_labels(candles, bet, ts):
    source = FeatureSource(candles, finder_cache.DURATION)
    return (
        vol_bucket(source.vol_pct(ts)),
        trend_rel(source.htf_trend(ts), int(bet["dir"])),
    )


ADVERSARIAL = {
    "calm": (_calm_candles_from, 0, "vol_filter"),
    "reverse": (_reverse_candles_from, 1, "trend_filter"),
}  # name: (corruption, index into _gate_labels, the gate it flips)


@pytest.mark.parametrize("signal,fill", FINDER_CASES, ids=str)
@pytest.mark.parametrize("kind", ["calm", "reverse"])
def test_candles_from_the_decision_never_flip_a_gate_on_a_bet(
    tmp_path, finder_clean, signal, fill, kind
):
    corrupt, label, _ = ADVERSARIAL[kind]
    settings = _finder_settings(signal, fill)
    clean = _bets(settings, finder_clean)
    assert len(clean) > 0
    clean_candles = _candles(finder_clean)

    for i, (slug, bet) in enumerate(_spread(clean.reset_index()).set_index("slug").iterrows()):
        cache = tmp_path / f"flip_{i}"
        shutil.copytree(finder_clean, cache)
        corrupt(cache, bet)
        probe = int(bet["decision_ts"]) + PROBE_S

        # the corruption is strong enough: a read that includes it lands on the other side of
        # the gate from the bet's own (clean) value at its decision
        kept = _gate_labels(clean_candles, bet, int(bet["decision_ts"]))[label]
        assert kept == ALL_GATES[ADVERSARIAL[kind][2]], slug
        leaked = _gate_labels(_candles(cache), bet, probe)[label]
        assert leaked != kept, f"{slug}: the {kind} candles do not flip the gate ({leaked})"
        again = _bets(settings, cache)

        assert slug in again.index
        for col in SAME:
            assert _same(again.loc[slug, col], bet[col]), f"{slug}: {col}"
        shutil.rmtree(cache)
