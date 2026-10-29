"""Baseline signals: the simple rules a candidate strategy has to beat, priced the same way."""

import numpy as np

PRE_START_S = 60  # the drift baseline reads the one-minute candle just before the open


def baseline_dir(
    ts: np.ndarray,
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    t0: int,
    window_s: int,
    kind: str,
    n: int,
) -> tuple[int, str]:
    """The (dir, reason) of baseline `kind` for the window opening at t0.

    The arrays are 1m candles sorted by ts and only rows with ts < t0 are read. The reason is
    "signal", "none" (a flat reading) or "no_data" (the candles it needs are missing).
    """
    if kind == "up":
        return 1, "signal"
    if kind == "down":
        return -1, "signal"
    if kind == "drift":
        return _drift(ts, open_, high, low, close, t0)
    if kind in ("momentum", "mean_reversion"):
        direction, reason = _momentum(ts, open_, close, t0, n * window_s)
        return (-direction if kind == "mean_reversion" else direction), reason
    raise ValueError(f"unknown baseline {kind!r}")


def _momentum(
    ts: np.ndarray, open_: np.ndarray, close: np.ndarray, t0: int, span_s: int
) -> tuple[int, str]:
    first = int(np.searchsorted(ts, t0 - span_s, side="left"))
    last = int(np.searchsorted(ts, t0, side="left")) - 1
    if first > last:
        return 0, "no_data"
    return _signed(close[last] - open_[first])


def _drift(
    ts: np.ndarray,
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    t0: int,
) -> tuple[int, str]:
    i = int(np.searchsorted(ts, t0 - PRE_START_S, side="left"))
    if i >= len(ts) or ts[i] != t0 - PRE_START_S:
        return 0, "no_data"
    return _signed(close[i] - (open_[i] + high[i] + low[i] + close[i]) / 4)


def _signed(value: float) -> tuple[int, str]:
    if value > 0:
        return 1, "signal"
    if value < 0:
        return -1, "signal"
    return 0, "none"
