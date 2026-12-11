"""python -m po3bt.cfd --config config/cfd.json [--out DIR]

Loads OANDA or MT5 1m candles of one instrument and its correlates (cached under cache_dir), runs the
config's strategy grid through po3bt.cfd.research and prints the honest numbers first: the
walk-forward out-of-sample result next to the random-direction baseline, then the locked
holdout, then the candidates with their multiple-testing adjusted p-values. With
"mode": "checklist" it runs the 90-minute Purge -> SMT -> MSS setup (po3bt.cfd.setup) instead
and prints its funnel, its trades in R and their breakdowns. OANDA_TOKEN holds the API token
for OANDA; MT5 reads the currently logged-in desktop terminal.
"""

import argparse
import itertools
import json
import math
import os
import sys
import time
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path

from po3bt.cfd.data import load_mt5_1m, load_oanda_1m
from po3bt.cfd.metrics import breakdown
from po3bt.cfd.metrics import summary as r_summary
from po3bt.cfd.setup import SetupCfg, SetupResult, build_inputs, find_setups
from po3bt.cfd.research import ResearchReport, Strategy, research, tf_frames
from po3bt.cfd.sim import TradeCfg
from po3bt.data.bars import ALL_TF_SECONDS
from po3bt.live.feeds import FeedError, MetaTrader5Feed, OandaFeed
from po3bt.signals.smt_signal import SmtCfg

SHOWN = (
    "n", "win_rate", "avg_r", "total_r", "profit_factor", "max_drawdown_r", "p_value", "p_boot",
)  # fmt: skip


def _ts(day: str) -> int:
    return int(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())


def strategies_of(cfg: dict) -> list[Strategy]:
    grid = cfg["grid"]
    cycles = frozenset(cfg.get("cycles", ("30M", "90M", "AM/PM", "SESS", "D", "W")))
    hold = int(float(grid.get("max_hold_hours", 4)) * 3600)
    out = []
    for tfs, rule, state, bias, target in itertools.product(
        grid["tf_sets"], grid.get("rules", ["any"]), grid.get("states", ["new"]),
        grid.get("bias_tfs", [None]), grid.get("targets", [{"target": "rr", "target_r": 2}]),
    ):  # fmt: skip
        if rule == "all" and len(tfs) == 1:
            continue  # the same as "any"
        if bias is not None and ALL_TF_SECONDS[bias] <= max(ALL_TF_SECONDS[tf] for tf in tfs):
            continue  # a bias must be above every signal timeframe
        trade = TradeCfg(
            target=target.get("target", "rr"),
            target_r=float(target.get("target_r", 2.0)),
            stop_buffer=float(grid.get("stop_buffer", 0.0)),
            max_hold_s=hold,
            cost=float(cfg.get("cost", 0.0)),
            min_risk=float(grid.get("min_risk", 0.0)),
            max_cost_r=float(grid.get("max_cost_r", 0.25)),
        )
        smt = SmtCfg(cycles=cycles, state=state, min_corr=int(grid.get("min_corr", 1)))
        out.append(Strategy(tuple(tfs), rule, 1, smt, bias, trade))
    return out


def _row(name: str, stats: dict) -> str:
    def fmt(value):
        if isinstance(value, float):
            return "nan" if math.isnan(value) else f"{value:.3f}"
        return str(value)

    return f"{name:28} " + "  ".join(f"{key}={fmt(stats[key])}" for key in SHOWN)


def print_report(report: ResearchReport) -> None:
    print("== walk-forward out-of-sample (the honest number) ==")
    print(_row("SMT strategy (oos)", report.oos))
    print(_row("random-direction baseline", report.baseline))
    print(f"\n== locked holdout, final pick: {report.final_pick} ==")
    print(_row("holdout", report.holdout))
    print("\n== candidates on the training span (top 15 by avg_r) ==")
    table = report.candidates.sort_values("avg_r", ascending=False).head(15)
    for row in table.itertuples(index=False):
        print(f"{row.strategy:60} n={row.n:4} avg_r={row.avg_r:7.3f} p={row.p_value:.4f} "
              f"holm={row.p_holm:.4f} bh={row.p_bh:.4f}")  # fmt: skip
    tried = len(report.candidates)
    print(f"\n{tried} candidates tried; a p below 0.05 means little before Holm / BH.")


def print_checklist(result: SetupResult) -> None:
    print("== 90-minute setup funnel ==")
    print("  ".join(f"{k}={v}" for k, v in result.funnel.items()))
    setups = result.setups
    for (status, reason), n in setups.groupby(["status", "reason"]).size().items():
        print(f"  {status:9} {reason or '-':12} {n}")
    filled = setups[setups["status"] == "filled"]
    print()
    print(_row("filled setups", r_summary(filled)))
    for column in ("label", "smt_cycles", "confirm", "entry_kind", "exit_reason"):
        print(f"\n-- by {column} --")
        print(breakdown(filled, column).to_string(index=False))
    print(f"\n{len(filled)} trades; trust the numbers only after about 100.")


def run_checklist(cfg: dict, chart, corr, out: Path | None) -> int:
    inverted = [bool(c.get("inverted", False)) for c in cfg["correlates"]]
    options = dict(cfg.get("checklist", {}))
    tf = options.pop("tf", "5m")
    for key in ("labels", "confirm"):
        if key in options:
            options[key] = tuple(options[key])
    setup_cfg = SetupCfg(cost=float(cfg.get("cost", 0.0)), **options)
    inputs, gaps = build_inputs(chart, corr, tf, cfg.get("kind", "other"), float(cfg["mintick"]),
                                float(cfg.get("tolerance_pct", 0.0)), inverted,
                                setup_cfg.swing_n)  # fmt: skip
    result = find_setups(inputs, gaps, chart, setup_cfg)
    print_checklist(result)
    if out:
        out.mkdir(parents=True, exist_ok=True)
        result.setups.to_csv(out / "setups.csv", index=False)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m po3bt.cfd")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument(
        "--out", type=Path, help="write candidates.csv, oos_trades.csv, report.json (setups.csv)"
    )
    args = parser.parse_args(argv)
    cfg = json.loads(args.config.read_text(encoding="utf-8"))
    feed_name = cfg.get("feed", "oanda")
    if feed_name == "oanda":
        token = os.environ.get("OANDA_TOKEN")
        if not token:
            print("OANDA_TOKEN is not set", file=sys.stderr)
            return 2
        feed = OandaFeed(token, cfg.get("oanda_env", "practice"))
        load_1m = load_oanda_1m
    elif feed_name == "mt5":
        try:
            feed = MetaTrader5Feed(cfg.get("mt5_path"),
                                   server_clock=cfg.get("mt5_server_clock", "ny+7"))  # fmt: skip
        except FeedError as exc:
            print(f"feed: {exc}", file=sys.stderr)
            return 2
        load_1m = load_mt5_1m
    else:
        print(f"unknown feed {feed_name!r}; expected 'oanda' or 'mt5'", file=sys.stderr)
        return 2
    start, end = _ts(cfg["start"]), _ts(cfg["end"])
    cache = Path(cfg.get("cache_dir", "data"))
    now = time.time()
    try:
        chart = load_1m(feed, cfg["symbol"], start, end, cache, now)
        corr = [load_1m(feed, c["symbol"], start, end, cache, now) for c in cfg["correlates"]]
    except FeedError as exc:
        print(f"feed: {exc}", file=sys.stderr)
        return 2
    if cfg.get("mode", "smt") == "checklist":
        return run_checklist(cfg, chart, corr, args.out)
    strategies = strategies_of(cfg)
    tfs = sorted({tf for s in strategies for tf in (*s.tfs, *([s.bias_tf] if s.bias_tf else []))},
                 key=ALL_TF_SECONDS.__getitem__)  # fmt: skip
    cycles = frozenset(cfg.get("cycles", ("30M", "90M", "AM/PM", "SESS", "D", "W")))
    inverted = [bool(c.get("inverted", False)) for c in cfg["correlates"]]
    frames = tf_frames(chart, corr, tfs, cycles, cfg.get("kind", "other"), float(cfg["mintick"]),
                       float(cfg.get("tolerance_pct", 0.0)), inverted)  # fmt: skip
    report = research(strategies, frames, chart, int(cfg.get("holdout_weeks", 4)))
    print_report(report)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        report.candidates.to_csv(args.out / "candidates.csv", index=False)
        report.oos_trades.to_csv(args.out / "oos_trades.csv", index=False)
        summary = {"oos": report.oos, "baseline": report.baseline, "holdout": report.holdout,
                   "final_pick": report.final_pick,
                   "holdout_span": report.holdout_span}  # fmt: skip
        text = json.dumps(summary, indent=2, default=str)
        (args.out / "report.json").write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
