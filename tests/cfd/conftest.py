import numpy as np
import pandas as pd
import pytest

from po3bt.cfd.research import tf_frames

START = 1_792_368_000  # 2026-10-19 00:00Z, a Monday
CYCLES = frozenset({"30M", "90M", "AM/PM", "SESS", "D"})


def candles(close, seed):
    rng = np.random.default_rng(seed)
    open_ = np.concatenate([[close[0]], close[:-1]])
    wick = close * np.abs(rng.normal(0.0, 0.0003, (2, len(close))))
    return pd.DataFrame({
        "ts": START + 60 * np.arange(len(close), dtype=np.int64),
        "open": open_, "high": np.maximum(open_, close) + wick[0],
        "low": np.minimum(open_, close) - wick[1], "close": close, "volume": 1.0,
    })  # fmt: skip


@pytest.fixture(scope="session")
def market_1m():
    """Six weeks of 1m gold-like and silver-like candles that share most of their moves."""
    n = 6 * 7 * 1440
    common = np.random.default_rng(1).normal(0.0, 0.0006, n)
    own = [np.random.default_rng(seed).normal(0.0, 3e-4, n) for seed in (2, 4)]
    chart = candles(2650.0 * np.exp(np.cumsum(common + own[0])), 3)
    corr = candles(31.0 * np.exp(np.cumsum(common + own[1])), 5)
    return chart, corr


@pytest.fixture(scope="session")
def market(market_1m):
    chart, corr = market_1m
    return chart, tf_frames(chart, [corr], ["5m", "15m", "1h"], CYCLES, "metal", 0.001)
