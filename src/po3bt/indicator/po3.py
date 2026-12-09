"""PO3 dealing-range grid: a port of the indicator's Pine v6 math (ICT PO3, lines 1196-1262).

The metals futures reference is not ported (one feed per run), so the spot price is the close and
the basis is 0. `kind` picks the multiplier as Pine does: 5 digits for forex (100 for JPY pairs),
the integer part for everything else (crypto, indices, metals, a dollar index).
"""

import math
from collections import deque
from dataclasses import dataclass

import numpy as np
import pandas as pd

DR_WIDTH = {
    "Narrowest (÷9)": 1 / 9,
    "Narrower (÷3)": 1 / 3,
    "Auto": 1,
    "Wider (×3)": 3,
    "Widest (×9)": 9,
}

ATR_LENGTH = 14
ATR_SMOOTH_LENGTH = 5
PO3_BUMP_LIMIT = 531442

# (upper bound, po3): the first tier whose bound is strictly above the target wins.
_PO3_LADDER = (
    (5.2, 3.0),
    (15.6, 9.0),
    (46.8, 27.0),
    (140.0, 81.0),
    (421.0, 243.0),
    (1263.0, 729.0),
    (3788.0, 2187.0),
    (11363.0, 6561.0),
    (34092.0, 19683.0),
    (102276.0, 59049.0),
)
_PO3_TOP_TIER = 177147.0


@dataclass(frozen=True)
class Band:
    kind: str  # "RHRL" | "FCL" | "EQ"
    mid: float
    lo: float
    hi: float


KINDS = ("crypto", "index", "metal", "forex", "forex_jpy", "other")


def auto_mult(price: float, kind: str = "crypto") -> float:
    """Pine auto_mult: 10000 for forex, 100 for JPY forex pairs, else nf_mult (L1196), which
    scales sub-$1 prices up so the grid works in whole units."""
    if kind == "forex_jpy":
        return 100.0
    if kind == "forex":
        return 10000.0
    p_abs = abs(price)
    if p_abs >= 1.0:
        return 1.0
    if p_abs >= 0.1:
        return 1000.0
    if p_abs >= 0.01:
        return 10000.0
    if p_abs >= 0.001:
        return 100000.0
    if p_abs > 0:
        return 1000000.0
    return 1.0


def tf_factor(tf_secs: int) -> float:
    """Pine tf_factor (L1210)."""
    if tf_secs <= 1800:
        return 1.0
    if tf_secs <= 3600:
        return 2.5
    if tf_secs <= 14400:
        return 4.0
    if tf_secs <= 86400:
        return 8.0
    if tf_secs <= 604800:
        return 20.0
    return 50.0


def auto_po3(auto_target: float) -> float:
    """Pine auto_po3 ladder (L1220)."""
    for upper_bound, po3 in _PO3_LADDER:
        if auto_target < upper_bound:
            return po3
    return _PO3_TOP_TIER


def true_range(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    """Pine ta.tr(true): bar 0 has no previous close, so its range is high - low."""
    tr = high - low
    if len(tr) > 1:
        previous_close = close[:-1]
        gap_up = np.abs(high[1:] - previous_close)
        gap_down = np.abs(low[1:] - previous_close)
        tr[1:] = np.maximum(tr[1:], np.maximum(gap_up, gap_down))
    return tr


def atr_series(
    high: np.ndarray, low: np.ndarray, close: np.ndarray, length: int = ATR_LENGTH
) -> np.ndarray:
    """Pine ta.atr: rma(tr, length), na before bar length - 1, seeded with the SMA of the first TRs."""
    tr = true_range(high, low, close).tolist()
    atr = np.full(len(tr), np.nan)
    if len(tr) < length:
        return atr
    alpha = 1 / length
    rma = sum(tr[:length]) / length
    atr[length - 1] = rma
    for i in range(length, len(tr)):
        rma = alpha * tr[i] + (1 - alpha) * rma
        atr[i] = rma
    return atr


def sma_series(values: np.ndarray, length: int) -> np.ndarray:
    """Pine ta.sma: na unless the last length values are all non-na."""
    out = np.full(len(values), np.nan)
    count = len(values) - length + 1
    if count <= 0:
        return out
    total = values[:count].copy()
    for offset in range(1, length):
        total = total + values[offset : offset + count]
    out[length - 1 :] = total / length
    return out


def _bump_to_min_dr_ticks(po3: float, min_dr_ticks: float) -> float:
    """Pine L1224: widen po3 by x3 / x9 / x27 until it spans min_dr_ticks, never past the limit."""
    if not (po3 < min_dr_ticks and po3 * 3 < PO3_BUMP_LIMIT):
        return po3
    if not (po3 * 3 < min_dr_ticks and po3 * 9 < PO3_BUMP_LIMIT):
        return po3 * 3
    if po3 * 9 < min_dr_ticks and po3 * 27 < PO3_BUMP_LIMIT:
        return po3 * 27
    return po3 * 9


def _settings(po3: str | int, dr_width: str, kind: str) -> tuple[float | None, float]:
    # The manual PO3 (None for Auto) and the DR Width factor, after validating the inputs.
    if dr_width not in DR_WIDTH:
        raise ValueError(f"unknown dr_width {dr_width!r}, expected one of {list(DR_WIDTH)}")
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}, expected one of {list(KINDS)}")
    return (None if po3 == "Auto" else float(po3)), DR_WIDTH[dr_width]


def _po3_value(
    close: float,
    smooth: float,
    kind: str,
    manual_po3: float | None,
    width_factor: float,
    timeframe_factor: float,
    mintick: float,
) -> float:
    # Pine L1209-1234 for one bar: the Auto (or manual) PO3, then the min-DR-ticks bump.
    mult = auto_mult(close, kind)
    if manual_po3 is None:
        atr_target = (0.0 if math.isnan(smooth) else smooth) * mult * 3.0
        price_target = close * mult * 0.005 * timeframe_factor
        value = auto_po3(max(atr_target, price_target) * width_factor)
    else:
        value = manual_po3
    return _bump_to_min_dr_ticks(value, 5.0 * mintick * mult)


def po3_series(
    bars: pd.DataFrame,
    tf_secs: int,
    po3: str | int = "Auto",
    dr_width: str = "Auto",
    mintick: float = 0.01,
    kind: str = "crypto",
) -> pd.Series:
    """The PO3 size (Pine po3_num after the L1224 bump) for every bar, indexed like bars."""
    manual_po3, width_factor = _settings(po3, dr_width, kind)
    timeframe_factor = tf_factor(tf_secs)

    close = bars["close"].to_numpy(dtype=float)
    if manual_po3 is None:
        atr = atr_series(
            bars["high"].to_numpy(dtype=float), bars["low"].to_numpy(dtype=float), close
        )
        atr_smooth = sma_series(atr, ATR_SMOOTH_LENGTH).tolist()
    else:
        atr_smooth = [math.nan] * len(close)

    values = [
        _po3_value(c, smooth, kind, manual_po3, width_factor, timeframe_factor, mintick)
        for c, smooth in zip(close.tolist(), atr_smooth)
    ]
    return pd.Series(values, index=bars.index, name="po3", dtype="float64")


class Po3Tracker:
    """po3_series one closed bar at a time, for live data: update() returns the value po3_series
    gives the same bar of the same history (the same ATR seed and float operations)."""

    def __init__(
        self,
        tf_secs: int,
        po3: str | int = "Auto",
        dr_width: str = "Auto",
        mintick: float = 0.01,
        kind: str = "crypto",
    ):
        self._manual, self._width = _settings(po3, dr_width, kind)
        self._tf_factor = tf_factor(tf_secs)
        self._mintick = mintick
        self._kind = kind
        self._prev_close: float | None = None
        self._seed: list[float] = []
        self._rma = math.nan
        self._atrs: deque[float] = deque(maxlen=ATR_SMOOTH_LENGTH)

    def update(self, high: float, low: float, close: float) -> float:
        tr = high - low
        if self._prev_close is not None:
            gap = max(abs(high - self._prev_close), abs(low - self._prev_close))
            tr = max(tr, gap)
        self._prev_close = close
        if len(self._seed) < ATR_LENGTH:
            self._seed.append(tr)
            if len(self._seed) == ATR_LENGTH:
                self._rma = sum(self._seed) / ATR_LENGTH
        else:
            alpha = 1 / ATR_LENGTH
            self._rma = alpha * tr + (1 - alpha) * self._rma
        self._atrs.append(self._rma)
        full = len(self._atrs) == ATR_SMOOTH_LENGTH
        smooth = sum(self._atrs) / ATR_SMOOTH_LENGTH if full else math.nan
        return _po3_value(
            close, smooth, self._kind, self._manual, self._width, self._tf_factor, self._mintick
        )


def dr_low_for(close: float, po3: float, mult: float, dr_shift: int = 0) -> float:
    """Pine L1246-1249: the low edge of the dealing range holding close, in price units."""
    partition = math.floor(close * mult / po3) + dr_shift
    return partition * po3 / mult


def bands_in(lo: float, hi: float, dr_low: float, dr_range: float) -> list[Band]:
    """Every grid band whose mid lies in [lo - D, hi + D], sorted by mid (D = dr_range).

    The grid repeats every D from dr_low. One RHRL sits on each boundary k*D (the RH of range
    k-1 and the RL of range k are the same line); each range also has two FCLs at thirds and
    an EQ at its middle.
    """
    if not dr_range > 0:
        raise ValueError(f"dr_range must be positive, got {dr_range!r}")
    step3 = dr_range / 3.0
    sub_step = step3 / 3.0
    micro_step = sub_step / 3.0
    window_lo = lo - dr_range
    window_hi = hi + dr_range
    first_k = math.floor((window_lo - dr_low) / dr_range) - 1
    last_k = math.ceil((window_hi - dr_low) / dr_range) + 1

    bands = []
    for k in range(first_k, last_k + 1):
        base = dr_low + k * dr_range
        top = base + dr_range
        candidates = (
            ("RHRL", base, sub_step),
            ("FCL", base + step3, micro_step),
            ("EQ", (top + base) / 2.0, micro_step),
            ("FCL", top - step3, micro_step),
        )
        for kind, mid, half_width in candidates:
            if window_lo <= mid <= window_hi:
                bands.append(Band(kind, mid, mid - half_width, mid + half_width))
    bands.sort(key=lambda band: band.mid)
    return bands
