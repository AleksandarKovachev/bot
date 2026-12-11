"""python -m po3bt.cfd.matrix_report [--cache data] [--out DIR] [--cost-mult 1]

The two setups of po3bt.cfd.matrix (Purge & Revert, Sweep Reversal) in every variant of
matrix_grid(), on 1m bars of the cached Vantage indices (each against the other two), traded two
ways: the indicator's own plan (half at T1, the stop of the rest to the entry, the rest at T2;
everything at T1 when there is no T2) and a plain 2R target. Scored like po3bt.cfd.pattern_report:
pooled over the three indices, walk-forward, a locked 4-week holdout scored once for the overall
pick (and once per setup type: exploratory), a random-direction baseline with the same distances
and Holm / BH over every candidate. The final pick is broken down by cycle, phase, macro, SMT,
side and index on the training span only.
"""

import argparse
import json
import math
import sys
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from po3bt.cfd.matrix import build_matrix_inputs, find_matrix_setups, matrix_grid
from po3bt.cfd.metrics import breakdown, summary
from po3bt.cfd.pattern_report import INSTRUMENTS, SOURCE, _fmt
from po3bt.cfd.patterns import load_cached_1m
from po3bt.cfd.research import evaluate_trades
from po3bt.cfd.setup import SetupCfg, manage_trade
from po3bt.cfd.sim import TradeCfg, simulate

MAX_HOLD_S = 4 * 3600
TAGS = ("label", "phase", "macro", "smt")


def _plan_trades(setups: pd.DataFrame, candles: pd.DataFrame, cost: float) -> pd.DataFrame:
    cfg = SetupCfg(cost=cost, t1_share=0.5, max_hold_s=MAX_HOLD_S)
    rows = []
    for s in setups.itertuples(index=False):
        t = manage_trade(int(s.dir), int(s.decision_ts), None, s.extreme, s.t1, s.t2, candles, cfg)
        if t.get("status") == "filled":
            rows.append({"start_ts": t["start_ts"], "r": t["r"], "dir": int(s.dir),
                         "exit_reason": t["exit_reason"],
                         **{tag: getattr(s, tag) for tag in TAGS}})  # fmt: skip
    return pd.DataFrame(rows, columns=["start_ts", "r", "dir", "exit_reason", *TAGS])


def _rr_trades(setups: pd.DataFrame, candles: pd.DataFrame, cost: float) -> pd.DataFrame:
    sig = setups.assign(dr_low=math.nan, dr_range=math.nan, tfs=setups["setup"],
                        cycles=setups["label"])  # fmt: skip
    cfg = TradeCfg(target="rr", target_r=2.0, max_hold_s=MAX_HOLD_S, cost=cost)
    trades = simulate(sig, candles, cfg).trades
    tags = setups.set_index("decision_ts")[list(TAGS)]
    # simulate starts each trade at the decision's entry candle: the same ts as the decision.
    return trades.join(tags[~tags.index.duplicated()], on="start_ts")


def _mirror(setups: pd.DataFrame, candles: pd.DataFrame, seed: int = 0) -> pd.DataFrame:
    # Random directions, the stop and both targets at the same distances from the entry.
    if len(setups) == 0:
        return setups
    ts = candles["ts"].to_numpy(dtype=np.int64)
    i = np.minimum(np.searchsorted(ts, setups["decision_ts"].to_numpy(dtype=np.int64)), len(ts) - 1)
    entry = candles["open"].to_numpy(dtype=float)[i]
    d = np.random.default_rng(seed).choice([-1, 1], size=len(setups))
    def far(col):
        return entry + d * np.abs(setups[col].to_numpy(dtype=float) - entry)
    return setups.assign(dir=d, extreme=entry - d * np.abs(entry - setups["extreme"]),
                         t1=far("t1"), t2=far("t2"))  # fmt: skip


MODES = {"plan": _plan_trades, "2R": _rr_trades}


def _between(trades: pd.DataFrame, lo: int, hi: int) -> pd.DataFrame:
    return trades[(trades["start_ts"] >= lo) & (trades["start_ts"] < hi)]


def run(data: dict[str, pd.DataFrame], costs: dict[str, float], holdout_weeks: int = 4) -> dict:
    grid = matrix_grid()
    per: dict[str, dict] = {}
    for symbol, chart in data.items():
        corr = [frame for other, frame in data.items() if other != symbol]
        m = build_matrix_inputs(chart, corr)
        sets = {cfg.key(): find_matrix_setups(m, cfg) for cfg in grid}
        trades = {f"{key} -> {mode}": fn(setups, chart, costs[symbol])
                  for key, setups in sets.items() for mode, fn in MODES.items()}  # fmt: skip
        per[symbol] = {"sets": sets, "trades": trades}
    symbols = list(data)
    keys = list(per[symbols[0]]["trades"])
    start = min(int(f["ts"].iloc[0]) for f in data.values())
    stop = max(int(f["ts"].iloc[-1]) for f in data.values()) + 60
    pooled = {k: pd.concat([per[s]["trades"][k].assign(symbol=s) for s in symbols],
                           ignore_index=True).sort_values("start_ts", ignore_index=True)
              for k in keys}  # fmt: skip
    overall = evaluate_trades(pooled, start, stop, holdout_weeks)
    h_lo = overall.holdout_span[0]

    def baseline(key: str) -> dict:
        name, mode = key.split(" -> ")
        parts = [MODES[mode](_mirror(per[s]["sets"][name], data[s]), data[s], costs[s])
                 for s in symbols]  # fmt: skip
        return summary(_between(pd.concat(parts, ignore_index=True), start, h_lo))

    table = overall.candidates.copy()
    for s in symbols:
        table[f"avg_r_{s}"] = [summary(_between(per[s]["trades"][k], start, h_lo))["avg_r"]
                               for k in table["strategy"]]  # fmt: skip
    table["family"] = table["strategy"].str.split(" ").str[0]
    families = {}
    for family, rows in table.groupby("family", sort=False):
        ev = evaluate_trades({k: pooled[k] for k in rows["strategy"]}, start, stop, holdout_weeks)
        base = baseline(ev.final_pick) if ev.final_pick else None
        families[family] = {"oos": ev.oos, "final_pick": ev.final_pick, "holdout": ev.holdout,
                            "baseline": base}  # fmt: skip
    pick = overall.final_pick
    tags = {}
    if pick:
        train = _between(pooled[pick], start, h_lo).assign(
            side=lambda t: np.where(t["dir"] > 0, "long", "short"))  # fmt: skip
        tags = {col: breakdown(train, col) for col in (*TAGS, "side", "symbol")}
    return {
        "span": (start, stop), "holdout_span": overall.holdout_span, "costs": costs,
        "candidates": table, "oos": overall.oos, "oos_trades": overall.oos_trades,
        "final_pick": pick, "holdout": overall.holdout,
        "baseline": baseline(pick) if pick else None, "families": families, "tags": tags,
        "counts": {s: {k: len(v) for k, v in per[s]["sets"].items()} for s in symbols},
    }  # fmt: skip


def _table(frame: pd.DataFrame) -> list[str]:
    def cell(v):
        return f"{v:.3f}" if isinstance(v, float) else str(v)

    head = "| " + " | ".join(frame.columns) + " |"
    rule = "|" + "---|" * len(frame.columns)
    return [head, rule, *("| " + " | ".join(cell(v) for v in row) + " |"
                          for row in frame.itertuples(index=False))]  # fmt: skip


def _day(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def report_markdown(result: dict) -> str:
    lo, hi = result["span"]
    table = result["candidates"]
    lines = [
        "# The Matrix setups (Purge & Revert, Sweep Reversal) on the Vantage indices", "",
        f"1m bars {_day(lo)} to {_day(hi - 60)} (UTC); locked holdout from "
        f"{_day(result['holdout_span'][0])}. Costs: {result['costs']}. {len(table)} candidates "
        "(36 setup variants x the indicator's T1 / T2 plan or 2R), pooled over the three indices.",
        "", "## The honest numbers (pooled)", "",
        f"- Walk-forward out of sample: {_fmt(result['oos'])}",
        f"- Random-direction baseline (final pick, same distances): {_fmt(result['baseline'])}",
        f"- Final pick: `{result['final_pick']}`; locked holdout: {_fmt(result['holdout'])}", "",
        "## Each setup type's own pick (exploratory: one holdout look each)", "",
        "| setup | pick | walk-forward OOS | baseline | holdout |", "|---|---|---|---|---|",
    ]  # fmt: skip
    for family, f in result["families"].items():
        lines.append(f"| {family} | `{f['final_pick']}` | {_fmt(f['oos'])} | {_fmt(f['baseline'])} "
                     f"| {_fmt(f['holdout'])} |")  # fmt: skip
    per_sym = [c for c in table.columns if c.startswith("avg_r_")]
    lines += ["", "## Candidates on the training span (top 25 by avg R)", "",
              "| candidate | n | win | avg R | total R | p | Holm | BH | "
              + " | ".join(c[6:] for c in per_sym) + " |",
              "|---|---|---|---|---|---|---|---|" + "---|" * len(per_sym)]  # fmt: skip
    for r in table[table["n"] > 0].sort_values("avg_r", ascending=False).head(25).itertuples():
        rd = r._asdict()
        cells = " | ".join(f"{rd[c]:+.2f}" if pd.notna(rd[c]) else "-" for c in per_sym)
        lines.append(f"| `{r.strategy}` | {r.n} | {r.win_rate:.0%} | {r.avg_r:+.3f} | "
                     f"{r.total_r:+.1f} | {r.p_value:.3f} | {r.p_holm:.2f} | {r.p_bh:.2f} | "
                     f"{cells} |")  # fmt: skip
    if result["tags"]:
        lines += ["", "## The final pick on the training span, by tag", ""]
        for col, frame in result["tags"].items():
            lines += [f"**{col}**", "", *_table(frame), ""]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m po3bt.cfd.matrix_report")
    parser.add_argument("--cache", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, default=Path("runs/vantage/matrix"))
    parser.add_argument("--cost-mult", type=float, default=1.0)
    parser.add_argument("--holdout-weeks", type=int, default=4)
    args = parser.parse_args(argv)
    data = {s: load_cached_1m(args.cache, SOURCE, s) for s in INSTRUMENTS}
    costs = {s: c * args.cost_mult for s, c in INSTRUMENTS.items()}
    result = run(data, costs, args.holdout_weeks)
    args.out.mkdir(parents=True, exist_ok=True)
    text = report_markdown(result)
    (args.out / "report.md").write_text(text, encoding="utf-8")
    result["candidates"].to_csv(args.out / "candidates.csv", index=False)
    result["oos_trades"].to_csv(args.out / "oos_trades.csv", index=False)
    keep = ("span", "holdout_span", "costs", "oos", "final_pick", "holdout", "baseline",
            "families", "counts")  # fmt: skip
    (args.out / "summary.json").write_text(json.dumps({k: result[k] for k in keep}, indent=2,
                                                      default=str), encoding="utf-8")  # fmt: skip
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
