"""python -m po3bt.cfd.matrix_report [--cache data] [--out DIR] [--cost-mult 1]

The setups of po3bt.cfd.matrix v2 (Purge & Revert, Sweep Reversal), as replayed against the Po43
screenshots in tests/replay, in every variant of matrix_grid(), on 1m bars of the cached Vantage
indices (each against the other two). Each variant enters at the reclaim gap's near edge (a
limit from the decision, or from the gap when it forms after it, 30 minutes to fill, missed when
T1 comes first) or at market at the decision, and is traded two ways: the indicator's plan (half
at T1, the rest's stop to the entry, the rest at T2; everything at T1 without a T2) or a plain
2R target. The market variants trade the same setups, whose re-arms and failed levels follow
the engine's limit-fill lifecycle.

Scored like po3bt.cfd.pattern_report: pooled over the three indices, walk-forward, the last 4
weeks scored once for the overall pick (and once per setup type), a random-direction baseline
with the same distances and Holm / BH over every candidate. EXPLORATORY: those 4 weeks hold the
replay days the rules were fitted on and were scored by the earlier runs, so they are no longer
a clean holdout (a clean one needs data no rule has seen: older months or the days after this).
"""

import argparse
import json
import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from po3bt.cfd.matrix import MatrixCfg, build_matrix_inputs, find_matrix_setups, select
from po3bt.cfd.metrics import breakdown, summary
from po3bt.cfd.pattern_report import INSTRUMENTS, SOURCE, _fmt
from po3bt.cfd.patterns import load_cached_1m
from po3bt.cfd.research import evaluate_trades
from po3bt.cfd.setup import SetupCfg, manage_trade

MAX_HOLD_S = 4 * 3600
ENTRY_WINDOW_S = 1800
TAGS = ("label", "phase", "macro", "smt", "level_smt")
MODES = ("plan", "2R")
CONFIRMS = ("first", "mss", "reclaim")


@dataclass(frozen=True)
class MatrixVariant:
    setup: str  # purge | sweep
    confirm: str  # the Purge & Revert confirmation (Sweep Reversal: always "first")
    smt: str  # any | 30m+ | none
    phase: str  # any | AM
    order_flow: bool
    entry: str  # edge | market

    def key(self) -> str:
        parts = [self.setup] + ([self.confirm] if self.setup == "purge" else [])
        parts.append(f"smt:{self.smt}")
        if self.phase == "AM":
            parts.append("A/M")
        if self.order_flow:
            parts.append("flow")
        parts.append(self.entry)
        return " ".join(parts)


def matrix_grid() -> list[MatrixVariant]:
    """The variants fixed before the run: 72 Purge & Revert, 24 Sweep Reversal."""
    grid = []
    for smt in ("any", "30m+", "none"):
        for phase in ("any", "AM"):
            for flow in (False, True):
                for entry in ("edge", "market"):
                    for confirm in CONFIRMS:
                        grid.append(MatrixVariant("purge", confirm, smt, phase, flow, entry))
                    grid.append(MatrixVariant("sweep", "first", smt, phase, flow, entry))
    return grid


def _trades(setups: pd.DataFrame, entry: str, mode: str, candles: pd.DataFrame,
            cost: float) -> pd.DataFrame:  # fmt: skip
    """The filled trades of the setups (indexed like them): start_ts, r, dir, exit_reason, tags."""
    cfg = SetupCfg(cost=cost, t1_share=0.5 if mode == "plan" else 1.0,
                   entry_window_s=ENTRY_WINDOW_S, max_hold_s=MAX_HOLD_S)  # fmt: skip
    ts = candles["ts"].to_numpy(dtype=np.int64)
    opens = candles["open"].to_numpy(dtype=float)
    rows, index = [], []
    for k, s in zip(setups.index, setups.itertuples(index=False)):
        if entry == "edge":
            if s.gap_ts < 0 or math.isnan(s.limit_edge):
                continue  # no gap: "run away (no FG)"
            start = max(int(s.gap_ts), int(s.decision_ts))  # never before the setup exists
            limit = ref = float(s.limit_edge)
        else:
            i = int(np.searchsorted(ts, s.decision_ts))
            if i >= len(ts):
                continue
            start, limit, ref = int(s.decision_ts), None, float(opens[i])
        t1, t2 = float(s.t1), float(s.t2)
        if mode == "2R":
            t1, t2 = ref + s.dir * 2 * abs(ref - s.stop), math.nan
        if math.isnan(t1):
            continue
        t = manage_trade(int(s.dir), start, limit, float(s.stop), t1, t2, candles, cfg)
        if t.get("status") == "filled":
            rows.append({"start_ts": t["start_ts"], "r": t["r"], "dir": int(s.dir),
                         "exit_reason": t["exit_reason"],
                         **{tag: getattr(s, tag) for tag in TAGS}})  # fmt: skip
            index.append(k)
    return pd.DataFrame(rows, index=index, columns=["start_ts", "r", "dir", "exit_reason", *TAGS])


def _mirror(setups: pd.DataFrame, entry: str, candles: pd.DataFrame, seed: int = 0) -> pd.DataFrame:
    """The baseline's setups: seeded random directions, entered at market when the variant
    would start (the decision, or the gap's close when it is later, for edge entries), with the
    variant's stop and target distances around that entry."""
    keep = setups if entry == "market" else setups[setups["gap_ts"] >= 0]
    if len(keep) == 0:
        return keep
    start = keep["decision_ts"].to_numpy(dtype=np.int64)
    if entry == "edge":
        start = np.maximum(start, keep["gap_ts"].to_numpy(dtype=np.int64))
    ts = candles["ts"].to_numpy(dtype=np.int64)
    at = np.minimum(np.searchsorted(ts, start), len(ts) - 1)
    ref = candles["open"].to_numpy(dtype=float)[at]
    base = ref if entry == "market" else keep["limit_edge"].to_numpy(dtype=float)
    d = np.random.default_rng(seed).choice([-1, 1], size=len(keep))

    def away(col: str) -> np.ndarray:
        return ref + d * np.abs(keep[col].to_numpy(dtype=float) - base)

    return keep.assign(dir=d, decision_ts=start, stop=ref - d * np.abs(base - keep["stop"]),
                       t1=away("t1"), t2=away("t2"), gap_ts=-1, limit_edge=math.nan)  # fmt: skip


def _between(trades: pd.DataFrame, lo: int, hi: int) -> pd.DataFrame:
    return trades[(trades["start_ts"] >= lo) & (trades["start_ts"] < hi)]


def run(data: dict[str, pd.DataFrame], costs: dict[str, float], holdout_weeks: int = 4) -> dict:
    grid = matrix_grid()
    per: dict[str, dict] = {}
    for symbol, chart in data.items():
        corr = [frame for other, frame in data.items() if other != symbol]
        m = build_matrix_inputs(chart, corr)
        runs = {c: find_matrix_setups(m, MatrixCfg(confirm=c)) for c in CONFIRMS}
        traded = {(c, e, mode): _trades(runs[c], e, mode, chart, costs[symbol])
                  for c in CONFIRMS for e in ("edge", "market") for mode in MODES}  # fmt: skip
        sets, trades = {}, {}
        for v in grid:
            chosen = select(runs[v.confirm], v.setup, v.smt, v.phase, v.order_flow)
            sets[v.key()] = chosen
            for mode in MODES:
                t = traded[(v.confirm, v.entry, mode)]
                mine = t[t.index.isin(chosen.index)]
                trades[f"{v.key()} -> {mode}"] = mine.reset_index(drop=True)
        per[symbol] = {"sets": sets, "trades": trades}
    symbols = list(data)
    keys = list(per[symbols[0]]["trades"])
    variants = {v.key(): v for v in grid}
    start = min(int(f["ts"].iloc[0]) for f in data.values())
    stop = max(int(f["ts"].iloc[-1]) for f in data.values()) + 60
    pooled = {k: pd.concat([per[s]["trades"][k].assign(symbol=s) for s in symbols],
                           ignore_index=True).sort_values("start_ts", ignore_index=True)
              for k in keys}  # fmt: skip
    overall = evaluate_trades(pooled, start, stop, holdout_weeks)
    h_lo = overall.holdout_span[0]

    def baseline(key: str) -> dict:
        name, mode = key.split(" -> ")
        entry = variants[name].entry
        parts = [_trades(_mirror(per[s]["sets"][name], entry, data[s]), "market", mode, data[s],
                         costs[s]) for s in symbols]  # fmt: skip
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
        "# The Matrix setups v2 (Purge & Revert, Sweep Reversal) on the Vantage indices", "",
        "**Exploratory.** The last 4 weeks hold the replay days the rules were fitted on and were "
        "scored by earlier runs: they are not a clean holdout.", "",
        f"1m bars {_day(lo)} to {_day(hi - 60)} (UTC); last 4 weeks from "
        f"{_day(result['holdout_span'][0])}. Costs: {result['costs']}.", "",
        "Grid, fixed before the run: setup (Purge & Revert with confirmation first / MSS / "
        "reclaim; Sweep Reversal) x SMT at the sweep (any, 30M+, none) x extreme in the A / M "
        "third (off, on) x 90m order flow (off, on) x entry (gap edge, market) x management "
        f"(T1 / T2 plan, 2R): {len(table)} candidates, pooled over the three indices.",
        "", "## The numbers (pooled)", "",
        f"- Walk-forward out of sample: {_fmt(result['oos'])}",
        f"- Random-direction baseline (final pick, same distances): {_fmt(result['baseline'])}",
        f"- Final pick: `{result['final_pick']}`; last 4 weeks: {_fmt(result['holdout'])}", "",
        "## Each setup type's own pick", "",
        "| setup | pick | walk-forward OOS | baseline | last 4 weeks |", "|---|---|---|---|---|",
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
