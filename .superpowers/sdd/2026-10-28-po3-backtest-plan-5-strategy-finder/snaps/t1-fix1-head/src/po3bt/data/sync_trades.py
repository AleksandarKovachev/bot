import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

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
    lines = args.slugs_file.read_text().splitlines()
    slugs = [line.strip() for line in lines if line.strip()]
    reporter = JobReporter(args.job_file) if args.job_file else None

    try:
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
