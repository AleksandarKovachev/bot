"""Intrabar readers: one timeframe's signal on its still-forming bar, minute by minute."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import pandas as pd

from po3bt.data.bars import TF_SECONDS
from po3bt.indicator.po3 import po3_series
from po3bt.indicator.smt import SmtEngine, SmtStep, align_correlates
from po3bt.signals.combine import CONFLICT_DIR
from po3bt.signals.mid_reaction import MidReactionCfg, mid_reaction_on_prior_grid, reaction_strength
from po3bt.signals.smt_signal import SmtCfg, smt_dir
from po3bt.sim.forming import MinuteArrays, forming_bar


@dataclass(frozen=True)
class TfReading:
    dir: int  # +1 or -1 fired, 0 silent, CONFLICT_DIR when the bar fired both ways
    detail: dict[str, object]


class IntrabarSource(Protocol):
    tf: str

    def at(self, decision_ts: int) -> TfReading | None:
        """The timeframe's reading on the bar forming at decision_ts, None without data.

        Callers pass non-decreasing decision_ts values, which stateful sources rely on, and
        a source raises ValueError when one goes backwards. Only candles with ts <
        decision_ts are used.
        """
        ...


class MidReactionIntrabar:
    """Signal A (the PO3 band-mid reaction) read on the forming bar of one timeframe.

    The forming bar is judged on the grid of the last closed bar before it, exactly as
    mid_reaction_series judges a closed bar, so a partial bar that has just completed gives
    that bar's series row. A bar reacting both ways reads CONFLICT_DIR, the dir prepare gives
    such a series row. The detail is {"kind": band kind or None, "mid": band mid or nan,
    "strength": the close's distance past the mid in half-band widths or nan}.
    """

    def __init__(
        self,
        tf: str,
        bars: pd.DataFrame,
        minutes: MinuteArrays,
        cfg: MidReactionCfg,
        po3: str | int = "Auto",
        dr_width: str = "Auto",
    ):
        if tf not in TF_SECONDS:
            raise ValueError(f"unsupported timeframe {tf!r}, expected one of {list(TF_SECONDS)}")
        self.tf = tf
        self._tf_secs = TF_SECONDS[tf]
        self._minutes = minutes
        self._cfg = cfg
        self._bar_ts = bars["ts"].to_numpy(dtype="int64")
        self._closes = bars["close"].to_numpy(dtype="float64").tolist()
        # a bar's PO3 depends only on that bar and the ones before it, so one pass is enough
        self._po3 = po3_series(bars, self._tf_secs, po3, dr_width).tolist()
        self._last_decision_ts: int | None = None

    def at(self, decision_ts: int) -> TfReading | None:
        if self._last_decision_ts is not None and decision_ts < self._last_decision_ts:
            raise ValueError(
                f"decision_ts went backwards: {decision_ts} after {self._last_decision_ts}"
            )
        partial = forming_bar(self._minutes, self._tf_secs, decision_ts)
        self._last_decision_ts = decision_ts
        if partial is None:
            return None

        previous = int(self._bar_ts.searchsorted(partial.ts, side="left")) - 1
        if previous < 0:
            return TfReading(0, {"kind": None, "mid": math.nan, "strength": math.nan})
        direction, band, reason = mid_reaction_on_prior_grid(
            self._closes[previous],
            self._po3[previous],
            partial.open,
            partial.high,
            partial.low,
            partial.close,
            self._cfg,
        )
        if reason == "conflict":
            return TfReading(CONFLICT_DIR, {"kind": None, "mid": math.nan, "strength": math.nan})
        if band is None:
            return TfReading(direction, {"kind": None, "mid": math.nan, "strength": math.nan})
        strength = reaction_strength(partial.close, band)
        return TfReading(
            direction, {"kind": band.kind, "mid": band.mid, "strength": strength}
        )


class SmtIntrabar:
    """Signal B (the SMT against the correlates) read on the forming bar of one timeframe.

    The engine steps every chart bar that closed before the forming one, with the correlate
    values align_correlates pairs it with, exactly as smt_series does, so a partial bar that
    has just completed gives that bar's smt_signal_series row. A bar still forming is peeked
    at, with each correlate's bar forming then, from its 1m candles before decision_ts. A
    correlate without a minute in it yet keeps its last value, its latest bar before the
    forming one (Pine's request.security with gaps off), and is NaN before its first bar.

    The reading's dir is smt_dir's, or CONFLICT_DIR on a bar with a bull and a bear SMT at
    once. The detail is {"cycles": the fired cycles joined by "+" ("" when none), "line": the
    SmtLine of the longest of them, or None}. chart_bars and corr_bars are the bars of tf over
    the whole run, the correlates in CORRELATES slot order, and corr_minutes their 1m candles.
    """

    def __init__(
        self,
        tf: str,
        chart_bars: pd.DataFrame,
        corr_bars: Sequence[pd.DataFrame],
        minutes: MinuteArrays,
        corr_minutes: Sequence[MinuteArrays],
        cfg: SmtCfg,
    ):
        if tf not in TF_SECONDS:
            raise ValueError(f"unsupported timeframe {tf!r}, expected one of {list(TF_SECONDS)}")
        if len(corr_minutes) != len(corr_bars):
            raise ValueError(
                f"expected the minutes of {len(corr_bars)} correlates, got {len(corr_minutes)}"
            )
        self.tf = tf
        self._tf_secs = TF_SECONDS[tf]
        self._cfg = cfg
        self._engine = SmtEngine(self._tf_secs, len(corr_bars), cfg.cycles, cfg.tol_pct)
        self._minutes = minutes
        self._corr_minutes = list(corr_minutes)
        self._bar_ts = chart_bars["ts"].to_numpy(dtype="int64")
        self._bars = list(
            zip(
                self._bar_ts.tolist(),
                chart_bars["high"].tolist(),
                chart_bars["low"].tolist(),
                chart_bars["close"].tolist(),
            )
        )
        corr_high, corr_low = align_correlates(chart_bars, corr_bars)
        self._corr_high = corr_high.tolist()
        self._corr_low = corr_low.tolist()
        self._corr_bars = [
            (
                frame["ts"].to_numpy(dtype="int64"),
                frame["high"].to_numpy(dtype="float64"),
                frame["low"].to_numpy(dtype="float64"),
            )
            for frame in corr_bars
        ]
        self._stepped = 0  # the chart bars before this index went through the engine
        self._closed: SmtStep | None = None  # the step of the last of them
        self._last_decision_ts: int | None = None

    def at(self, decision_ts: int) -> TfReading | None:
        if self._last_decision_ts is not None and decision_ts < self._last_decision_ts:
            raise ValueError(
                f"decision_ts went backwards: {decision_ts} after {self._last_decision_ts}"
            )
        partial = forming_bar(self._minutes, self._tf_secs, decision_ts)
        self._last_decision_ts = decision_ts
        if partial is None:
            return None

        forming = int(self._bar_ts.searchsorted(partial.ts, side="left"))
        self._step_until(forming)
        if partial.closed:
            # it is the bar at index forming, complete: step it, unless a repeated
            # decision_ts already did
            self._step_until(forming + 1)
            step = self._closed
        else:
            corr_high, corr_low = self._forming_correlates(partial.ts, decision_ts)
            step = self._engine.peek(
                partial.ts, partial.high, partial.low, partial.close, corr_high, corr_low
            )
        direction, cycles, line, reason = smt_dir(step, self._tf_secs, self._cfg)
        if reason == "conflict":
            return TfReading(CONFLICT_DIR, {"cycles": "", "line": None})
        return TfReading(direction, {"cycles": "+".join(cycles), "line": line})

    def _step_until(self, end: int) -> None:
        engine = self._engine
        for i in range(self._stepped, end):
            ts, high, low, close = self._bars[i]
            self._closed = engine.step(ts, high, low, close, self._corr_high[i], self._corr_low[i])
        self._stepped = max(self._stepped, end)

    def _forming_correlates(self, bar_ts: int, decision_ts: int) -> tuple[list, list]:
        highs, lows = [], []
        for minutes, (ts, high, low) in zip(self._corr_minutes, self._corr_bars):
            partial = forming_bar(minutes, self._tf_secs, decision_ts)
            if partial is not None:
                highs.append(partial.high)
                lows.append(partial.low)
                continue
            last = int(ts.searchsorted(bar_ts, side="left")) - 1
            highs.append(float(high[last]) if last >= 0 else math.nan)
            lows.append(float(low[last]) if last >= 0 else math.nan)
        return highs, lows
