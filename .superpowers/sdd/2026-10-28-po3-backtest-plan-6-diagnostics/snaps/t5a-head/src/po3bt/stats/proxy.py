"""How often Binance candles disagree with Polymarket's real outcome, per resolution regime."""

import numpy as np
import pandas as pd

from po3bt.timeutil import regime_of

COLUMNS = ["regime", "n", "disagree", "rate"]
MINUTE_S = 60


def proxy_disagreement(markets: pd.DataFrame, df_1m: pd.DataFrame, duration: str) -> pd.DataFrame:
    """Per regime, the share of resolved markets where Binance candles pick the other side.

    Binance says Up when the close of the last 1m bar in [start_ts, end_ts) is at or above the
    open of the first, the same tie rule Polymarket uses. Markets that are unresolved, or whose
    window is missing any minute, are left out.
    """
    resolved = markets[markets["outcome"].isin((0, 1))]
    if resolved.empty or df_1m.empty:
        return _empty()

    bars = df_1m.sort_values("ts")
    bar_ts = bars["ts"].to_numpy(dtype="int64")
    start = resolved["start_ts"].to_numpy(dtype="int64")
    end = resolved["end_ts"].to_numpy(dtype="int64")
    first = np.searchsorted(bar_ts, start, side="left")
    after = np.searchsorted(bar_ts, end, side="left")
    last = after - 1

    # Sorted timestamps starting at start, ending at end - 60 and numbering one per minute are
    # consecutive. A duplicated timestamp inflates the count, so such a window is left out.
    first_at = np.minimum(first, len(bar_ts) - 1)
    last_at = np.maximum(last, 0)
    complete = (
        (first < after)
        & (bar_ts[first_at] == start)
        & (bar_ts[last_at] == end - MINUTE_S)
        & (after - first == (end - start) // MINUTE_S)
    )
    if not complete.any():
        return _empty()

    binance_up = (
        bars["close"].to_numpy(dtype="float64")[last_at]
        >= bars["open"].to_numpy(dtype="float64")[first_at]
    )
    real_up = resolved["outcome"].to_numpy() == 1
    counted = pd.DataFrame(
        {
            "regime": [regime_of(int(ts), duration) for ts in start[complete]],
            "disagree": (binance_up != real_up)[complete],
        }
    )

    grouped = counted.groupby("regime", sort=True)["disagree"]
    result = pd.DataFrame({"n": grouped.size(), "disagree": grouped.sum().astype("int64")})
    result["rate"] = result["disagree"] / result["n"]
    return result.reset_index()[COLUMNS]


def _empty() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "regime": pd.Series(dtype="object"),
            "n": pd.Series(dtype="int64"),
            "disagree": pd.Series(dtype="int64"),
            "rate": pd.Series(dtype="float64"),
        }
    )
