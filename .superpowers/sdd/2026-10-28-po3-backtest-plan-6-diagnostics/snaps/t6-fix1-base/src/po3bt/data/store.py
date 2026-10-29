import os
from collections.abc import Iterable
from dataclasses import asdict, fields
from pathlib import Path

import pandas as pd

from po3bt.data.polymarket import Market

MARKET_COLUMNS = [field.name for field in fields(Market)]
PRICE_COLUMNS = ["slug", "t", "p_up"]
TRADE_COLUMNS = ["slug", "t", "outcome", "side", "price", "size"]

_MARKET_DTYPES = {
    "start_ts": "int64",
    "end_ts": "int64",
    "outcome": "int64",
    "price_to_beat": "float64",
    "final_price": "float64",
    "fee_rate": "float64",
    "fee_exponent": "float64",
    "fees_enabled": "bool",
    "fee_known": "bool",
}
_PRICE_DTYPES = {"t": "int64", "p_up": "float64"}
_TRADE_DTYPES = {"t": "int64", "outcome": "int64", "price": "float64", "size": "float64"}


def _directory(cache_dir: Path, asset: str, duration: str) -> Path:
    return cache_dir / "polymarket" / f"{asset}_{duration}"


def markets_path(cache_dir: Path, asset: str, duration: str) -> Path:
    return _directory(cache_dir, asset, duration) / "markets.parquet"


def prices_path(cache_dir: Path, asset: str, duration: str) -> Path:
    return _directory(cache_dir, asset, duration) / "prices.parquet"


def trades_path(cache_dir: Path, asset: str, duration: str) -> Path:
    return _directory(cache_dir, asset, duration) / "trades.parquet"


def trade_slugs_path(cache_dir: Path, asset: str, duration: str) -> Path:
    return _directory(cache_dir, asset, duration) / "trades_synced.parquet"


def data_stamp(cache_dir: Path, asset: str, duration: str) -> tuple[int, int, int, int]:
    """The mtime_ns of the markets, prices, trades and trades_synced files, 0 when missing."""
    paths = (markets_path, prices_path, trades_path, trade_slugs_path)
    stamp = []
    for path_of in paths:
        path = path_of(cache_dir, asset, duration)
        stamp.append(path.stat().st_mtime_ns if path.exists() else 0)
    return stamp[0], stamp[1], stamp[2], stamp[3]


def markets_frame(markets: Iterable[Market]) -> pd.DataFrame:
    """One row per Market, with the stored column order and dtypes."""
    rows = [asdict(market) for market in markets]
    return pd.DataFrame(rows, columns=MARKET_COLUMNS).astype(_MARKET_DTYPES)


def prices_frame(rows: Iterable[tuple[str, int, float]]) -> pd.DataFrame:
    """One row per (slug, unix seconds, Up price) triple."""
    return pd.DataFrame(list(rows), columns=PRICE_COLUMNS).astype(_PRICE_DTYPES)


def trades_frame(rows: Iterable[tuple[str, int, int, str, float, float]]) -> pd.DataFrame:
    """One row per (slug, unix seconds, outcome 1 Up / 0 Down, side, price, size) tuple."""
    return pd.DataFrame(list(rows), columns=TRADE_COLUMNS).astype(_TRADE_DTYPES)


def load_markets(cache_dir: Path, asset: str, duration: str) -> pd.DataFrame:
    """The stored markets, or an empty frame with the stored columns when nothing is synced.

    Raises ValueError for a file that lacks a column, as one written by an older version does.
    """
    path = markets_path(cache_dir, asset, duration)
    if not path.exists():
        return markets_frame([])
    frame = pd.read_parquet(path)
    if not set(MARKET_COLUMNS) <= set(frame.columns):
        raise ValueError(
            f"{path}: cache written by an older version — "
            f"delete {cache_dir / 'polymarket'} and re-sync"
        )
    return frame


def load_prices(cache_dir: Path, asset: str, duration: str) -> pd.DataFrame:
    """The stored Up-token prices, or an empty frame with the stored columns."""
    path = prices_path(cache_dir, asset, duration)
    return pd.read_parquet(path) if path.exists() else prices_frame([])


def load_trades(cache_dir: Path, asset: str, duration: str) -> pd.DataFrame:
    """The stored taker trades, or an empty frame with the stored columns."""
    path = trades_path(cache_dir, asset, duration)
    return pd.read_parquet(path) if path.exists() else trades_frame([])


def load_trade_slugs(cache_dir: Path, asset: str, duration: str) -> set[str]:
    """The slugs whose trades have been synced."""
    path = trade_slugs_path(cache_dir, asset, duration)
    return set(pd.read_parquet(path)["slug"]) if path.exists() else set()


def _write_atomic(frame: pd.DataFrame, path: Path) -> None:
    """Write to a temp file, then os.replace it over path, so readers never see a partial file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    try:
        frame.to_parquet(tmp_path, index=False)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def save_markets(cache_dir: Path, asset: str, duration: str, frame: pd.DataFrame) -> None:
    _write_atomic(frame, markets_path(cache_dir, asset, duration))


def save_prices(cache_dir: Path, asset: str, duration: str, frame: pd.DataFrame) -> None:
    _write_atomic(frame, prices_path(cache_dir, asset, duration))


def save_trades(cache_dir: Path, asset: str, duration: str, frame: pd.DataFrame) -> None:
    _write_atomic(frame, trades_path(cache_dir, asset, duration))


def save_trade_slugs(cache_dir: Path, asset: str, duration: str, slugs: set[str]) -> None:
    frame = pd.DataFrame({"slug": sorted(slugs)}, columns=["slug"]).astype({"slug": "object"})
    _write_atomic(frame, trade_slugs_path(cache_dir, asset, duration))
