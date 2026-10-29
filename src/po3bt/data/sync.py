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
from po3bt.data.binance import SYMBOLS, load_1m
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
from po3bt.indicator.smt import CORRELATES
from po3bt.jobs import JobReporter
from po3bt.stats.features import warmup_s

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

# the asset's own pair first, then its correlates
BINANCE_SYMBOLS = {asset: [symbol, *CORRELATES[asset]] for asset, symbol in SYMBOLS.items()}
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


@dataclass(frozen=True)
class TradesReport:
    fetched: int  # slugs whose trades were stored by this run
    skipped_existing: int  # slugs already synced
    missing: int  # slugs with no stored market
    failed: int  # slugs the API refused for good (PermanentFetchError); retried next run


TRADES_LEAD_S = 120  # trades are fetched from this long before the window opens
TRADES_WORKERS = 4


class _PendingTrades:
    """The stored trades and synced slugs, plus the slugs fetched since the last flush."""

    def __init__(self, cache_dir: Path, asset: str, duration: str) -> None:
        self._where = (cache_dir, asset, duration)
        self._trades = store.load_trades(*self._where)
        self.synced = store.load_trade_slugs(*self._where)
        self._new_slugs: set[str] = set()
        self._new_rows: list[tuple[str, int, int, str, float, float]] = []

    def add(self, slug: str, trades: list[tuple[int, int, str, float, float]]) -> None:
        self._new_slugs.add(slug)
        self._new_rows.extend((slug, *trade) for trade in trades)

    def flush(self) -> None:
        """Replace the stored trades of the pending slugs, then mark the slugs synced.

        Trades are saved first, so a crash in between leaves slugs the next run fetches again.
        """
        if not self._new_slugs:
            return
        self._trades = _replace_slugs(
            self._trades, self._new_slugs, store.trades_frame(self._new_rows)
        )
        store.save_trades(*self._where, self._trades)
        self.synced |= self._new_slugs
        store.save_trade_slugs(*self._where, self.synced)
        self._new_slugs, self._new_rows = set(), []


def _fetch_trades(
    client: PolymarketClient, market: Market
) -> tuple[str, list[tuple[int, int, str, float, float]]]:
    try:
        trades = client.fetch_trades(market.condition_id, market.start_ts - TRADES_LEAD_S)
    except PermanentFetchError:
        return "failed", []
    return "fetched", [trade for trade in trades if trade[0] <= market.end_ts]


def sync_trades(
    asset: str,
    duration: str,
    slugs: Sequence[str],
    cache_dir: Path,
    client: PolymarketClient,
    workers: int = TRADES_WORKERS,
    progress: Callable[[int, int], None] | None = None,
) -> TradesReport:
    """Fetch the taker trades of each slug's stored market, up to the market's end.

    Synced slugs are skipped and slugs without a stored market counted missing. A fetched slug
    replaces its stored trades. Results are stored every BATCH_SIZE slugs, and
    progress(done, total) is called after each batch. A slug the API refuses for good is counted
    failed and not marked synced. Any other FetchError aborts the sync after a flush.
    """
    pending = _PendingTrades(cache_dir, asset, duration)
    stored = store.load_markets(cache_dir, asset, duration)
    markets = {
        row["slug"]: Market(**row) for row in stored[store.MARKET_COLUMNS].to_dict("records")
    }
    unique = list(dict.fromkeys(slugs))
    skipped = [slug for slug in unique if slug in pending.synced]
    todo = [slug for slug in unique if slug in markets and slug not in pending.synced]
    counts = Counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_fetch_trades, client, markets[slug]) for slug in todo]
        try:
            for done, (slug, future) in enumerate(zip(todo, futures), start=1):
                outcome, trades = future.result()
                counts[outcome] += 1
                if outcome == "fetched":
                    pending.add(slug, trades)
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
    return TradesReport(
        fetched=counts["fetched"],
        skipped_existing=len(skipped),
        missing=len(unique) - len(skipped) - len(todo),
        failed=counts["failed"],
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
    parser.add_argument("--asset", required=True, nargs="+", choices=sorted(BINANCE_SYMBOLS))
    parser.add_argument("--duration", required=True, nargs="+", choices=DURATIONS)
    parser.add_argument("--start", required=True, type=_utc_midnight, help="YYYY-MM-DD, 00:00Z")
    parser.add_argument(
        "--end", required=True, type=_utc_midnight, help="YYYY-MM-DD, 00:00Z, exclusive"
    )
    parser.add_argument(
        "--cache-dir", type=Path, help=f"default: ${CACHE_ENV} if set, else ./data"
    )
    parser.add_argument("--job-file", type=Path, help="report progress to this job file")
    return parser


def progress_printer(
    asset: str, duration: str, reporter: JobReporter | None
) -> Callable[[int, int], None]:
    """Print each batch, and also report it to the job when there is one."""

    def report(done: int, total: int) -> None:
        print(f"fetched {done}/{total} slugs", flush=True)
        if reporter is not None:
            reporter.progress(done, total, f"{asset} {duration}: {done}/{total} slugs")

    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.end <= args.start:
        parser.error("--end must be after --start")
    cache_dir = args.cache_dir or default_cache_dir()
    reporter = JobReporter(args.job_file) if args.job_file else None
    try:
        _sync(args, cache_dir, reporter)
    except FetchError as exc:
        print(f"Polymarket sync aborted, rerun to resume: {exc}", file=sys.stderr)
        if reporter is not None:
            reporter.fail(str(exc))
        return 1
    except Exception as exc:  # e.g. a cache file another process holds: the job must say so
        print(f"Sync failed, rerun to resume: {type(exc).__name__}: {exc}", file=sys.stderr)
        if reporter is not None:
            reporter.fail(f"{type(exc).__name__}: {exc}")
        return 2
    if reporter is not None:
        reporter.finish("done")
    return 0


def _sync(args: argparse.Namespace, cache_dir: Path, reporter: JobReporter | None) -> None:
    for asset in args.asset:
        for duration in args.duration:
            report = sync_polymarket(
                asset,
                duration,
                args.start,
                args.end,
                cache_dir,
                PolymarketClient(),
                progress=progress_printer(asset, duration, reporter),
            )
            print(report)
            warning = sync_warning(report)
            if warning:
                print(f"WARNING: {warning}", file=sys.stderr)

    # the gates and the diagnostics read candles from before the range, so they come along
    start = args.start - max(warmup_s(duration) for duration in args.duration)
    for asset in args.asset:
        if reporter is not None:
            reporter.note(f"{asset}: Binance 1m candles")
        counts = sync_binance(asset, start, args.end, cache_dir)
        print("Binance 1m rows:")
        for symbol, rows in counts.items():
            print(f"  {symbol}: {rows}")


if __name__ == "__main__":
    raise SystemExit(main())
