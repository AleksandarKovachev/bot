import argparse
import os
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from po3bt.data import store
from po3bt.data.binance import load_1m
from po3bt.data.polymarket import (
    FetchError,
    MalformedEvent,
    Market,
    PermanentFetchError,
    PolymarketClient,
    parse_event,
    slug_for,
    window_starts,
)

BATCH_SIZE = 500
WORKERS = 8
PRICE_LEAD_S = 300  # prices are fetched from this long before the window opens...
PRICE_TRAIL_S = 60  # ...until this long after it closes
RESOLVED_OUTCOMES = (0, 1)
UNRESOLVED = -1

# UTC midnight from which each duration's markets charge fees; fee-free after it is suspect.
FEE_LAUNCH_TS = {
    "15m": 1767571200,  # 2026-01-05
    "5m": 1770854400,  # 2026-02-12
    "1h": 1772755200,  # 2026-03-06
}

BINANCE_SYMBOLS = {
    "btc": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "ADAUSDT"],
    "eth": ["ETHUSDT", "BTCUSDT", "SOLUSDT"],
    "sol": ["SOLUSDT", "BTCUSDT", "ETHUSDT"],
}
DURATIONS = ("5m", "15m", "1h")
CACHE_ENV = "PO3BT_CACHE"


@dataclass(frozen=True)
class SyncReport:
    fetched: int  # markets stored by this run, including unresolved ones fetched again
    skipped_existing: int  # slugs already stored as resolved
    missing: int  # slugs Polymarket has no market for
    unresolved: int  # fetched markets that are not resolved yet (a subset of fetched)
    malformed: int = 0  # slugs whose event could not be read; they are retried next run
    failed: int = 0  # slugs the API refused for good (PermanentFetchError); retried next run
    fee_unknown: int = 0  # fetched markets with fees on but no usable feeSchedule (in fetched)
    fee_suspect: int = 0  # fetched markets marked fee-free that open after their fee launch


class _Pending:
    """The stored markets and prices, plus rows fetched since the last flush."""

    def __init__(self, cache_dir: Path, asset: str, duration: str) -> None:
        self._where = (cache_dir, asset, duration)
        self._markets = store.load_markets(*self._where)
        self._prices = store.load_prices(*self._where)
        self._new_markets: list[Market] = []
        self._new_prices: list[tuple[str, int, float]] = []

    def resolved_slugs(self) -> set[str]:
        resolved = self._markets[self._markets["outcome"].isin(RESOLVED_OUTCOMES)]
        return set(resolved["slug"])

    def add(self, market: Market, points: list[tuple[int, float]]) -> None:
        self._new_markets.append(market)
        self._new_prices.extend((market.slug, t, p_up) for t, p_up in points)

    def flush(self) -> None:
        """Replace the stored rows of the pending slugs with the pending rows, then save.

        Prices are saved before markets: a market is on disk only once its prices are, and a
        crash in between leaves a market that the next run fetches again and replaces.
        """
        if not self._new_markets:
            return
        slugs = {market.slug for market in self._new_markets}
        self._prices = _replace_slugs(self._prices, slugs, store.prices_frame(self._new_prices))
        self._markets = _replace_slugs(
            self._markets, slugs, store.markets_frame(self._new_markets)
        ).sort_values(["start_ts", "slug"], ignore_index=True)
        store.save_prices(*self._where, self._prices)
        store.save_markets(*self._where, self._markets)
        self._new_markets, self._new_prices = [], []


def _replace_slugs(stored: pd.DataFrame, slugs: set[str], new: pd.DataFrame) -> pd.DataFrame:
    kept = stored[~stored["slug"].isin(slugs)]
    return new if kept.empty else pd.concat([kept, new], ignore_index=True)


def _fetch_slug(
    client: PolymarketClient, slug: str
) -> tuple[str, Market | None, list[tuple[int, float]]]:
    # (outcome, market, Up price points); outcome names the SyncReport count of the slug
    try:
        event = client.fetch_event(slug)
        market = None if event is None else parse_event(event)
        if market is None:
            return "missing", None, []
        points = client.fetch_prices(
            market.up_token, market.start_ts - PRICE_LEAD_S, market.end_ts + PRICE_TRAIL_S
        )
    except MalformedEvent:
        return "malformed", None, []
    except PermanentFetchError:
        return "failed", None, []
    return "fetched", market, points


def sync_polymarket(
    asset: str,
    duration: str,
    start_ts: int,
    end_ts: int,
    cache_dir: Path,
    client: PolymarketClient,
    workers: int = WORKERS,
    progress: Callable[[int, int], None] | None = None,
) -> SyncReport:
    """Fetch the markets and Up prices of every window opening in [start_ts, end_ts).

    Slugs stored as resolved are skipped. The rest are fetched by `workers` threads that share
    the client's rate limits, and a fetched slug replaces its stored rows. Results are stored in
    slug order every BATCH_SIZE slugs, and progress(done, total) is called after each batch.
    A slug the API refuses for good is skipped and counted as failed. Any other FetchError
    aborts the sync after the slugs before it are flushed, so a rerun resumes.
    """
    pending = _Pending(cache_dir, asset, duration)
    resolved = pending.resolved_slugs()
    starts = window_starts(duration, start_ts, end_ts)
    slugs = list(dict.fromkeys(slug_for(asset, duration, ts) for ts in starts))  # DST repeats one
    todo = [slug for slug in slugs if slug not in resolved]
    counts = Counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_fetch_slug, client, slug) for slug in todo]
        try:
            for done, future in enumerate(futures, start=1):
                outcome, market, points = future.result()
                counts[outcome] += 1
                if market is not None:
                    pending.add(market, points)
                    counts["unresolved"] += market.outcome == UNRESOLVED
                    counts["fee_unknown"] += not market.fee_known
                    counts["fee_suspect"] += (
                        market.fee_known
                        and not market.fees_enabled
                        and market.start_ts >= FEE_LAUNCH_TS[duration]
                    )
                if done % BATCH_SIZE == 0 and done < len(todo):
                    pending.flush()
                    if progress is not None:
                        progress(done, len(todo))
        finally:
            for future in futures:
                future.cancel()
            pending.flush()
    if progress is not None:
        progress(len(todo), len(todo))
    return SyncReport(
        fetched=counts["fetched"],
        skipped_existing=len(slugs) - len(todo),
        missing=counts["missing"],
        unresolved=counts["unresolved"],
        malformed=counts["malformed"],
        failed=counts["failed"],
        fee_unknown=counts["fee_unknown"],
        fee_suspect=counts["fee_suspect"],
    )


def sync_warning(report: SyncReport) -> str | None:
    problems = []
    if report.failed:
        problems.append(
            f"{report.failed} slugs were refused by the API and not stored; "
            "they are retried on the next sync (failed)"
        )
    if report.fee_unknown:
        problems.append(
            f"{report.fee_unknown} markets charge fees but have no usable feeSchedule, "
            "so the backtest skips them (fee_unknown)"
        )
    if report.fee_suspect:
        problems.append(
            f"{report.fee_suspect} markets are marked fee-free although they open after "
            "their duration's fee launch, so their bets carry no fee (fee_suspect)"
        )
    return ". ".join(problems) + "." if problems else None


def binance_symbols(asset: str) -> list[str]:
    """The asset's own USDT pair first, then its correlates."""
    return BINANCE_SYMBOLS[asset]


def sync_binance(asset: str, start_ts: int, end_ts: int, cache_dir: Path) -> dict[str, int]:
    """Download and cache 1m candles in [start_ts, end_ts); returns the row count per symbol."""
    return {
        symbol: len(load_1m(symbol, start_ts, end_ts, cache_dir))
        for symbol in binance_symbols(asset)
    }


def default_cache_dir() -> Path:
    return Path(os.environ.get(CACHE_ENV) or "data")


def _utc_midnight(text: str) -> int:
    try:
        day = datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got {text!r}") from None
    return int(day.replace(tzinfo=timezone.utc).timestamp())


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m po3bt.data.sync",
        description="Download Polymarket Up/Down markets and Binance 1m candles into the cache.",
    )
    parser.add_argument("--asset", required=True, choices=sorted(BINANCE_SYMBOLS))
    parser.add_argument("--duration", required=True, choices=DURATIONS)
    parser.add_argument("--start", required=True, type=_utc_midnight, help="YYYY-MM-DD, 00:00Z")
    parser.add_argument(
        "--end", required=True, type=_utc_midnight, help="YYYY-MM-DD, 00:00Z, exclusive"
    )
    parser.add_argument(
        "--cache-dir", type=Path, help=f"default: ${CACHE_ENV} if set, else ./data"
    )
    return parser


def _print_progress(done: int, total: int) -> None:
    print(f"fetched {done}/{total} slugs", flush=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.end <= args.start:
        parser.error("--end must be after --start")
    cache_dir = args.cache_dir or default_cache_dir()

    try:
        report = sync_polymarket(
            args.asset,
            args.duration,
            args.start,
            args.end,
            cache_dir,
            PolymarketClient(),
            progress=_print_progress,
        )
    except FetchError as exc:
        print(f"Polymarket sync aborted, rerun to resume: {exc}", file=sys.stderr)
        return 1
    print(report)
    warning = sync_warning(report)
    if warning:
        print(f"WARNING: {warning}", file=sys.stderr)

    counts = sync_binance(args.asset, args.start, args.end, cache_dir)
    print("Binance 1m rows:")
    for symbol, rows in counts.items():
        print(f"  {symbol}: {rows}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
