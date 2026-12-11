"""OANDA / MT5 1m candles for CFD research, cached per UTC day as parquet (complete days only).

The MT5 feed returned bar times on the broker's server clock (Vantage: New York + 7 h) until it
converted them to UTC; migrate_mt5_cache rewrites a cache written before that into UTC days once,
and load_mt5_1m runs it first. The marker file CLOCK-UTC says a cache holds UTC bars.
"""

from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from po3bt.fsutil import atomic_write_via
from po3bt.live.feeds import MetaTrader5Feed, OandaFeed
from po3bt.timeutil import NY

DAY_S = 86_400
COLUMNS = ["ts", "open", "high", "low", "close", "volume"]
UTC_MARKER = "CLOCK-UTC"
_NY_PLUS_7_S = 7 * 3600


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


def server_ts_to_utc(ts: pd.Series) -> pd.Series:
    """Bar times on the New York + 7 h server clock (as if UTC) -> unix seconds UTC; NaN in
    New York's repeated or skipped daylight-saving hour (the index CFDs are closed then)."""
    wall = pd.Series(pd.to_datetime(ts.to_numpy(dtype="int64") - _NY_PLUS_7_S, unit="s"),
                     index=ts.index)  # fmt: skip
    local = wall.dt.tz_localize(NY, ambiguous="NaT", nonexistent="NaT")
    return (local - pd.Timestamp(0, tz="UTC")) // pd.Timedelta(seconds=1)


def migrate_mt5_cache(source_dir: Path) -> int:
    """Rewrite day files of server-clock bars into UTC days; returns the symbols rewritten.

    Every UTC day from the first to the last bar gets a file (empty on a weekend), except the
    last one: its final hours sat in the next server day, which was never fetched. A symbol is
    marked done with its own CLOCK-UTC file, the cache with one at the end, so an interrupted
    run never shifts a symbol twice and a migrated cache is left alone.
    """
    if not source_dir.is_dir() or (source_dir / UTC_MARKER).exists():
        return 0
    moved = 0
    for symbol_dir in sorted(p for p in source_dir.iterdir() if p.is_dir()):
        files = sorted(symbol_dir.glob("*.parquet"))
        if not files or (symbol_dir / UTC_MARKER).exists():
            continue
        frame = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
        frame["ts"] = server_ts_to_utc(frame["ts"])
        frame = frame.dropna(subset=["ts"]).astype({"ts": "int64"})
        frame = frame.drop_duplicates("ts").sort_values("ts", ignore_index=True)
        days = {}
        if len(frame):
            first = int(frame["ts"].iloc[0]) // DAY_S * DAY_S
            last = int(frame["ts"].iloc[-1]) // DAY_S * DAY_S
            for day in range(first, last, DAY_S):
                name = datetime.fromtimestamp(day, tz=timezone.utc).strftime("%Y-%m-%d")
                days[f"{name}.parquet"] = frame[(frame["ts"] >= day) & (frame["ts"] < day + DAY_S)]
        for f in files:
            if f.name not in days:
                f.unlink()
        for name, part in days.items():
            atomic_write_via(symbol_dir / name, lambda tmp, f=part: f.to_parquet(tmp, index=False))
        (symbol_dir / UTC_MARKER).write_text("utc\n", encoding="utf-8")
        moved += 1
    (source_dir / UTC_MARKER).write_text("utc\n", encoding="utf-8")
    return moved


def load_mt5_1m(
    feed: MetaTrader5Feed, symbol: str, start_ts: int, end_ts: int, cache_dir: Path, now: float
) -> pd.DataFrame:
    """1m MT5 candles in UTC, including broker tick volume; the current UTC day is always
    fetched again. A cache written on the server clock is migrated first."""
    source = cache_dir / "vantage"
    migrate_mt5_cache(source)
    source.mkdir(parents=True, exist_ok=True)
    (source / UTC_MARKER).write_text("utc\n", encoding="utf-8")
    return _load_1m(feed, symbol, start_ts, end_ts, cache_dir, now, "vantage")
