"""A cache for the finder's end-to-end tests: BTC 5m markets over four weeks on a seeded walk.

Every 5m window is a market with fees 0.07^1 and p_up = 0.5 at 30 s before and after its open.
The outcome is window close >= window open on the 1m candles. The walk is pure noise, or with
edge="momentum" each window moves the way the previous one did with probability PERSISTENCE.
The 1m candles start WARMUP_S before the range, in the monthly parquets 2025-01 and 2025-02.
EARLY_S more, from a separate random stream, precede them in 2024-12 for the gates' warm-up.
"""

from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from po3bt.data.polymarket import Market, slug_for
from po3bt.data.store import markets_frame, prices_frame, save_markets, save_prices
from po3bt.search.spec import FinderSpec

ASSET = "btc"
DURATION = "5m"
SYMBOL = "BTCUSDT"
START_TS = 1736121600  # Monday 2025-01-06 00:00Z
DAYS = 28
END_TS = START_TS + DAYS * 86_400
WARMUP_S = 26 * 3600
EARLY_S = 7 * 86_400  # with WARMUP_S, 8+ days before START_TS
EARLY_SEED_OFFSET = 10_000
BAR_S = 300
MINUTE_S = 60
PERSISTENCE = 0.7
FEE_RATE = 0.07
FEE_EXPONENT = 1.0
START_PRICE = 40_000.0
STEP = 4.0


def build_finder_cache(cache_dir: Path, edge: str | None = None, seed: int = 0) -> FinderSpec:
    """Write the cache under cache_dir and return the spec that covers it."""
    if edge not in (None, "momentum"):
        raise ValueError(f"unknown edge {edge!r}")
    rng = np.random.default_rng(seed)
    candles = pd.concat(
        [_early_candles(seed), _candles(rng, edge)], ignore_index=True
    )
    _save_candles(cache_dir, candles)

    markets, prices = [], []
    for t0 in range(START_TS, END_TS, BAR_S):
        window = candles[(candles["ts"] >= t0) & (candles["ts"] < t0 + BAR_S)]
        up = window["close"].iloc[-1] >= window["open"].iloc[0]
        slug = slug_for(ASSET, DURATION, t0)
        markets.append(
            Market(
                slug=slug,
                condition_id=f"0x{t0}",
                up_token=f"token-{t0}",
                start_ts=t0,
                end_ts=t0 + BAR_S,
                outcome=int(up),
                price_to_beat=float(window["open"].iloc[0]),
                final_price=float(window["close"].iloc[-1]),
                fee_rate=FEE_RATE,
                fee_exponent=FEE_EXPONENT,
                fees_enabled=True,
                fee_known=True,
            )
        )
        prices += [(slug, t0 - 30, 0.5), (slug, t0 + 30, 0.5)]
    save_markets(cache_dir, ASSET, DURATION, markets_frame(markets))
    save_prices(cache_dir, ASSET, DURATION, prices_frame(prices))
    return FinderSpec(
        asset=ASSET,
        duration=DURATION,
        start_ts=START_TS,
        end_ts=END_TS,
        regime="all",
        families=("mid", "baseline"),
        budget=12,
        seed=0,
        min_bets_per_fold=20,
    )


def _candles(rng: np.random.Generator, edge: str | None) -> pd.DataFrame:
    first = START_TS - WARMUP_S
    windows = (END_TS - first) // BAR_S
    persistence = PERSISTENCE if edge == "momentum" else 0.5
    steps = np.empty((windows, 5))
    sign = 1.0
    for i in range(windows):
        # the window moves the way the previous one did with probability `persistence`
        want = sign if rng.random() < persistence else -sign
        while True:
            # each minute drifts with the window but is noisy, so the last minute is only a
            # weak read of the window: the drift baseline is not the momentum one in disguise
            row = want * STEP * 0.5 + rng.normal(0.0, STEP, 5)
            if np.sign(row.sum()) == want:
                break
        steps[i] = row
        sign = want
    closes = START_PRICE + np.cumsum(steps.ravel())
    opens = np.concatenate(([START_PRICE], closes[:-1]))
    wick = STEP * rng.random(windows * 5) * 0.25
    return pd.DataFrame(
        {
            "ts": first + MINUTE_S * np.arange(windows * 5),
            "open": opens,
            "high": np.maximum(opens, closes) + wick,
            "low": np.minimum(opens, closes) - wick,
            "close": closes,
            "volume": 1.0,
        }
    )


def _early_candles(seed: int) -> pd.DataFrame:
    """A noise walk of EARLY_S before the main walk, ending where the main walk starts."""
    rng = np.random.default_rng(seed + EARLY_SEED_OFFSET)
    count = EARLY_S // MINUTE_S
    steps = rng.normal(0.0, STEP, count)
    closes = START_PRICE - (steps.sum() - np.cumsum(steps))
    opens = np.concatenate(([closes[0] - steps[0]], closes[:-1]))
    wick = STEP * rng.random(count) * 0.25
    return pd.DataFrame(
        {
            "ts": START_TS - WARMUP_S - EARLY_S + MINUTE_S * np.arange(count),
            "open": opens,
            "high": np.maximum(opens, closes) + wick,
            "low": np.minimum(opens, closes) - wick,
            "close": closes,
            "volume": 1.0,
        }
    )


def _save_candles(cache_dir: Path, candles: pd.DataFrame) -> None:
    months = candles["ts"].map(lambda ts: datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m"))
    for month, frame in candles.groupby(months):
        path = cache_dir / "binance" / SYMBOL / f"{month}.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        frame.reset_index(drop=True).to_parquet(path, index=False)
