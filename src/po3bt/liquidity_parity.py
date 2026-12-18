"""python -m po3bt.liquidity_parity FILE --tf 1m [--kind index] [--tick 0.01] [--skip 1440]

Bar-for-bar parity of ICT PO3 v28.3's Projected Liquidity with the port
(po3bt.indicator.liquidity), through the indicator's hidden PX plots: PX liq_hi / PX liq_lo
(the nearest untapped projected high / low, na when none) and PX liq_swept_hi / PX liq_swept_lo
(the swept counts). The port runs on the export's own bars with the export's dealing range
(PX dr_low / PX dr_range), so no other data is needed. Export with "Parity export" on,
Engineered Liquidity and Prev. Week off (both come from requests over history beyond the
export); --skip drops the
first computed bars, where levels older than the export are still missing from the port.
docs/parity.md says how to export.
"""

import argparse
import math
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from po3bt.data.bars import TF_SECONDS
from po3bt.indicator.liquidity import DEFAULT_CFG, LiquidityCfg, parity_frame
from po3bt.parity import OHLC_COLUMNS, ExportError, _numbers, _unix_seconds

LIQ_PX = ("PX dr_low", "PX dr_range", "PX liq_hi", "PX liq_lo", "PX liq_swept_hi",
          "PX liq_swept_lo")  # fmt: skip
COMPARED = ("liq_hi", "liq_lo", "liq_swept_hi", "liq_swept_lo")


def read_liquidity_export(path: Path) -> pd.DataFrame:
    """The export as ts, open, high, low, close, dr_low, dr_range and the four liquidity
    values (NaN where the plot is na), from the first bar with a dealing range on."""
    try:
        raw = pd.read_csv(path, encoding="utf-8-sig", float_precision="round_trip")
    except pd.errors.EmptyDataError:
        raise ExportError(f"{path} is empty") from None
    except (pd.errors.ParserError, UnicodeDecodeError) as exc:
        raise ExportError(f"{path} is not a CSV export: {exc}") from None
    raw.columns = [str(name).strip() for name in raw.columns]
    missing = [name for name in ("time", *OHLC_COLUMNS, *LIQ_PX) if name not in raw.columns]
    if missing:
        raise ExportError(f"{path} lacks the columns {', '.join(missing)}: add ICT PO3 v28.3 "
                          "and turn on its 'Parity export' input (docs/parity.md)")  # fmt: skip
    frame = pd.DataFrame({"ts": _unix_seconds(raw["time"], path)})
    for name in OHLC_COLUMNS:
        frame[name] = _numbers(raw, name, path, "export the chart's own OHLC")
    for title in LIQ_PX:
        frame[title[3:]] = pd.to_numeric(raw[title], errors="coerce").to_numpy(dtype=np.float64)
    frame = frame.sort_values("ts", ignore_index=True)
    computed = frame["dr_low"].notna().to_numpy()
    if not computed.any():
        raise ExportError(f"{path} has no bar with PX dr_low: turn on 'Parity export'")
    return frame.iloc[int(computed.argmax()) :].reset_index(drop=True)


def port_liquidity(tv: pd.DataFrame, tf_secs: int, kind: str, tick: float,
                   cfg: LiquidityCfg = DEFAULT_CFG) -> pd.DataFrame:  # fmt: skip
    """The port's PX values on the export's bars, with Engineered Liquidity and Prev. Week off
    (PO3 v28.4 takes both from requests over history the export does not hold)."""
    return parity_frame(tv, tf_secs, kind, tv["dr_low"].tolist(), tv["dr_range"].tolist(), tick,
                        replace(cfg, engineered=False, week=False))  # fmt: skip


def _same(a: float, b: float, tick: float) -> bool:
    if math.isnan(a) or math.isnan(b):
        return math.isnan(a) and math.isnan(b)
    return abs(a - b) <= tick * 0.5


def compare_liquidity(tv: pd.DataFrame, port: pd.DataFrame, tick: float, skip: int) -> dict:
    """Bars compared after `skip`, the mismatches per column and the first 10 of them
    (ts, column, TradingView, port)."""
    both = tv.merge(port, on="ts", suffixes=("_tv", "_port")).iloc[skip:]
    mismatches, first = {}, []
    for col in COMPARED:
        a, b = both[f"{col}_tv"].to_numpy(dtype=float), both[f"{col}_port"].to_numpy(dtype=float)
        bad = [k for k in range(len(both)) if not _same(a[k], b[k], tick)]
        mismatches[col] = len(bad)
        first += [(int(both["ts"].iloc[k]), col, a[k], b[k]) for k in bad[:10]]
    return {"bars": len(both), "mismatches": mismatches, "first": sorted(first)[:10]}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m po3bt.liquidity_parity")
    parser.add_argument("file", type=Path)
    parser.add_argument("--tf", default="1m", choices=sorted(TF_SECONDS))
    parser.add_argument("--kind", default="index")
    parser.add_argument("--tick", type=float, default=0.01)
    parser.add_argument("--skip", type=int, default=1440, help="computed bars to skip (warm-up)")
    args = parser.parse_args(argv)
    try:
        tv = read_liquidity_export(args.file)
    except ExportError as exc:
        print(exc, file=sys.stderr)
        return 2
    port = port_liquidity(tv, TF_SECONDS[args.tf], args.kind, args.tick)
    report = compare_liquidity(tv, port, args.tick, args.skip)
    print(f"{report['bars']} bars compared; mismatches: {report['mismatches']}")
    for ts, col, a, b in report["first"]:
        when = pd.Timestamp(ts, unit="s", tz="UTC").strftime("%Y-%m-%d %H:%M")
        print(f"  {when} UTC {col}: TradingView {a} vs port {b}")
    return 1 if any(report["mismatches"].values()) else 0


if __name__ == "__main__":
    sys.exit(main())
