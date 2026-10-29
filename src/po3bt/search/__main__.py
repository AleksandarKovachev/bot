"""python -m po3bt.search --spec PATH --run-dir DIR [--cache-dir DIR] [--workers N] [--job-file PATH]"""

import argparse
import os
import sys
from pathlib import Path

from po3bt.data.sync import CACHE_ENV, default_cache_dir
from po3bt.jobs import JobReporter
from po3bt.search.job import run_finder
from po3bt.search.paths import RUNS_ENV, default_runs_root
from po3bt.search.spec import FinderError, FinderSpec


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m po3bt.search", description=__doc__)
    parser.add_argument("--spec", type=Path, required=True, help="a FinderSpec JSON file")
    parser.add_argument("--run-dir", type=Path, required=True, help="where report.json goes")
    parser.add_argument(
        "--cache-dir", type=Path, help=f"default: ${CACHE_ENV} if set, else ./data"
    )
    parser.add_argument(
        "--runs-root",
        type=Path,
        help=f"holds search/cache, the backtested bets shared by finder runs; "
        f"default: ${RUNS_ENV} if set, else <repo>/runs",
    )
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    parser.add_argument("--job-file", type=Path, help="job state file to report progress to")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    reporter = JobReporter(args.job_file) if args.job_file else None
    try:
        spec = FinderSpec.from_json(args.spec.read_text(encoding="utf-8"))
        run_finder(
            spec,
            args.cache_dir or default_cache_dir(),
            args.run_dir,
            args.runs_root or default_runs_root(),
            workers=args.workers,
            reporter=reporter,
        )
    except FinderError as error:
        print(error, file=sys.stderr)
        if reporter is not None:
            reporter.fail(str(error))
        return 1
    except Exception as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        if reporter is not None:
            reporter.fail(f"{type(error).__name__}: {error}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
