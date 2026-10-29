"""The strategy finder job: sample configurations, backtest them, walk forward, write the report."""

import json
import math
from pathlib import Path

import pandas as pd

from po3bt.data.coverage import COVERAGE_MIN, coverage_by_month, range_share
from po3bt.data.store import data_stamp
from po3bt.jobs import JobReporter
from po3bt.search.evaluate import (
    baseline_candidates,
    candidates,
    make_folds,
    recommend,
    walk_forward,
)
from po3bt.search.report import build_report, write_finder_markdown, write_json
from po3bt.search.runner import bets_cache_dir, run_configs
from po3bt.search.space import sample_configs
from po3bt.search.spec import FinderError, FinderSpec, effective_start, holdout_start

MIN_FOLDS = 3


def run_finder(
    spec: FinderSpec,
    cache_dir: Path,
    run_dir: Path,
    runs_root: Path,
    workers: int = 1,
    reporter: JobReporter | None = None,
) -> dict:
    """Run the finder for spec, write spec.json, report.json and report.md to run_dir and
    return the report."""

    def step(message: str, done: int = 0, total: int = 0) -> None:
        if reporter is not None:
            reporter.progress(done, total, message)

    step("coverage")
    try:
        start = effective_start(spec)
    except ValueError as error:
        raise FinderError(str(error)) from error
    share = range_share(
        coverage_by_month(cache_dir, spec.asset, spec.duration, start, spec.end_ts)
    )
    if share < COVERAGE_MIN:
        raise FinderError(f"Only {_floor_pct(share)} of the range is synced; sync it first.")
    holdout = holdout_start(spec)
    folds = make_folds(start, holdout)
    if len(folds) < MIN_FOLDS:
        raise FinderError(f"need at least {MIN_FOLDS} folds before the holdout, got {len(folds)}")

    step("sampling")
    configs = sample_configs(spec)
    settings_by_hash = {s.settings_hash(): s for s in configs}

    stamp = data_stamp(cache_dir, spec.asset, spec.duration)
    bets_dir = bets_cache_dir(runs_root, spec.asset, spec.duration, stamp)
    paths = run_configs(
        configs,
        cache_dir,
        bets_dir,
        workers=workers,
        progress=lambda done, total: step(f"backtests {done}/{total}", done, total),
    )

    step("walk-forward")
    bets_by_hash = {digest: pd.read_parquet(path) for digest, path in paths.items()}
    cands = candidates(bets_by_hash, holdout, profile=spec.profile)
    baseline_cands = baseline_candidates(bets_by_hash, settings_by_hash, holdout)
    wf = walk_forward(cands, folds, spec.min_bets_per_fold, spec.profile)
    recommendation = recommend(cands, len(folds), spec.min_bets_per_fold, spec.profile)

    step("report")
    report = build_report(
        spec, settings_by_hash, cands, folds, wf, recommendation, baseline_cands
    )
    report["bets_dir"] = str(bets_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    write_json(run_dir / "spec.json", json.loads(spec.to_json()))
    write_json(run_dir / "report.json", report)
    write_finder_markdown(run_dir, report)
    if reporter is not None:
        reporter.finish("done")
    return report


def _floor_pct(share: float) -> str:
    # floor, so 94.96% never reads as 95.0% next to the 95% minimum
    return f"{math.floor(share * 1000) / 10:.1f}%"
