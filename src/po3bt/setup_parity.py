"""python -m po3bt.setup_parity FILE --tf 1m [--tick 0.01] [--skip 0] [--history vantage/NAS100ft]

Bar-for-bar parity of ICT PO3 v28.5's Purge & Revert / Sweep Reversal with the engine
(po3bt.cfd.matrix), through the indicator's hidden PX plots:

- PX pd_h ... PX pw_l: the PD / PPD / PW the indicator used (requests below 5m, trackers above),
  which the engine takes as given, so both sides trade the same day levels;
- PX book_hi / PX book_lo: the nearest untaken session / cycle / day / 30m level above / below
  after the bar (the level book);
- PX setup_pr / PX setup_sr: on the decision bar +1 / -1 (long / short), +2 / -2 for two of a
  direction, 9 for both directions, else 0; PX entry_pr / PX entry_sr: the limit on the bar
  that settles the setup (two bars after the decision, when its entry gap is final).

Only the day levels are required; the book and setup columns are compared when the export has
them (a setup type that was off has an empty plot). The engine runs on the export's own bars
(any length that divides 30 minutes) with the Sweeper
without the 15m swings and no correlated market (SMT is not in PO3). The first trading day is
not compared (the indicator's accumulators start mid-window). A Sweep Reversal that Pine
decides one or two bars after the engine, because a fill and stop only the settle can see
re-armed it, counts as "late", not as a mismatch. docs/parity.md says how to export.
"""

import argparse
import math
import re
import sys
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pandas as pd

from po3bt.cfd.matrix import MatrixCfg, build_matrix_inputs, find_matrix_setups
from po3bt.indicator.sweeper import (
    DAY_NAMES,
    PAIRED_KINDS,
    DayLevels,
    SweeperCfg,
    check_bar_length,
    sweeper_levels,
    trading_day,
)
from po3bt.liquidity_parity import _same
from po3bt.parity import OHLC_COLUMNS, ExportError, _numbers, _unix_seconds

DAY_COLUMNS = ("pd_h", "pd_l", "ppd_h", "ppd_l", "pw_h", "pw_l")
DAY_PX = tuple(f"PX {name}" for name in DAY_COLUMNS)
BOOK_PX = ("PX book_hi", "PX book_lo")
SETUP_PX = {"pr": ("PX setup_pr", "PX entry_pr"), "sr": ("PX setup_sr", "PX entry_sr")}
SETTLE_BARS = MatrixCfg().gap_bars  # the entry gap may form this many bars after the decision
HISTORY_DAYS = 21  # --history: the bars read before the export, enough for the previous week


def parse_tf(text: str) -> int:
    """"30s" -> 30, "2m" -> 120; only lengths that divide 30 minutes."""
    found = re.fullmatch(r"(\d+)([sm])", text.strip())
    if not found:
        raise ValueError(f"unknown timeframe {text!r}: use 30s, 1m, 5m ...")
    secs = int(found.group(1)) * (60 if found.group(2) == "m" else 1)
    check_bar_length(secs)
    return secs


def read_setup_export(path: Path) -> pd.DataFrame:
    """The export as ts, open, high, low, close, the day columns and the book and setup columns
    it has (they are compared when present), sorted by ts."""
    try:
        raw = pd.read_csv(path, encoding="utf-8-sig", float_precision="round_trip")
    except pd.errors.EmptyDataError:
        raise ExportError(f"{path} is empty") from None
    except (pd.errors.ParserError, UnicodeDecodeError) as exc:
        raise ExportError(f"{path} is not a CSV export: {exc}") from None
    raw.columns = [str(name).strip() for name in raw.columns]
    missing = [name for name in ("time", *OHLC_COLUMNS, *DAY_PX) if name not in raw.columns]
    if missing:
        raise ExportError(f"{path} lacks the columns {', '.join(missing)}: add ICT PO3 v28.5, "
                          "turn on its 'Parity export' input and a setup (docs/parity.md)")  # fmt: skip
    if raw.empty:
        raise ExportError(f"{path} has no bars")
    frame = pd.DataFrame({"ts": _unix_seconds(raw["time"], path)})
    for name in OHLC_COLUMNS:
        frame[name] = _numbers(raw, name, path, "export the chart's own OHLC")
    titles = (*DAY_PX, *BOOK_PX, *(t for pair in SETUP_PX.values() for t in pair))
    for title in titles:
        if title in raw.columns:
            frame[title[3:]] = pd.to_numeric(raw[title], errors="coerce").to_numpy(dtype=float)
    repeated = frame["ts"][frame["ts"].duplicated()]
    if len(repeated):
        raise ExportError(f"{path} holds the bar at ts {int(repeated.iloc[0])} twice")
    return frame.sort_values("ts", ignore_index=True)


def export_day_levels(tv: pd.DataFrame) -> DayLevels:
    """The PD / PPD / PW the indicator used on each trading day (its first bar's values)."""
    day = trading_day(tv["ts"].to_numpy())
    first = np.flatnonzero(np.r_[True, day[1:] != day[:-1]])
    out: DayLevels = {}
    for i in first:
        values = {name: float(tv[column].iloc[i]) for name, column in zip(DAY_NAMES, DAY_COLUMNS)}
        out[int(day[i])] = {name: v for name, v in values.items() if not math.isnan(v)}
    return out


def tracker_day_levels(bars: pd.DataFrame, tf_s: int = 60) -> DayLevels:
    """The PD / PPD / PW the bars themselves hold, per trading day (what trackers would show)."""
    out: dict[int, dict[str, float]] = {}
    for level in sweeper_levels(bars, SweeperCfg(swings=False), tf_s):
        if level.kind == "day":
            out.setdefault(level.day, {})[level.name] = level.price
    return out


def setup_code(dirs: Sequence[int]) -> int:
    """The PX code of the decisions on one bar: 0 none; the long minus the short count when
    they share a direction; 9 when both directions decide."""
    longs, shorts = sum(1 for d in dirs if d > 0), sum(1 for d in dirs if d < 0)
    return 9 if longs and shorts else longs - shorts


def port_setups(tv: pd.DataFrame, tf_s: int) -> pd.DataFrame:
    """The engine's PX values on the export's bars: ts, setup_pr, entry_pr, setup_sr, entry_sr,
    book_hi, book_lo (NaN where the plot is na)."""
    bars = tv[["ts", "open", "high", "low", "close"]]
    m = build_matrix_inputs(bars, tf_s=tf_s, sweeper_cfg=SweeperCfg(swings=False),
                            day_levels=export_day_levels(tv))  # fmt: skip
    ts, n = m.bars["ts"].to_numpy(dtype=np.int64), len(m.bars)
    out = {"ts": ts}
    setups = find_matrix_setups(m, MatrixCfg())
    for kind, name in (("purge", "pr"), ("sweep", "sr")):
        code, entry = np.zeros(n), np.full(n, math.nan)
        dirs: dict[int, list[int]] = {}
        for row in setups[setups["setup"] == kind].itertuples(index=False):
            j = int(np.searchsorted(ts, row.decision_ts - tf_s))
            dirs.setdefault(j, []).append(int(row.dir))
            settle = j + SETTLE_BARS
            if settle < n and not math.isnan(row.limit_edge):
                entry[settle] = row.limit_edge if math.isnan(entry[settle]) else min(
                    entry[settle], row.limit_edge)
        for j, ds in dirs.items():
            code[j] = setup_code(ds)
        out[f"setup_{name}"], out[f"entry_{name}"] = code, entry
    high, low = np.full(n, math.inf), np.full(n, -math.inf)
    for level in m.levels:
        if level.kind not in PAIRED_KINDS:
            continue
        end = level.expires_ts if level.swept_ts < 0 else min(level.expires_ts, level.swept_ts)
        i0, i1 = np.searchsorted(ts, [level.ready_ts, end])
        if level.side > 0:
            high[i0:i1] = np.minimum(high[i0:i1], level.price)
        else:
            low[i0:i1] = np.maximum(low[i0:i1], level.price)
    out["book_hi"] = np.where(np.isinf(high), math.nan, high)
    out["book_lo"] = np.where(np.isinf(low), math.nan, low)
    return tv[["ts"]].merge(pd.DataFrame(out), on="ts", how="left")


def _late_pairs(a: np.ndarray, b: np.ndarray, bad: np.ndarray) -> list[tuple[int, int]]:
    """(bar, bars later) of each port decision that Pine shows one or two bars later, with
    nothing else on either side in between."""
    pairs = []
    for i in np.flatnonzero(bad):
        if b[i] == 0 or a[i] != 0:
            continue
        for k in (1, 2):
            if (i + k < len(a) and a[i + k] == b[i] and not a[i : i + k].any()
                    and not b[i + 1 : i + k + 1].any()):  # fmt: skip
                pairs.append((int(i), k))
                break
    return pairs


def compare_setups(tv: pd.DataFrame, port: pd.DataFrame, tick: float, skip: int) -> dict:
    """The bars compared (after the first trading day and `skip` more), the mismatches per
    column, the late Sweep Reversals and the first 10 mismatches (ts, column, TradingView,
    port). A setup type whose plot is empty (switched off) is not compared."""
    both = tv.merge(port, on="ts", suffixes=("_tv", "_port"))
    day = trading_day(both["ts"].to_numpy())
    later = np.flatnonzero(day > day[0])
    first_ts = int(both["ts"].iloc[later[0]]) if len(later) else int(both["ts"].iloc[-1]) + 1
    both = both[both["ts"] >= first_ts].iloc[skip:].reset_index(drop=True)
    columns = [c for c in ("book_hi", "book_lo") if c in tv.columns and tv[c].notna().any()]
    for name in ("pr", "sr"):
        if f"setup_{name}" in tv.columns and tv[f"setup_{name}"].notna().any():
            columns += [f"setup_{name}"] + ([f"entry_{name}"] if f"entry_{name}" in tv else [])
    values, bad = {}, {}
    for col in columns:
        a, b = both[f"{col}_tv"].to_numpy(dtype=float), both[f"{col}_port"].to_numpy(dtype=float)
        if col.startswith("setup_"):
            a = np.nan_to_num(a)
        values[col] = (a, b)
        bad[col] = np.array([not _same(x, y, tick) for x, y in zip(a, b)], dtype=bool)
    late = 0
    if "setup_sr" in columns:
        a, b = values["setup_sr"]
        for i, k in _late_pairs(a, b, bad["setup_sr"]):
            late += 1
            bad["setup_sr"][[i, i + k]] = False
            if "entry_sr" in columns and i + k + SETTLE_BARS < len(a):
                ea, eb = values["entry_sr"]
                j0, j1 = i + SETTLE_BARS, i + k + SETTLE_BARS
                if bad["entry_sr"][j0] and bad["entry_sr"][j1] and _same(ea[j1], eb[j0], tick):
                    bad["entry_sr"][[j0, j1]] = False
    first = []
    for col in columns:
        a, b = values[col]
        first += [(int(both["ts"].iloc[k]), col, a[k], b[k]) for k in np.flatnonzero(bad[col])[:10]]
    return {"first_ts": first_ts, "bars": len(both), "late": late,
            "mismatches": {col: int(bad[col].sum()) for col in columns},
            "first": sorted(first)[:10]}  # fmt: skip


def compare_day_levels(tv: pd.DataFrame, ours: DayLevels, tol: float) -> dict:
    """The export's PD / PPD / PW against `ours`, per trading day and column where ours has a
    level: a missing value, or one off by more than tol on any bar, is one mismatch."""
    ts, day = tv["ts"].to_numpy(), trading_day(tv["ts"].to_numpy())
    days, mismatches, first = 0, 0, []
    for d in sorted(set(day.tolist())):
        mine = ours.get(d)
        if not mine:
            continue
        days += 1
        rows = np.flatnonzero(day == d)
        for name, column in zip(DAY_NAMES, DAY_COLUMNS):
            if name not in mine:
                continue
            seen = tv[column].to_numpy(dtype=float)[rows]
            bad = np.isnan(seen) | (np.abs(seen - mine[name]) > tol)
            if bad.any():
                mismatches += 1
                k = int(bad.argmax())
                first.append((int(ts[rows[k]]), column, float(seen[k]), mine[name]))
    return {"days": days, "mismatches": mismatches, "first": sorted(first)[:10]}


def history_day_levels(spec: str, tv: pd.DataFrame) -> DayLevels:
    """The day levels of the cached 1m bars data/<source>/<symbol> around the export."""
    from po3bt.cfd.patterns import load_cached_1m

    source, _, symbol = spec.partition("/")
    frame = load_cached_1m(Path("data"), source, symbol)
    lo, hi = int(tv["ts"].iloc[0]) - HISTORY_DAYS * 86400, int(tv["ts"].iloc[-1])
    return tracker_day_levels(frame[(frame["ts"] >= lo) & (frame["ts"] <= hi)], 60)


def _when(ts: int) -> str:
    return pd.Timestamp(ts, unit="s", tz="UTC").strftime("%Y-%m-%d %H:%M")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m po3bt.setup_parity")
    parser.add_argument("file", type=Path)
    parser.add_argument("--tf", default="1m", type=parse_tf, help="30s, 1m, 5m ... (divides 30m)")
    parser.add_argument("--tick", type=float, default=0.01)
    parser.add_argument("--skip", type=int, default=0, help="bars to skip after the first day")
    parser.add_argument("--history", help="source/symbol of cached 1m bars for the day levels "
                        "(1m charts hold too few days for PW and PPD)")  # fmt: skip
    parser.add_argument("--level-tol", type=float, default=0.5, help="day level tolerance")
    args = parser.parse_args(argv)
    try:
        tv = read_setup_export(args.file)
        ours = (history_day_levels(args.history, tv) if args.history
                else tracker_day_levels(tv, args.tf))  # fmt: skip
    except (ExportError, FileNotFoundError) as exc:
        print(exc, file=sys.stderr)
        return 2
    report = compare_setups(tv, port_setups(tv, args.tf), args.tick, args.skip)
    levels = compare_day_levels(tv, ours, args.level_tol)
    print(f"{report['bars']} bars compared from {_when(report['first_ts'])} UTC; "
          f"mismatches: {report['mismatches']}; late (settle): {report['late']}")  # fmt: skip
    for ts, col, a, b in report["first"]:
        print(f"  {_when(ts)} UTC {col}: TradingView {a} vs engine {b}")
    print(f"day levels: {levels['days']} days compared; mismatches: {levels['mismatches']}")
    for ts, col, a, b in levels["first"]:
        print(f"  {_when(ts)} UTC {col}: TradingView {a} vs bars {b}")
    return 1 if levels["mismatches"] or any(report["mismatches"].values()) else 0


if __name__ == "__main__":
    sys.exit(main())
