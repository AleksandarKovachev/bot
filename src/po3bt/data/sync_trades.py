import argparse
import secrets
import sys
from collections.abc import Iterable, Sequence
from datetime import datetime, timezone
from pathlib import Path

from po3bt import jobs
from po3bt.data.polymarket import FetchError, PolymarketClient
from po3bt.data.sync import (
    BINANCE_SYMBOLS,
    CACHE_ENV,
    DURATIONS,
    default_cache_dir,
    progress_printer,
    sync_trades,
)
from po3bt.jobs import JobReporter


class FinderRunning(jobs.JobBusy):
    """A strategy finder of the market runs: its data must not change under the search."""


FINDER_RUNNING = (
    "A strategy finder run of this market is running. Sync when it is done: a sync now "
    "would change the data under the search."
)


def launch_job(
    asset: str, duration: str, slugs: Iterable[str], cache_dir: Path, jobs_dir: Path
) -> jobs.JobState:
    """Start this CLI as a background job for the slugs, which go into a file in jobs_dir.

    Raises FinderRunning when a strategy finder of the market runs, and jobs.JobBusy, after
    removing that file, when a trades sync of the market runs.
    The one launcher of the Backtest page and the strategy finder.
    """
    jobs_dir.mkdir(parents=True, exist_ok=True)
    finder = jobs.market_lock("finder", asset, duration)
    if jobs.running_holder(jobs.list_jobs(jobs_dir), {finder}):
        raise FinderRunning(finder)
    stamp = f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"
    slugs_file = jobs_dir / f"{stamp}-slugs.txt"
    slugs_file.write_text("".join(f"{slug}\n" for slug in slugs))
    argv = [
        "-m", "po3bt.data.sync_trades",
        "--asset", asset,
        "--duration", duration,
        "--slugs-file", str(slugs_file),
        "--cache-dir", str(cache_dir),
    ]  # fmt: skip
    try:
        return jobs.start_job(
            "trades", argv, jobs_dir, lock=jobs.market_lock("trades", asset, duration)
        )
    except BaseException:
        slugs_file.unlink(missing_ok=True)
        raise


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m po3bt.data.sync_trades",
        description="Download Polymarket taker trades of already-synced markets into the cache.",
    )
    parser.add_argument("--asset", required=True, choices=sorted(BINANCE_SYMBOLS))
    parser.add_argument("--duration", required=True, choices=DURATIONS)
    parser.add_argument("--slugs-file", required=True, type=Path, help="one market slug per line")
    parser.add_argument(
        "--cache-dir", type=Path, help=f"default: ${CACHE_ENV} if set, else ./data"
    )
    parser.add_argument("--job-file", type=Path, help="report progress to this job file")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    cache_dir = args.cache_dir or default_cache_dir()
    reporter = JobReporter(args.job_file) if args.job_file else None

    try:
        lines = args.slugs_file.read_text().splitlines()
        slugs = [line.strip() for line in lines if line.strip()]
        report = sync_trades(
            args.asset,
            args.duration,
            slugs,
            cache_dir,
            PolymarketClient(),
            progress=progress_printer(args.asset, args.duration, reporter),
        )
    except FetchError as exc:
        print(f"Trades sync aborted, rerun to resume: {exc}", file=sys.stderr)
        if reporter is not None:
            reporter.fail(str(exc))
        return 1
    except Exception as exc:  # e.g. a cache file another process holds: the job must say so
        print(f"Trades sync failed, rerun to resume: {type(exc).__name__}: {exc}", file=sys.stderr)
        if reporter is not None:
            reporter.fail(f"{type(exc).__name__}: {exc}")
        return 2
    print(report)
    if report.failed:
        print(
            f"WARNING: {report.failed} slugs were refused by the API and not stored; "
            "they are retried on the next sync (failed).",
            file=sys.stderr,
        )
    if reporter is not None:
        reporter.finish()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
