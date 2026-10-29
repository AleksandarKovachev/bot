"""The lookahead guard: what a bet may and may not depend on.

A bet decided at decision_ts must not change when the candles from decision_ts on are
rewritten, and its entry must not change when the quotes and trades before
decision_ts + latency are rewritten (the fill reads only what comes after them).
"""

import dataclasses

import pandas as pd
import pytest
import requests
from fixtures.synthetic_cache import (
    ASSET,
    DURATION,
    LOSS_OFFSET,
    START_TS,
    WIN_OFFSET,
    build_synthetic_cache,
    one_minute_path,
)

from po3bt.data.polymarket import slug_for
from po3bt.data.store import load_prices, load_trades, save_prices, save_trades
from po3bt.sim.backtest import run_backtest

SAME = ["dir", "decision_ts", "minute", "kind", "mid", "smt_cycle", "entry", "quote_ts"]
SIGNALS = ["mid", "smt", "confluence"]
MODES = ["after_close", "intrabar"]
FILLS = ["next_quote", "trades"]
WIN_SLUG = slug_for(ASSET, DURATION, START_TS + WIN_OFFSET)
LOSS_SLUG = slug_for(ASSET, DURATION, START_TS + LOSS_OFFSET)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the backtest must read the cache, never the network")

    monkeypatch.setattr(requests, "get", refuse)


def _build(cache_dir, signal, mode, fill):
    if (signal, mode, fill) == ("smt", "intrabar", "trades"):
        pytest.skip(
            "fixture limit: intrabar smt decides at minute 1 but the fixture's trades are "
            "timed from minute 2, so fill=trades finds no trades and there is no bet"
        )
    cache_dir.mkdir(parents=True, exist_ok=True)
    base = build_synthetic_cache(
        cache_dir,
        intrabar=mode == "intrabar",
        correlates=signal != "mid",
        trades=fill == "trades",
    )
    return dataclasses.replace(base, signal=signal, mode=mode, fill=fill)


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


def CASES(test):  # noqa: N802
    for name, values in (("fill", FILLS), ("mode", MODES), ("signal", SIGNALS)):
        test = pytest.mark.parametrize(name, values)(test)
    return test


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

        assert slug in again.index
        assert again.loc[slug, "entry"] == bet["entry"], slug
        assert again.loc[slug, "quote_ts"] == bet["quote_ts"], slug


def test_last_quote_does_read_quotes_before_the_decision(tmp_path):
    clean_dir, bad_dir = tmp_path / "clean", tmp_path / "bad"
    settings = dataclasses.replace(_build(clean_dir, "mid", "after_close", "last_quote"))
    clean = _bets(settings, clean_dir)
    bad_settings = _build(bad_dir, "mid", "after_close", "last_quote")
    decision_ts = int(clean.loc[WIN_SLUG, "decision_ts"])
    _corrupt_quotes_before(bad_dir, ASSET, DURATION, decision_ts)

    bad = _bets(bad_settings, bad_dir)

    assert WIN_SLUG not in bad.index or bad.loc[WIN_SLUG, "entry"] != clean.loc[WIN_SLUG, "entry"]
