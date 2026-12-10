"""OANDA 1m candles for CFD research, cached per UTC day as parquet (complete days only)."""

from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from po3bt.fsutil import atomic_write_via
from po3bt.live.feeds import MetaTrader5Feed, OandaFeed

DAY_S = 86_400
COLUMNS = ["ts", "open", "high", "low", "close", "volume"]


def _empty() -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype="int64" if c == "ts" else "float64") for c in COLUMNS})


def _day_path(cache_dir: Path, symbol: str, day_ts: int, source: str = "oanda") -> Path:
    day = datetime.fromtimestamp(day_ts, tz=timezone.utc).strftime("%Y-%m-%d")
    return cache_dir / source / symbol / f"{day}.parquet"


def _fetch_day(feed, symbol: str, day_ts: int) -> pd.DataFrame:
    candles = [c for c in feed.between(symbol, 60, day_ts, day_ts + DAY_S) if c.complete]
    if not candles:
        return _empty()
    return pd.DataFrame(
        {
            "ts": [c.ts for c in candles],
            "open": [c.open for c in candles],
            "high": [c.high for c in candles],
            "low": [c.low for c in candles],
            "close": [c.close for c in candles],
            "volume": [c.volume for c in candles],
        }
    ).astype({"ts": "int64"})


def _load_1m(
    feed, symbol: str, start_ts: int, end_ts: int, cache_dir: Path, now: float, source: str
) -> pd.DataFrame:
    """1m candles with start_ts <= ts < end_ts, cached by UTC day and feed."""
    parts = []
    day = start_ts - start_ts % DAY_S
    while day < end_ts:
        path = _day_path(cache_dir, symbol, day, source)
        if path.exists():
            frame = pd.read_parquet(path)
        else:
            frame = _fetch_day(feed, symbol, day)
            if day + DAY_S <= now:
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_via(path, lambda tmp, f=frame: f.to_parquet(tmp, index=False))
        parts.append(frame)
        day += DAY_S
    out = pd.concat(parts, ignore_index=True) if parts else _empty()
    out = out[(out["ts"] >= start_ts) & (out["ts"] < end_ts)]
    return out.drop_duplicates("ts").sort_values("ts", ignore_index=True)


def load_oanda_1m(
    feed: OandaFeed, symbol: str, start_ts: int, end_ts: int, cache_dir: Path, now: float
) -> pd.DataFrame:
    """1m OANDA candles; current UTC day is always fetched again."""
    return _load_1m(feed, symbol, start_ts, end_ts, cache_dir, now, "oanda")


def load_mt5_1m(
    feed: MetaTrader5Feed, symbol: str, start_ts: int, end_ts: int, cache_dir: Path, now: float
) -> pd.DataFrame:
    """1m MT5 candles, including broker tick volume; current UTC day is always fetched again."""
    return _load_1m(feed, symbol, start_ts, end_ts, cache_dir, now, "vantage")
