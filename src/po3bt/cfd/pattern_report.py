"""python -m po3bt.cfd.pattern_report [--cache data] [--out DIR] [--cost-mult 1]

Runs every pattern family of po3bt.cfd.patterns on the cached Vantage indices (NAS100ft, SP500ft,
DJ30ft, each against the other two) and writes report.md, candidates.csv and oos_trades.csv:

- pooled: the same rules on all three, the trades of one candidate together. A pattern that works
  should work on all three; pooling also triples the sample.
- the walk-forward picks one candidate per week from everything before it (the honest number),
  next to a random-direction baseline with the same entries and stop distances;
- the last 4 weeks are locked: the overall final pick is scored there once. The per-family table
  scores each family's own pick there too (one look per family: exploratory, not a test);
- p_holm / p_bh adjust each candidate's one-sided t-test for the number of candidates.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from po3bt.cfd.metrics import summary
from po3bt.cfd.patterns import all_signal_sets, build_features, candidate_trades, load_cached_1m
from po3bt.cfd.research import baseline_signals, evaluate_trades
from po3bt.cfd.sim import simulate

# Round-trip cost in price units: 1.70 is the user's MT5 spread observation on NAS100ft; the
# others are the same share of the price (about 0.006 %).
INSTRUMENTS = {"NAS100ft": 1.70, "SP500ft": 0.45, "DJ30ft": 3.0}
SOURCE = "vantage"
SHOWN = ("n", "win_rate", "avg_r", "total_r", "profit_factor", "max_drawdown_r", "p_value")


def _between(trades: pd.DataFrame, lo: int, hi: int) -> pd.DataFrame:
    return trades[(trades["start_ts"] >= lo) & (trades["start_ts"] < hi)]


def run(
    data: dict[str, pd.DataFrame], costs: dict[str, float], holdout_weeks: int = 4
) -> dict:
    """data: 1m candles per symbol (each traded against the others); costs per symbol."""
    per = {}
    for symbol, chart in data.items():
        corr = [frame for other, frame in data.items() if other != symbol]
        features = build_features(chart, corr, "index", 0.01)
        sets = all_signal_sets(features, chart, corr, "index", 0.01)
        trades, cfgs = candidate_trades(sets, chart, costs[symbol])
        per[symbol] = (trades, sets, cfgs)
    symbols = list(data)
    keys = list(per[symbols[0]][0])
    start = min(int(frame["ts"].iloc[0]) for frame in data.values())
    stop = max(int(frame["ts"].iloc[-1]) for frame in data.values()) + 60
    pooled = {
        key: pd.concat([per[s][0][key].assign(symbol=s) for s in symbols], ignore_index=True)
        .sort_values("start_ts", kind="stable", ignore_index=True)
        for key in keys
    }
    overall = evaluate_trades(pooled, start, stop, holdout_weeks)
    holdout_start = overall.holdout_span[0]

    def baseline(key: str) -> dict:
        name = key.split(" -> ")[0]
        parts = [simulate(baseline_signals(per[s][1][name], data[s]), data[s], per[s][2][key])
                 .trades for s in symbols]  # fmt: skip
        return summary(_between(pd.concat(parts, ignore_index=True), start, holdout_start))

    table = overall.candidates.copy()
    for s in symbols:
        table[f"avg_r_{s}"] = [summary(_between(per[s][0][k], start, holdout_start))["avg_r"]
                               for k in table["strategy"]]  # fmt: skip
    table["family"] = table["strategy"].str.split(":").str[0]
    families = {}
    for family, rows in table.groupby("family", sort=False):
        ev = evaluate_trades({k: pooled[k] for k in rows["strategy"]}, start, stop, holdout_weeks)
        families[family] = {"oos": ev.oos, "final_pick": ev.final_pick, "holdout": ev.holdout,
                            "baseline": baseline(ev.final_pick) if ev.final_pick else None}  # fmt: skip
    each = {}
    for s in symbols:
        ev = evaluate_trades(per[s][0], start, stop, holdout_weeks)
        each[s] = {"oos": ev.oos, "final_pick": ev.final_pick, "holdout": ev.holdout}
    return {
        "span": (start, stop), "holdout_span": overall.holdout_span, "costs": costs,
        "candidates": table, "oos": overall.oos, "oos_trades": overall.oos_trades,
        "walk_forward": overall.walk_forward, "final_pick": overall.final_pick,
        "holdout": overall.holdout,
        "baseline": baseline(overall.final_pick) if overall.final_pick else None,
        "families": families, "instruments": each,
    }  # fmt: skip


def _day(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def _fmt(stats: dict | None) -> str:
    if not stats:
        return "-"
    return f"{stats['n']} trades, win {stats['win_rate']:.0%}, avg {stats['avg_r']:+.3f} R, " \
           f"total {stats['total_r']:+.1f} R, p {stats['p_value']:.3f}"  # fmt: skip


def report_markdown(result: dict) -> str:
    lo, hi = result["span"]
    h_lo, _ = result["holdout_span"]
    table = result["candidates"]
    lines = [
        "# Pattern research on the Vantage indices", "",
        f"Data: 1m bars {_day(lo)} to {_day(hi - 60)} (UTC); locked holdout from {_day(h_lo)}.",
        f"Costs (round trip, price units): {result['costs']}. {len(table)} candidates, the same "
        "rules on NAS100ft, SP500ft and DJ30ft (each against the other two), pooled.", "",
        "## The honest numbers (pooled)", "",
        f"- Walk-forward out of sample: {_fmt(result['oos'])}",
        f"- Random-direction baseline (final pick's entries and stops): {_fmt(result['baseline'])}",
        f"- Final pick: `{result['final_pick']}`; locked holdout: {_fmt(result['holdout'])}", "",
        "## Each family's own pick (exploratory: one holdout look per family)", "",
        "| family | pick | walk-forward OOS | baseline | holdout |", "|---|---|---|---|---|",
    ]  # fmt: skip
    for family, f in result["families"].items():
        lines.append(f"| {family} | `{f['final_pick']}` | {_fmt(f['oos'])} | {_fmt(f['baseline'])} "
                     f"| {_fmt(f['holdout'])} |")  # fmt: skip
    lines += ["", "## Each instrument alone", "", "| instrument | pick | OOS | holdout |",
              "|---|---|---|---|"]  # fmt: skip
    for s, e in result["instruments"].items():
        lines.append(f"| {s} | `{e['final_pick']}` | {_fmt(e['oos'])} | {_fmt(e['holdout'])} |")
    per_sym = [c for c in table.columns if c.startswith("avg_r_")]
    lines += ["", "## Candidates on the training span (top 20 by avg R)", "",
              "| candidate | n | win | avg R | total R | p | Holm | BH | "
              + " | ".join(c[6:] for c in per_sym) + " |",
              "|---|---|---|---|---|---|---|---|" + "---|" * len(per_sym)]  # fmt: skip
    top = table[table["n"] > 0].sort_values("avg_r", ascending=False).head(20)
    for r in top.itertuples(index=False):
        rd = r._asdict()
        cells = " | ".join(f"{rd[c]:+.2f}" if pd.notna(rd[c]) else "-" for c in per_sym)
        lines.append(f"| `{r.strategy}` | {r.n} | {r.win_rate:.0%} | {r.avg_r:+.3f} | "
                     f"{r.total_r:+.1f} | {r.p_value:.3f} | {r.p_holm:.2f} | {r.p_bh:.2f} | "
                     f"{cells} |")  # fmt: skip
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m po3bt.cfd.pattern_report")
    parser.add_argument("--cache", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, default=Path("runs/vantage/patterns"))
    parser.add_argument("--cost-mult", type=float, default=1.0)
    parser.add_argument("--holdout-weeks", type=int, default=4)
    args = parser.parse_args(argv)
    data = {s: load_cached_1m(args.cache, SOURCE, s) for s in INSTRUMENTS}
    costs = {s: c * args.cost_mult for s, c in INSTRUMENTS.items()}
    result = run(data, costs, args.holdout_weeks)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "report.md").write_text(report_markdown(result), encoding="utf-8")
    result["candidates"].to_csv(args.out / "candidates.csv", index=False)
    result["oos_trades"].to_csv(args.out / "oos_trades.csv", index=False)
    summary_json = {k: result[k] for k in ("span", "holdout_span", "costs", "oos", "final_pick",
                                           "holdout", "baseline", "families", "instruments")}
    (args.out / "summary.json").write_text(json.dumps(summary_json, indent=2, default=str),
                                           encoding="utf-8")  # fmt: skip
    print(report_markdown(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
