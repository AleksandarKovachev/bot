"""python -m po3bt.cfd.holdout_report --start 2020-09-28 --stop 2026-08-31 [--out DIR]

The clean test pre-registered in runs/vantage/research-notes.md ("Pre-registered clean test",
2026-12-18): five candidates chosen on Aug. 31 - Dec. 8, 2026, scored ONCE on a span no rule
has seen, pooled over NAS100ft, SP500ft and DJ30ft (each against the other two). Only bars of
the span are read, so the indicators warm up inside it. A candidate passes only if at 1x cost its
mean R is > 0 with a one-sided p < 0.05 after Holm over the five, its mean R at 2x cost is > 0,
and at 1x it beats its random-direction baseline (same setups, same stop / target distances).
Each year and each index are reported as description only.
"""

import argparse
import json
import math
import sys
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from po3bt.cfd.matrix import MatrixCfg, build_matrix_inputs, find_matrix_setups, select
from po3bt.cfd.matrix_report import _mirror, _trades, matrix_grid
from po3bt.cfd.metrics import breakdown, summary
from po3bt.cfd.pattern_report import INSTRUMENTS, SOURCE, _fmt
from po3bt.cfd.patterns import all_signal_sets, build_features, candidate_trades, load_cached_1m
from po3bt.cfd.research import baseline_signals
from po3bt.cfd.sim import simulate
from po3bt.search.evaluate import holm

CANDIDATES = {
    "P1": ("pattern", "checklist:no-filters -> 2R"),
    "P2": ("pattern", "sweep:london+smt -> 2R"),
    "M1": ("matrix", "purge mss smt:30m+ A/M market -> 2R"),
    "M2": ("matrix", "sweep smt:none A/M edge -> 2R"),
    "M3": ("matrix", "sweep smt:none A/M market -> plan"),
}
ALPHA = 0.05
COST_MULTS = (1, 2)


def in_span(frame: pd.DataFrame, start: int, stop: int) -> pd.DataFrame:
    return frame[(frame["ts"] >= start) & (frame["ts"] < stop)].reset_index(drop=True)


def verdict(avg_1x: float, avg_2x: float, avg_base: float, p_holm: float) -> bool:
    """The pre-registered rule (NaN never passes)."""
    return bool(avg_1x > 0 and p_holm < ALPHA and avg_2x > 0 and avg_1x > avg_base)


def score(results: dict[str, dict[str, pd.DataFrame]]) -> pd.DataFrame:
    """One row per candidate: its 1x / 2x / baseline numbers, the Holm p over all candidates
    and whether it passed."""
    rows = []
    for name, parts in results.items():
        one, two, base = (summary(parts[k]) for k in ("1x", "2x", "base"))
        rows.append({"candidate": name, "n_1x": one["n"], "avg_r_1x": one["avg_r"],
                     "p_1x": one["p_value"], "p_boot_1x": one.get("p_boot", math.nan),
                     "n_2x": two["n"], "avg_r_2x": two["avg_r"], "n_base": base["n"],
                     "avg_r_base": base["avg_r"]})  # fmt: skip
    table = pd.DataFrame(rows)
    p = [1.0 if math.isnan(x) else x for x in table["p_1x"]]
    table["p_holm"] = holm(p)
    table["passed"] = [verdict(r.avg_r_1x, r.avg_r_2x, r.avg_r_base, r.p_holm)
                       for r in table.itertuples()]  # fmt: skip
    return table


def run(
    data: dict[str, pd.DataFrame], costs: dict[str, float]
) -> dict[str, dict[str, pd.DataFrame]]:
    """The trades of every candidate (1x, 2x and the 1x baseline), pooled over the symbols."""
    variants = {v.key(): v for v in matrix_grid()}
    parts: dict[str, dict[str, list]] = {n: {"1x": [], "2x": [], "base": []} for n in CANDIDATES}
    patterns = {n: key for n, (kind, key) in CANDIDATES.items() if kind == "pattern"}
    matrices = {n: key for n, (kind, key) in CANDIDATES.items() if kind == "matrix"}
    for symbol, chart in data.items():
        corr = [frame for other, frame in data.items() if other != symbol]
        if patterns:
            sets = all_signal_sets(build_features(chart, corr, "index", 0.01), chart, corr,
                                   "index", 0.01)  # fmt: skip
            for mult in COST_MULTS:
                traded, cfgs = candidate_trades(sets, chart, costs[symbol] * mult)
                for name, key in patterns.items():
                    parts[name][f"{mult}x"].append(traded[key].assign(symbol=symbol))
                    if mult == 1:
                        mirrored = baseline_signals(sets[key.split(" -> ")[0]], chart)
                        base = simulate(mirrored, chart, cfgs[key]).trades
                        parts[name]["base"].append(base.assign(symbol=symbol))
        m = build_matrix_inputs(chart, corr)
        runs: dict[str, pd.DataFrame] = {}
        for name, key in matrices.items():
            variant_key, mode = key.split(" -> ")
            v = variants[variant_key]
            if v.confirm not in runs:
                runs[v.confirm] = find_matrix_setups(m, MatrixCfg(confirm=v.confirm))
            chosen = select(runs[v.confirm], v.setup, v.smt, v.phase, v.order_flow)
            for mult in COST_MULTS:
                t = _trades(chosen, v.entry, mode, chart, costs[symbol] * mult)
                parts[name][f"{mult}x"].append(t.assign(symbol=symbol))
            base = _trades(_mirror(chosen, v.entry, chart), "market", mode, chart, costs[symbol])
            parts[name]["base"].append(base.assign(symbol=symbol))
    return {name: {k: pd.concat(v, ignore_index=True).sort_values("start_ts", ignore_index=True)
                   for k, v in p.items()} for name, p in parts.items()}  # fmt: skip


def _year(trades: pd.DataFrame) -> pd.DataFrame:
    return trades.assign(year=pd.to_datetime(trades["start_ts"], unit="s", utc=True).dt.year)


def report_markdown(table: pd.DataFrame, results: dict, span: tuple[str, str], costs: dict) -> str:
    lines = [
        "# Pre-registered clean test", "",
        f"Trades starting {span[0]} to {span[1]} (UTC, end exclusive), pooled over "
        f"{', '.join(costs)}; costs {costs} (1x) and double (2x). The five candidates and the "
        "pass rule were committed before this run (runs/vantage/research-notes.md).", "",
        "| # | candidate | 1x: trades, mean R, p | Holm p | 2x mean R | baseline mean R | passed |",
        "|---|---|---|---|---|---|---|",
    ]  # fmt: skip
    for r in table.itertuples():
        lines.append(f"| {r.candidate} | `{CANDIDATES[r.candidate][1]}` | {r.n_1x}, "
                     f"{r.avg_r_1x:+.3f}, {r.p_1x:.3f} | {r.p_holm:.3f} | {r.avg_r_2x:+.3f} | "
                     f"{r.avg_r_base:+.3f} | {'yes' if r.passed else 'no'} |")  # fmt: skip
    for name, parts in results.items():
        lines += ["", f"## {name} `{CANDIDATES[name][1]}` (description only)", "",
                  f"- 1x: {_fmt(summary(parts['1x']))}", f"- 2x: {_fmt(summary(parts['2x']))}",
                  f"- baseline: {_fmt(summary(parts['base']))}", ""]  # fmt: skip
        for col, frame in (("year", _year(parts["1x"])), ("symbol", parts["1x"])):
            table_part = breakdown(frame, col)
            lines += [f"**1x by {col}**", "", "| " + " | ".join(table_part.columns) + " |",
                      "|" + "---|" * len(table_part.columns)]  # fmt: skip
            for row in table_part.itertuples(index=False):
                lines.append("| " + " | ".join(f"{v:.3f}" if isinstance(v, float) else str(v)
                                               for v in row) + " |")  # fmt: skip
            lines.append("")
    return "\n".join(lines) + "\n"


def _utc(day: str) -> int:
    return int(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m po3bt.cfd.holdout_report")
    parser.add_argument("--start", required=True)
    parser.add_argument("--stop", required=True)
    parser.add_argument("--cache", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, default=Path("runs/vantage/holdout"))
    args = parser.parse_args(argv)
    lo, hi = _utc(args.start), _utc(args.stop)
    data = {s: in_span(load_cached_1m(args.cache, SOURCE, s), lo, hi) for s in INSTRUMENTS}
    results = run(data, dict(INSTRUMENTS))
    results = {name: {k: t[(t["start_ts"] >= lo) & (t["start_ts"] < hi)] for k, t in p.items()}
               for name, p in results.items()}  # fmt: skip
    table = score(results)
    args.out.mkdir(parents=True, exist_ok=True)
    text = report_markdown(table, results, (args.start, args.stop), dict(INSTRUMENTS))
    (args.out / "report.md").write_text(text, encoding="utf-8")
    table.to_csv(args.out / "candidates.csv", index=False)
    (args.out / "summary.json").write_text(json.dumps(table.to_dict("records"), indent=2,
                                                      default=str), encoding="utf-8")  # fmt: skip
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
