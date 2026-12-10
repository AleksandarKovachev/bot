"""Bar-for-bar parity of the port with TradingView, through the indicator's hidden PX plots.

Two indicators on one chart export the seven data-window plots, each with its "Parity export"
input on: ICT PO3 Streamlined (v28.1+) the PO3 size and the dealing range's low and size, ICT SMT
Cycles (v29.8+) the SMT state of every cycle packed into bits (bit ci is CYCLES[ci]): forming is
Pine's c.bon / c.uon, chart is that or a protected level. TradingView's "Export chart data" writes
them as CSV columns. read_tv_export reads that file, port_frame computes the same columns from
Binance 1m candles and compare counts the bars where they differ. docs/parity.md says how to
export.

    python -m po3bt.parity FILE --asset btc --tf 5m [--tick 0.01] [--cache-dir DIR]
"""

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from po3bt.data.bars import TF_SECONDS, resample
from po3bt.data.binance import load_1m
from po3bt.data.sync import BINANCE_SYMBOLS, CACHE_ENV, default_cache_dir
from po3bt.indicator.cycles import CYCLES, DEFAULT_CYCLES, NC, cycle_id_matrix, runs_on
from po3bt.indicator.po3 import auto_mult, dr_low_for, po3_series
from po3bt.indicator.smt import CORRELATES, smt_series

# The Pine plot titles, which are the export's column titles.
PX_COLUMNS = (
    "PX po3",
    "PX dr_low",
    "PX dr_range",
    "PX smt_form_bear",
    "PX smt_form_bull",
    "PX smt_chart_bear",
    "PX smt_chart_bull",
)
# The frame column of each PX plot, in the same order.
VALUE_COLUMNS = ("po3", "dr_low", "dr_range", "form_bear", "form_bull", "chart_bear", "chart_bull")
OHLC_COLUMNS = ("open", "high", "low", "close")
LEVEL_COLUMNS = ("dr_low", "dr_range")
BIT_COLUMNS = ("form_bear", "form_bull", "chart_bear", "chart_bull")
# ICT SMT Cycles has two correlate slots, filled by its Auto mode with the first two of CORRELATES.
PX_SLOTS = 2
DEFAULT_TICK = 0.01  # Binance's price step on BTCUSDT, ETHUSDT and SOLUSDT
FIRST_ROWS = 20  # mismatching bars listed per column

# One tick of slack, plus the float error of subtracting two prices.
_TICK_SLACK = 1 + 1e-6
_BIT_VALUES = 1 << np.arange(NC, dtype=np.int64)
_EPOCH = pd.Timestamp(0, tz="UTC")
_FIRST_COLUMNS = ["column", "ts", "time", "tv", "port", "cycles"]
_PARITY_OFF = "turn on 'Parity export' in both indicators (ICT PO3 and ICT SMT) before exporting"


class ExportError(ValueError):
    """The TradingView export cannot be checked: unreadable, or missing or malformed values.

    Only read_tv_export and check_export raise it, so a ValueError from the port itself is
    never mistaken for a bad export.
    """


@dataclass(frozen=True)
class ParityReport:
    n: int
    ohlc_mismatch: int
    mismatches: dict[str, int]
    first: pd.DataFrame
    last_row_only: bool = False
    # Per cycle running on the export's timeframe: the bars whose SMT bits were compared.
    compared: dict[str, int] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.ohlc_mismatch == 0 and not any(self.mismatches.values())

    @property
    def passed(self) -> bool:
        # The last bar is still forming when the chart is exported, so it alone may differ.
        return self.ok or self.last_row_only

    @property
    def not_compared(self) -> list[str]:
        return [name for name, bars in self.compared.items() if not bars]

    def summary(self) -> str:
        lines = [f"bars compared: {self.n}", f"OHLC: {self.ohlc_mismatch}"]
        lines += [f"{name}: {count}" for name, count in self.mismatches.items()]
        per_cycle = (
            f"{name} {bars}" + ("" if bars else " (not compared)")
            for name, bars in self.compared.items()
        )
        lines.append(f"SMT bars compared per cycle: {', '.join(per_cycle)}")
        verdict = "OK" if self.ok else "OK, last bar ignored" if self.passed else "MISMATCH"
        if self.not_compared:
            verdict += f"; not compared: {', '.join(self.not_compared)}"
        lines.append(f"parity: {verdict}")
        if not self.first.empty:
            lines.append(f"first mismatching bars (up to {FIRST_ROWS} per column):")
            lines.append(self.first.to_string(index=False))
        if self.last_row_only:
            lines.append(
                "NOTE: the last bar was still forming when exported, so it is ignored: it is the "
                "only bar that differs."
            )
        elif self.ohlc_mismatch:
            lines.append(
                "NOTE: TradingView's OHLC differs from Binance's on some bars; the other columns "
                "of those bars cannot match."
            )
        if self.not_compared:
            lines.append(
                f"NOTE: SMT not compared for {', '.join(self.not_compared)}: the export holds "
                "fewer than two of their rollovers. Load more history before exporting."
            )
        return "\n".join(lines)


def _unix_seconds(times: pd.Series, path: Path) -> np.ndarray:
    # TradingView writes UNIX seconds, or ISO 8601 times carrying the chart's UTC offset.
    if pd.api.types.is_numeric_dtype(times):
        if times.isna().any():
            raise ExportError(f"{path} has bars without a time")
        return times.to_numpy(dtype=np.int64)
    try:
        stamps = pd.to_datetime(times, utc=True, format="ISO8601")
    except (TypeError, ValueError):
        raise ExportError(f"{path}: the time column is neither UNIX seconds nor ISO 8601") from None
    if stamps.isna().any():
        raise ExportError(f"{path} has bars without a time")
    return ((stamps - _EPOCH) // pd.Timedelta(seconds=1)).to_numpy(dtype=np.int64)


def _numbers(raw: pd.DataFrame, name: str, path: Path, hint: str) -> np.ndarray:
    values = pd.to_numeric(raw[name], errors="coerce")
    if values.isna().any():
        raise ExportError(f"{path} has bars without a number in {name}: {hint}")
    return values.to_numpy(dtype=np.float64)


def read_tv_export(path: Path) -> pd.DataFrame:
    """A TradingView "Export chart data" CSV as one row per bar, sorted by ts.

    The columns are ts (the bar open in unix seconds, from UNIX or ISO time), open, high, low,
    close and the PX plots renamed to VALUE_COLUMNS, the SMT bits as ints. Other columns are
    ignored. The bars before the first one with every PX value are dropped: they are older than
    an indicator's "Calculated bars", so it never computed them. Raises ExportError when the
    file is not such an export, a PX plot is missing, no bar has every PX value, or a bar lacks
    a time, a price or (after the first computed bar) a PX value. OSError (e.g. a missing file)
    propagates.
    """
    try:
        raw = pd.read_csv(path, encoding="utf-8-sig", float_precision="round_trip")
    except pd.errors.EmptyDataError:
        raise ExportError(f"{path} is empty") from None
    except (pd.errors.ParserError, UnicodeDecodeError) as exc:
        raise ExportError(f"{path} is not a CSV export: {exc}") from None
    raw.columns = [str(name).strip() for name in raw.columns]
    missing = [name for name in ("time", *OHLC_COLUMNS, *PX_COLUMNS) if name not in raw.columns]
    if missing:
        raise ExportError(
            f"{path} lacks the columns {', '.join(missing)}: add both indicators (ICT PO3 and "
            "ICT SMT) and turn on their 'Parity export' input, or see docs/parity.md if it is on"
        )
    if raw.empty:
        raise ExportError(f"{path} has no bars")
    frame = pd.DataFrame({"ts": _unix_seconds(raw["time"], path)})
    for name in OHLC_COLUMNS:
        frame[name] = _numbers(raw, name, path, "export the chart's own OHLC")
    for title, name in zip(PX_COLUMNS, VALUE_COLUMNS):
        frame[name] = pd.to_numeric(raw[title], errors="coerce").to_numpy(dtype=np.float64)
    repeated = frame["ts"][frame["ts"].duplicated()]
    if len(repeated):
        raise ExportError(f"{path} holds the bar at ts {int(repeated.iloc[0])} twice")
    frame = frame.sort_values("ts", ignore_index=True)
    computed = frame[list(VALUE_COLUMNS)].notna().all(axis=1).to_numpy()
    if not computed.any():
        raise ExportError(f"{path} has no bar with a number in every PX column: {_PARITY_OFF}")
    frame = frame.iloc[int(computed.argmax()) :].reset_index(drop=True)
    for title, name in zip(PX_COLUMNS, VALUE_COLUMNS):
        if frame[name].isna().any():
            raise ExportError(f"{path} has bars without a number in {title}: {_PARITY_OFF}")
        if name in BIT_COLUMNS:
            frame[name] = frame[name].round().astype(np.int64)
    return frame


def px_correlates(asset: str) -> tuple[str, ...]:
    """The correlates ICT SMT Cycles compares asset with: its two slots in Auto mode."""
    return CORRELATES[asset][:PX_SLOTS]


def _pack(flags: np.ndarray) -> np.ndarray:
    # Pine f_bits: the sum of 2^ci over the cycles whose flag is set, per bar.
    return flags.astype(np.int64) @ _BIT_VALUES


def port_frame_from_candles(
    chart_1m: pd.DataFrame, corr_1m: Sequence[pd.DataFrame], tf: str
) -> pd.DataFrame:
    """The port's values of the PX plots on every tf bar of the chart, columns as read_tv_export.

    chart_1m and corr_1m are 1m candles, corr_1m in px_correlates slot order. The levels follow the
    Pine's crypto path (no metals reference, Auto multiplier, no DR shift) and SMT runs the
    input defaults: DEFAULT_CYCLES at tolerance 0.
    """
    chart = resample(chart_1m, tf)
    corr = [resample(frame, tf) for frame in corr_1m]
    tf_secs = TF_SECONDS[tf]
    po3 = po3_series(chart, tf_secs).to_numpy()
    close = chart["close"].tolist()
    mult = np.array([auto_mult(c) for c in close], dtype=np.float64)
    dr_low = [dr_low_for(c, p, m) for c, p, m in zip(close, po3.tolist(), mult.tolist())]
    smt = smt_series(chart, corr, tf_secs, DEFAULT_CYCLES, 0.0)
    frame = chart[["ts", *OHLC_COLUMNS]].reset_index(drop=True)
    frame["po3"] = po3
    frame["dr_low"] = np.array(dr_low, dtype=np.float64)
    frame["dr_range"] = po3 / mult
    frame["form_bear"] = _pack(smt.forming_bear)
    frame["form_bull"] = _pack(smt.forming_bull)
    frame["chart_bear"] = _pack(smt.chart_bear)
    frame["chart_bull"] = _pack(smt.chart_bull)
    return frame


def port_frame(asset: str, tf: str, start_ts: int, end_ts: int, cache_dir: Path) -> pd.DataFrame:
    """port_frame_from_candles on the Binance 1m candles of asset and px_correlates(asset).

    Pass the first exported bar as start_ts: TradingView's history starts there, so the ATR
    seeds and the cycle windows start on the same bar.
    """
    chart = load_1m(BINANCE_SYMBOLS[asset][0], start_ts, end_ts, cache_dir)
    corr = [load_1m(symbol, start_ts, end_ts, cache_dir) for symbol in px_correlates(asset)]
    return port_frame_from_candles(chart, corr, tf)


def _settled_bits(ts: np.ndarray) -> np.ndarray:
    # The SMT bits compared on each bar: cycle ci's from its second rollover in the export on.
    # This assumes TradingView computed from the first exported bar, which docs/parity.md's
    # "export all loaded bars" ensures: SESS Option A and the protected levels can carry over
    # from windows before that rollover.
    ids = cycle_id_matrix(ts)
    rolled = np.zeros(ids.shape, dtype=bool)
    rolled[1:] = ids[1:] != ids[:-1]
    return (rolled.cumsum(axis=0) >= 2).astype(np.int64) @ _BIT_VALUES


def _running_cycles(ts: np.ndarray) -> list[int]:
    # The DEFAULT_CYCLES that run on the export's timeframe, its smallest bar spacing; all of
    # them when a single bar gives no spacing.
    tf_secs = int(np.diff(ts).min()) if len(ts) > 1 else None
    return [
        ci
        for ci, name in enumerate(CYCLES)
        if name in DEFAULT_CYCLES and (tf_secs is None or runs_on(name, tf_secs))
    ]


def _cycle_names(bits: int) -> str:
    return ",".join(name for ci, name in enumerate(CYCLES) if bits >> ci & 1)


def compare(tv: pd.DataFrame, port: pd.DataFrame, tick: float) -> ParityReport:
    """Count the TradingView bars whose values differ from the port's bar with the same ts.

    OHLC, po3 and the SMT bits must be equal, dr_low and dr_range within tick. OHLC is counted on
    its own, as a bar the feeds disagree on explains every other column, and a bar the port lacks
    differs in all of them. A cycle's SMT bit is compared only from that cycle's second rollover
    in the export on: before it the window state depends on history the export does not hold.
    The report counts those compared bars per cycle.
    """
    tv = tv.sort_values("ts", ignore_index=True)
    ts = tv["ts"].to_numpy(dtype=np.int64)
    port = port.set_index("ts").reindex(ts)
    present = port["close"].notna().to_numpy()
    settled = _settled_bits(ts)
    bad: dict[str, np.ndarray] = {}
    cycles: dict[str, np.ndarray] = {}
    for name in (*OHLC_COLUMNS, "po3", *LEVEL_COLUMNS):
        error = np.abs(tv[name].to_numpy(dtype=np.float64) - port[name].to_numpy(dtype=np.float64))
        allowed = tick * _TICK_SLACK if name in LEVEL_COLUMNS else 0.0
        bad[name] = ~(error <= allowed)  # a bar the port lacks is NaN, so it differs
    for name in BIT_COLUMNS:
        ours = port[name].fillna(0).to_numpy(dtype=np.int64)
        cycles[name] = np.where(present, (tv[name].to_numpy(dtype=np.int64) ^ ours) & settled, 0)
        bad[name] = ~present | (cycles[name] != 0)

    pieces = []
    for name, rows in bad.items():
        at = np.flatnonzero(rows)[:FIRST_ROWS]
        if not len(at):
            continue
        names = [_cycle_names(int(b)) for b in cycles[name][at]] if name in cycles else ""
        pieces.append(
            pd.DataFrame(
                {
                    "column": name,
                    "ts": ts[at],
                    "time": pd.to_datetime(ts[at], unit="s", utc=True),
                    "tv": tv[name].to_numpy(dtype=np.float64)[at],
                    "port": port[name].to_numpy(dtype=np.float64)[at],
                    "cycles": names,
                }
            )
        )
    first = pd.concat(pieces, ignore_index=True) if pieces else pd.DataFrame(columns=_FIRST_COLUMNS)
    any_bad = np.logical_or.reduce(list(bad.values()))
    compared_bits = settled[present]
    return ParityReport(
        n=len(ts),
        ohlc_mismatch=int(np.logical_or.reduce([bad[name] for name in OHLC_COLUMNS]).sum()),
        mismatches={name: int(bad[name].sum()) for name in VALUE_COLUMNS},
        first=first,
        last_row_only=bool(len(ts) and any_bad[-1] and any_bad.sum() == 1),
        compared={
            CYCLES[ci]: int((compared_bits >> ci & 1).sum()) for ci in _running_cycles(ts)
        },
    )


def check_export(path: Path, asset: str, tf: str, tick: float, cache_dir: Path) -> ParityReport:
    """Compare a TradingView export of asset on tf with the port over the same bars.

    The port loads the 1m candles from the first exported bar's open to the last one's close.
    Raises ExportError when the export is unusable (read_tv_export) or its bars are at the
    wrong spacing for tf; gaps are fine, as the check uses the smallest spacing. OSError and
    requests.RequestException (the Binance download) propagate.
    """
    tv = read_tv_export(path)
    ts = tv["ts"].to_numpy(dtype=np.int64)
    tf_secs = TF_SECONDS[tf]
    if len(ts) > 1 and int(np.diff(ts).min()) != tf_secs:
        raise ExportError(
            f"{path}: its bars are {int(np.diff(ts).min())} s apart, but {tf} bars are "
            f"{tf_secs} s apart"
        )
    port = port_frame(asset, tf, int(ts[0]), int(ts[-1]) + tf_secs, cache_dir)
    return compare(tv, port, tick)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m po3bt.parity",
        description="Compare a TradingView parity export with the port, bar for bar.",
    )
    parser.add_argument("file", type=Path, help="the CSV of TradingView's Export chart data")
    parser.add_argument("--asset", required=True, choices=sorted(BINANCE_SYMBOLS))
    parser.add_argument("--tf", required=True, choices=list(TF_SECONDS))
    parser.add_argument(
        "--tick", type=float, default=DEFAULT_TICK, help="dr_low / dr_range tolerance"
    )
    parser.add_argument(
        "--cache-dir", type=Path, help=f"default: ${CACHE_ENV} if set, else ./data"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    cache_dir = args.cache_dir or default_cache_dir()
    try:
        report = check_export(args.file, args.asset, args.tf, args.tick, cache_dir)
    except ExportError as exc:
        print(f"unusable export: {exc}", file=sys.stderr)
        return 2
    except requests.RequestException as exc:  # an OSError too, so caught first
        print(f"cannot download the Binance candles: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"cannot read or write a file: {exc}", file=sys.stderr)
        return 2
    print(report.summary())
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
