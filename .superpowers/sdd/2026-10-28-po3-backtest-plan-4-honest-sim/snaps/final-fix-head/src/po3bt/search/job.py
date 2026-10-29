"""The strategy finder job: sample configurations, backtest them, walk forward, write the report."""

import json
import math
import sys
from pathlib import Path

import pandas as pd

from po3bt.data.coverage import (
    COVERAGE_MIN,
    COVERAGE_MIN_TEXT,
    NO_CLOSED_WINDOW,
    coverage_by_month,
    floor_pct,
    range_share,
)
from po3bt.data.store import data_stamp, load_markets, load_trade_slugs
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
from po3bt.settings import BacktestSettings
from po3bt.stats import runlog

MIN_FOLDS = 3
# The bet columns the selection, the walk-forward and the report read: filters (entry,
# session), scores and summaries (start_ts, won, entry, fee_ps, pnl, stake) and the +1¢ check
# (fee_rate, fee_exponent). Reading only these keeps the parent's memory down.
FINDER_COLUMNS = (
    "start_ts", "won", "entry", "fee_ps", "pnl", "stake", "session", "fee_rate", "fee_exponent",
)  # fmt: skip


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
    if math.isnan(share):
        raise FinderError(NO_CLOSED_WINDOW)
    if share < COVERAGE_MIN:
        raise FinderError(f"Only {floor_pct(share)} of the range is synced; sync it first.")
    if spec.fill == "trades":
        _require_trades(cache_dir, spec, start)
    holdout = holdout_start(spec)
    folds = make_folds(start, holdout)
    if len(folds) < MIN_FOLDS:
        raise FinderError(f"need at least {MIN_FOLDS} folds before the holdout, got {len(folds)}")

    step("sampling")
    configs = sample_configs(spec)
    settings_by_hash = {s.settings_hash(): s for s in configs}

    stamp = data_stamp(cache_dir, spec.asset, spec.duration)
    if spec.fill != "trades":  # a quote fill never reads the trades, so a trades sync keeps
        stamp = (*stamp[:2], 0, 0)  # the cached bets
    bets_dir = bets_cache_dir(runs_root, spec.asset, spec.duration, stamp)
    paths = run_configs(
        configs,
        cache_dir,
        bets_dir,
        workers=workers,
        progress=lambda done, total: step(f"backtests {done}/{total}", done, total),
        status=step,
    )

    step("walk-forward")
    bets_by_hash = {
        digest: pd.read_parquet(path, columns=list(FINDER_COLUMNS))
        for digest, path in paths.items()
    }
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
    _log_tried(configs, run_dir / "report.md")
    if reporter is not None:
        reporter.finish("done")
    return report


def _log_tried(configs: list[BacktestSettings], report_path: Path) -> None:
    # every configuration the search scored is one more try on this data, so the Backtest
    # page's "configurations tried" count includes them (it counts each config key once)
    path = runlog.default_path()
    try:
        for s in configs:
            runlog.append(path, s, {}, report_path=str(report_path))
    except OSError as error:
        print(f"could not log the configurations tried to {path}: {error!r}", file=sys.stderr)


def _require_trades(cache_dir: Path, spec: FinderSpec, start: int) -> None:
    # without its trades a window is skipped as no_trades: the search would read "no edge"
    markets = load_markets(cache_dir, spec.asset, spec.duration)
    in_range = markets[(markets["start_ts"] >= start) & (markets["start_ts"] < spec.end_ts)]
    slugs = set(in_range["slug"])
    synced = load_trade_slugs(cache_dir, spec.asset, spec.duration)
    share = len(slugs & synced) / len(slugs) if slugs else 0.0
    if share < COVERAGE_MIN:
        raise FinderError(
            f"Only {floor_pct(share)} of the range's markets have synced trades "
            f"(minimum {COVERAGE_MIN_TEXT}). "
            "Sync real trades first (Verify with real trades, or the trades sync CLI)."
        )
