"""SMT cycle engine: a port of the cycle loop of the ICT SMT Cycles indicator (Pine v6, v29.6+).

For every cycle (CYCLES[ci]) the engine keeps the current window (c_*) and the previous one (p_*) of
the chart and of each correlate. A bearish SMT is the chart taking the previous window's high while
a correlate does not, or the reverse; a bullish one is the same on the lows. Labels and the merge
pass only change the drawing, so they are not ported. Line x coordinates are bar open timestamps
where Pine uses bar_index.

Rules carried over from the Pine versions:
* v27.11 (the version first ported here): rollover, protected levels, catch-up, the London -> NY
  "Option A" reference, tolerance, and a REVERSE SMT storing no catch-up level.
* v29.6: a cycle's FIRST window is partial (it began before the first bar) and is never used as a
  reference; INVERTED correlates (e.g. a dollar index against gold) are read on their opposite
  extreme. A correlate slot that Pine skips (unticked, or in the chart's own group) is simply not
  passed to the engine.

The bear pass (highs) and the bull pass (lows) share no state, so one _Side class runs both, given
which way is "beyond". An inverted correlate slot runs with the opposite direction inside a side.
"""

import operator
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

from po3bt.indicator.cycles import (
    CYCLES,
    DEFAULT_CYCLES,
    NC,
    cycle_id_matrix,
    cycle_ids,
    mfo_of,
    runs_on,
)

# Correlate slots per chart asset. BTC and ETH follow Pine's crypto map (L2541-2546); SOL has no
# Pine entry, so its pair is the spec's call.
CORRELATES: dict[str, tuple[str, ...]] = {
    "btc": ("ETHUSDT", "SOLUSDT", "ADAUSDT"),
    "eth": ("BTCUSDT", "SOLUSDT"),
    "sol": ("BTCUSDT", "ETHUSDT"),
    "xrp": ("BTCUSDT", "ETHUSDT", "SOLUSDT"),
    "doge": ("BTCUSDT", "ETHUSDT", "SOLUSDT"),
}
MAX_CORRELATES = 3  # Pine's slots s1..s3

_NAN = float("nan")
_SESS = CYCLES.index("SESS")
# mfo bracket of the NY session (L2700), where SESS rolls London -> NY.
_NY_FROM_MFO, _NY_TO_MFO = 720, 1260


@dataclass(frozen=True)
class SmtLine:
    id_ts: int  # open ts of the bar that created the line
    x1_ts: int
    y1: float
    x2_ts: int
    y2: float


@dataclass(frozen=True)
class SmtStep:
    forming_bear: tuple[bool, ...]
    forming_bull: tuple[bool, ...]
    chart_bear: tuple[bool, ...]
    chart_bull: tuple[bool, ...]
    new_bear: tuple[bool, ...]
    new_bull: tuple[bool, ...]
    n_bear: tuple[int, ...]
    n_bull: tuple[int, ...]
    chart_n_bear: tuple[int, ...]
    chart_n_bull: tuple[int, ...]
    line_bear: tuple[SmtLine | None, ...]
    line_bull: tuple[SmtLine | None, ...]


@dataclass(frozen=True)
class SmtSeries:
    ts: np.ndarray
    close_ts: np.ndarray
    forming_bear: np.ndarray
    forming_bull: np.ndarray
    chart_bear: np.ndarray
    chart_bull: np.ndarray
    new_bear: np.ndarray
    new_bull: np.ndarray
    n_bear: np.ndarray
    n_bull: np.ndarray
    chart_n_bear: np.ndarray
    chart_n_bull: np.ndarray
    line_bear_id: np.ndarray
    line_bull_id: np.ndarray
    line_bear: np.ndarray
    line_bull: np.ndarray


# One side's result for one cycle on one bar: (forming, n, new, chart, line). A line is
# (id_ts, x1_ts, y1, x2_ts, y2, n) with n the correlate count at its last update, None is Pine's na.
_SideResult = tuple[bool, int, bool, bool, tuple | None]
_NO_RESULT: _SideResult = (False, 0, False, False, None)


_OPPOSITE = {
    operator.gt: operator.lt,
    operator.lt: operator.gt,
    operator.ge: operator.le,
    operator.le: operator.ge,
}


def _diverging(
    c_ext: float, p_ext: float, c_corr: list, p_corr: list, inv: tuple, tol: float
) -> list[bool]:
    # L2913-2966: the correlates that moved against the chart, by at least tol of their level
    # (f_lt / f_gt): a lower extreme when the chart's is higher, a higher one when it is lower.
    # The bull pass is the same rule on the lows. An inverted slot (inv[k]) moves opposite to the
    # chart, so the rule flips for it. NaN compares false, which is Pine's na guard.
    if c_ext > p_ext:
        return [(c > p + abs(p) * tol) if i else (c < p - abs(p) * tol)
                for c, p, i in zip(c_corr, p_corr, inv)]
    if c_ext < p_ext:
        return [(c < p - abs(p) * tol) if i else (c > p + abs(p) * tol)
                for c, p, i in zip(c_corr, p_corr, inv)]
    return []


class _Side:
    # One side of Pine's per-cycle arrays, each indexed by ci: c_hi/c_lo -> c_ext, c_s*h/c_s*l ->
    # c_corr (a row of n_corr), brf/blf -> formed, br_ln/bl_ln -> line, prot_bh/prot_bl -> prot,
    # prot_s*h/prot_s*l -> prot_corr. beyond is > for the highs and < for the lows, reaches >= / <=.
    # cbeyond / creaches: beyond / reaches per correlate slot, flipped where cinv marks it inverted.
    __slots__ = (
        "beyond",
        "reaches",
        "cbeyond",
        "creaches",
        "cinv",
        "c_ext",
        "c_ext_b",
        "c_corr",
        "p_ext",
        "p_ext_b",
        "p_corr",
        "formed",
        "line",
        "prot",
        "prot_corr",
    )

    def __init__(
        self, beyond: Callable, reaches: Callable, n_corr: int, inverted: Sequence[bool] = ()
    ):
        self.beyond = beyond
        self.reaches = reaches
        inv = [bool(x) for x in inverted] + [False] * (n_corr - len(inverted))
        self.cbeyond = tuple(_OPPOSITE[beyond] if i else beyond for i in inv)
        self.creaches = tuple(_OPPOSITE[reaches] if i else reaches for i in inv)
        self.cinv = tuple(inv)
        self.c_ext = [_NAN] * NC
        self.c_ext_b = [0] * NC
        self.c_corr = [[_NAN] * n_corr for _ in range(NC)]
        self.p_ext = [_NAN] * NC
        self.p_ext_b = [0] * NC
        self.p_corr = [[_NAN] * n_corr for _ in range(NC)]
        self.formed = [False] * NC
        self.line = [None] * NC
        self.prot = [_NAN] * NC
        self.prot_corr = [[_NAN] * n_corr for _ in range(NC)]

    def copy(self) -> "_Side":
        new = _Side.__new__(_Side)
        new.beyond = self.beyond
        new.reaches = self.reaches
        new.cbeyond = self.cbeyond
        new.creaches = self.creaches
        new.cinv = self.cinv
        for name in ("c_ext", "c_ext_b", "p_ext", "p_ext_b", "formed", "line", "prot"):
            setattr(new, name, getattr(self, name)[:])
        for name in ("c_corr", "p_corr", "prot_corr"):
            setattr(new, name, [row[:] for row in getattr(self, name)])
        return new

    def roll(self, ci: int, ts: int, ext: float, corr: Sequence[float], sess_into_ny: bool,
             ref_ok: bool = True) -> None:
        # A new window opens on this bar. ref_ok is False when the closing window was the cycle's
        # partial first one: it then becomes no reference (v29.6).
        if self.formed[ci]:
            # The SMT standing at the rollover is protected at the closed window's extreme
            # (L2821-2834, L2839-2847). A correlate that went beyond its previous extreme confirmed
            # it and gets no level; a diverging one keeps the level it failed to take. A REVERSE
            # SMT (the chart short of its previous extreme: _rev_b / _rev_u) stores no level at
            # all, so only the close break or a new SMT ends it. NaN p_ext is not a reverse.
            self.prot[ci] = self.c_ext[ci]
            if self.beyond(self.p_ext[ci], self.c_ext[ci]):
                self.prot_corr[ci] = [_NAN] * len(self.prot_corr[ci])
            else:
                self.prot_corr[ci] = [
                    _NAN if p == p and cb(c, p) else p
                    for c, p, cb in zip(self.c_corr[ci], self.p_corr[ci], self.cbeyond)
                ]
        elif self.prot[ci] != self.prot[ci]:
            self.line[ci] = None
        # p_* = c_*, except SESS Option A (L2852-2870): at the London -> NY rollover, NY keeps the
        # further of the Asia extreme (still in p_*) and the London one, with its correlate levels.
        kept = self.p_ext[ci]
        if not ref_ok:
            self.p_ext[ci] = _NAN
            self.p_ext_b[ci] = 0
            self.p_corr[ci] = [_NAN] * len(self.p_corr[ci])
        elif not sess_into_ny or kept != kept or self.reaches(self.c_ext[ci], kept):
            self.p_ext[ci] = self.c_ext[ci]
            self.p_ext_b[ci] = self.c_ext_b[ci]
            self.p_corr[ci] = self.c_corr[ci]
        self.c_ext[ci] = ext
        self.c_ext_b[ci] = ts
        self.c_corr[ci] = list(corr)
        self.formed[ci] = False

    def feed(self, ci: int, ts: int, ext: float, corr: Sequence[float]) -> None:
        # L2885-2891. Against a NaN extreme the comparison is false, as Pine's nz(c_hi, high) is.
        if self.beyond(ext, self.c_ext[ci]):
            self.c_ext[ci] = ext
            self.c_ext_b[ci] = ts
        row = self.c_corr[ci]
        for k, value in enumerate(corr):
            # math.max(nz(c, v), v): v unless c already reaches it, and na when v is na.
            if not self.creaches[k](row[k], value):
                row[k] = value

    def caught_up(self, ci: int) -> bool:
        # L2899 / L2908: at least one correlate diverged, so it has a level, and every one that did
        # has gone beyond it. A confirming or absent correlate has no level and is ignored.
        has_level = False
        for c, level, cb in zip(self.c_corr[ci], self.prot_corr[ci], self.cbeyond):
            if level == level:
                if not cb(c, level):
                    return False
                has_level = True
        return has_level

    def evaluate(self, ci: int, ts: int, close: float, confirmed: bool, tol: float) -> _SideResult:
        # L2895-2912: a protected line dies on a confirmed close at or beyond its level, or on the
        # correlate catch-up, which runs live.
        prot = self.prot[ci]
        if prot == prot and ((confirmed and self.reaches(close, prot)) or self.caught_up(ci)):
            self.line[ci] = None
            self.prot[ci] = _NAN
            self.prot_corr[ci] = [_NAN] * len(self.prot_corr[ci])
        c_ext = self.c_ext[ci]
        p_ext = self.p_ext[ci]
        n = sum(_diverging(c_ext, p_ext, self.c_corr[ci], self.p_corr[ci], self.cinv, tol))
        new = False
        if n:
            # L2974-2995: a new SMT replaces a protected line; Pine leaves prot_s* as they are.
            if self.prot[ci] == self.prot[ci]:
                if not self.formed[ci]:
                    self.line[ci] = None
                self.prot[ci] = _NAN
            if not self.formed[ci]:
                self.line[ci] = (ts, self.p_ext_b[ci], p_ext, self.c_ext_b[ci], c_ext, n)
                self.formed[ci] = True
                new = True
            else:
                line = self.line[ci]
                if line is not None:
                    self.line[ci] = (line[0], line[1], line[2], self.c_ext_b[ci], c_ext, n)
        elif self.formed[ci]:
            # L2997: the divergence ended inside its window.
            self.line[ci] = None
            self.formed[ci] = False
        chart = self.formed[ci] or self.prot[ci] == self.prot[ci]
        return n > 0, n, new, chart, self.line[ci]


class _State:
    # full[ci]: the cycle's current window began at a real rollover, not on the first bar seen.
    # inv: per correlate slot, whether it is inverted; the bear pass then reads its low and the
    # bull pass its high.
    __slots__ = ("cpid", "full", "inv", "bear", "bull")

    def __init__(self, n_corr: int, inverted: Sequence[bool] = ()):
        self.cpid = [-1] * NC
        self.full = [False] * NC
        inv = [bool(x) for x in inverted] + [False] * (n_corr - len(inverted))
        self.inv = tuple(inv) if any(inv) else ()
        self.bear = _Side(operator.gt, operator.ge, n_corr, inverted)
        self.bull = _Side(operator.lt, operator.le, n_corr, inverted)

    def copy(self) -> "_State":
        new = _State.__new__(_State)
        new.cpid = self.cpid[:]
        new.full = self.full[:]
        new.inv = self.inv
        new.bear = self.bear.copy()
        new.bull = self.bull.copy()
        return new

    def advance(
        self,
        ci: int,
        cid: int,
        ts: int,
        high: float,
        low: float,
        close: float,
        corr_high: Sequence[float],
        corr_low: Sequence[float],
        confirmed: bool,
        tol: float,
    ) -> tuple[_SideResult, _SideResult]:
        # One cycle of the Pine cycle loop on one bar. The bear and bull passes share no state, so
        # running each whole in turn equals Pine's interleaved order.
        if self.inv:
            bear_corr = [lo if i else hi for hi, lo, i in zip(corr_high, corr_low, self.inv)]
            bull_corr = [hi if i else lo for hi, lo, i in zip(corr_high, corr_low, self.inv)]
        else:
            bear_corr, bull_corr = corr_high, corr_low
        if cid != self.cpid[ci]:
            sess_into_ny = ci == _SESS and _NY_FROM_MFO <= mfo_of(ts) < _NY_TO_MFO
            ref_ok = self.full[ci]
            self.bear.roll(ci, ts, high, bear_corr, sess_into_ny, ref_ok)
            self.bull.roll(ci, ts, low, bull_corr, sess_into_ny, ref_ok)
            self.full[ci] = self.cpid[ci] != -1
            self.cpid[ci] = cid
        else:
            self.bear.feed(ci, ts, high, bear_corr)
            self.bull.feed(ci, ts, low, bull_corr)
        return (
            self.bear.evaluate(ci, ts, close, confirmed, tol),
            self.bull.evaluate(ci, ts, close, confirmed, tol),
        )


def _line_of(line: tuple | None) -> SmtLine | None:
    return None if line is None else SmtLine(*line[:5])


def _step_of(bear: list[_SideResult], bull: list[_SideResult]) -> SmtStep:
    def chart_n(results):
        return tuple(0 if r[4] is None else r[4][5] for r in results)

    return SmtStep(
        forming_bear=tuple(r[0] for r in bear),
        forming_bull=tuple(r[0] for r in bull),
        chart_bear=tuple(r[3] for r in bear),
        chart_bull=tuple(r[3] for r in bull),
        new_bear=tuple(r[2] for r in bear),
        new_bull=tuple(r[2] for r in bull),
        n_bear=tuple(r[1] for r in bear),
        n_bull=tuple(r[1] for r in bull),
        chart_n_bear=chart_n(bear),
        chart_n_bull=chart_n(bull),
        line_bear=tuple(_line_of(r[4]) for r in bear),
        line_bull=tuple(_line_of(r[4]) for r in bull),
    )


class SmtEngine:
    def __init__(
        self,
        tf_secs: int,
        n_corr: int,
        cycles: frozenset[str] = DEFAULT_CYCLES,
        tol_pct: float = 0.0,
        inverted: Sequence[bool] = (),
        crypto: bool = True,
    ):
        """inverted[k] marks correlate slot k as moving opposite to the chart (Pine's auto-inverted
        dollar index against gold / silver / EUR / GBP / AUD / NZD); missing slots are normal.
        crypto picks the trading day of the cycle windows (po3bt.indicator.cycles): False for
        CFDs and FX, whose day opens at 17:00 NY."""
        unknown = set(cycles) - set(CYCLES)
        if unknown:
            raise ValueError(f"unknown cycles {sorted(unknown)}, expected some of {list(CYCLES)}")
        if not 1 <= n_corr <= MAX_CORRELATES:
            raise ValueError(f"n_corr must be 1 to {MAX_CORRELATES}, got {n_corr}")
        if tol_pct < 0:
            raise ValueError(f"tol_pct must be >= 0, got {tol_pct}")
        if len(inverted) > n_corr:
            raise ValueError(f"inverted has {len(inverted)} flags for {n_corr} correlates")
        self.tf_secs = tf_secs
        self.n_corr = n_corr
        self.inverted = tuple(bool(x) for x in inverted)
        self.crypto = crypto
        # L2804: a disabled cycle, or one the chart TF is too long for, is reset on every bar. Both
        # are fixed for the engine's life, so such a cycle keeps its empty state and is skipped.
        self._active = tuple(
            ci for ci, name in enumerate(CYCLES) if name in cycles and runs_on(name, tf_secs)
        )
        self._tol = tol_pct / 100.0
        self._state = _State(n_corr, self.inverted)

    def step(
        self,
        ts: int,
        high: float,
        low: float,
        close: float,
        corr_high: Sequence[float],
        corr_low: Sequence[float],
    ) -> SmtStep:
        """Advance the engine by the CLOSED bar opening at ts (Pine barstate.isconfirmed).

        Bars must come in time order. corr_high / corr_low hold the correlates' values at this bar,
        NaN where a correlate has none yet (see align_correlates).
        """
        return self._evaluate(self._state, ts, high, low, close, corr_high, corr_low, True)

    def peek(
        self,
        ts: int,
        high: float,
        low: float,
        close: float,
        corr_high: Sequence[float],
        corr_low: Sequence[float],
    ) -> SmtStep:
        """Read the bar opening at ts while it is still FORMING, without changing the engine.

        It runs on a copy of the state, the way Pine re-runs a realtime bar from the previous bar's
        state on every tick, and it skips the protected-level close break, which needs a confirmed
        bar. Pass the partial bar's values so far; step that bar once it has closed.
        """
        return self._evaluate(self._state.copy(), ts, high, low, close, corr_high, corr_low, False)

    def diverging(self, side: str, ci: int) -> tuple[int, ...]:
        """The correlate slots that diverge in cycle ci's current window after the last step: the
        ones n_bear / n_bull counted (the indicator's "who"). side is "bear" or "bull"."""
        s = self._state.bear if side == "bear" else self._state.bull
        flags = _diverging(s.c_ext[ci], s.p_ext[ci], s.c_corr[ci], s.p_corr[ci], s.cinv, self._tol)
        return tuple(k for k, hit in enumerate(flags) if hit)

    def _evaluate(self, state, ts, high, low, close, corr_high, corr_low, confirmed) -> SmtStep:
        if len(corr_high) != self.n_corr or len(corr_low) != self.n_corr:
            raise ValueError(
                f"expected {self.n_corr} correlate highs and lows, "
                f"got {len(corr_high)} and {len(corr_low)}"
            )
        ids = cycle_ids(ts, self.crypto)
        bear = [_NO_RESULT] * NC
        bull = [_NO_RESULT] * NC
        for ci in self._active:
            bear[ci], bull[ci] = state.advance(
                ci, ids[ci], ts, high, low, close, corr_high, corr_low, confirmed, self._tol
            )
        return _step_of(bear, bull)


def align_correlates(
    chart: pd.DataFrame, corr: Sequence[pd.DataFrame]
) -> tuple[np.ndarray, np.ndarray]:
    """The correlates' highs and lows on the chart's bars, each of shape (n, n_corr).

    Like Pine's request.security with gaps off, a chart bar takes the correlate bar with the latest
    ts at or before its own, so a gap repeats the last value, and NaN before the correlate's first
    bar. Every frame must be sorted by ts.
    """
    ts = chart["ts"].to_numpy(dtype=np.int64)
    highs = np.full((len(ts), len(corr)), np.nan)
    lows = np.full((len(ts), len(corr)), np.nan)
    for k, frame in enumerate(corr):
        at = frame["ts"].to_numpy(dtype=np.int64).searchsorted(ts, side="right") - 1
        listed = at >= 0
        highs[listed, k] = frame["high"].to_numpy(dtype=np.float64)[at[listed]]
        lows[listed, k] = frame["low"].to_numpy(dtype=np.float64)[at[listed]]
    return highs, lows


def smt_series(
    chart: pd.DataFrame,
    corr: Sequence[pd.DataFrame],
    tf_secs: int,
    cycles: frozenset[str] = DEFAULT_CYCLES,
    tol_pct: float = 0.0,
    inverted: Sequence[bool] = (),
    crypto: bool = True,
) -> SmtSeries:
    """SmtEngine.step over every closed chart bar, as arrays: row i equals the step of bar i.

    corr holds the correlates in slot order (CORRELATES), on the chart's timeframe.
    """
    engine = SmtEngine(tf_secs, len(corr), cycles, tol_pct, inverted, crypto)
    ts = chart["ts"].to_numpy(dtype=np.int64)
    n = len(ts)
    corr_high, corr_low = align_correlates(chart, corr)
    ids = cycle_id_matrix(ts, crypto)
    # Per side: forming, n, new, chart, chart_n, line id, line (x1_ts, y1, x2_ts, y2).
    sides = tuple(
        (
            np.zeros((n, NC), dtype=bool),
            np.zeros((n, NC), dtype=np.int8),
            np.zeros((n, NC), dtype=bool),
            np.zeros((n, NC), dtype=bool),
            np.zeros((n, NC), dtype=np.int8),
            np.full((n, NC), -1, dtype=np.int64),
            np.full((n, NC, 4), np.nan),
        )
        for _ in range(2)
    )
    state = engine._state
    tol = engine._tol
    active = [(ci, ids[:, ci].tolist()) for ci in engine._active]
    rows = zip(
        ts.tolist(),
        chart["high"].tolist(),
        chart["low"].tolist(),
        chart["close"].tolist(),
        corr_high.tolist(),
        corr_low.tolist(),
    )
    for i, (t, high, low, close, sh, sl) in enumerate(rows):
        for ci, cids in active:
            results = state.advance(ci, cids[i], t, high, low, close, sh, sl, True, tol)
            for (forming, n_div, new, chart_on, line), arrays in zip(results, sides):
                if forming:
                    arrays[0][i, ci] = True
                    arrays[1][i, ci] = n_div
                if new:
                    arrays[2][i, ci] = True
                if chart_on:
                    arrays[3][i, ci] = True
                if line is not None:
                    arrays[4][i, ci] = line[5]
                    arrays[5][i, ci] = line[0]
                    arrays[6][i, ci] = line[1:5]
    (fb, nb, newb, cb, cnb, idb, lb), (fu, nu, newu, cu, cnu, idu, lu) = sides
    return SmtSeries(
        ts=ts,
        close_ts=chart["close_ts"].to_numpy(dtype=np.int64),
        forming_bear=fb,
        forming_bull=fu,
        chart_bear=cb,
        chart_bull=cu,
        new_bear=newb,
        new_bull=newu,
        n_bear=nb,
        n_bull=nu,
        chart_n_bear=cnb,
        chart_n_bull=cnu,
        line_bear_id=idb,
        line_bull_id=idu,
        line_bear=lb,
        line_bull=lu,
    )
