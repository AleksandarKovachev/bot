import math
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from po3bt.data.polymarket import window_seconds, slug_for, window_starts
from po3bt.data.store import load_markets

COVERAGE_MIN = 0.95
COVERAGE_MIN_TEXT = f"{COVERAGE_MIN:.0%}"  # "95%", the minimum as the messages name it
NO_CLOSED_WINDOW = "No window of this range has closed yet."
_COLUMNS = ["month", "expected", "stored", "share"]
_DTYPES = {"month": "object", "expected": "int64", "stored": "int64", "share": "float64"}


def coverage_by_month(
    cache_dir: Path,
    asset: str,
    duration: str,
    start_ts: int,
    end_ts: int,
    now_ts: int | None = None,
) -> pd.DataFrame:
    """Per UTC month of the window open: the expected slugs, the stored ones and their share.

    Expected are the distinct slugs of the windows that open in [start_ts, end_ts) and have
    closed by now_ts (default: the current time).
    """
    now = int(time.time()) if now_ts is None else now_ts
    length = window_seconds(duration)
    stored_slugs = set(load_markets(cache_dir, asset, duration)["slug"])
    slugs_by_month: dict[str, set[str]] = {}
    seen: set[str] = set()  # hourly slugs repeat on the fall-back day: the first open names the month
    for start in window_starts(duration, start_ts, end_ts):
        if start + length > now:
            continue
        slug = slug_for(asset, duration, start)
        if slug in seen:
            continue
        seen.add(slug)
        month = datetime.fromtimestamp(start, tz=timezone.utc).strftime("%Y-%m")
        slugs_by_month.setdefault(month, set()).add(slug)
    rows = []
    for month in sorted(slugs_by_month):
        slugs = slugs_by_month[month]
        stored = len(slugs & stored_slugs)
        rows.append((month, len(slugs), stored, stored / len(slugs)))
    return pd.DataFrame(rows, columns=_COLUMNS).astype(_DTYPES)


def range_share(frame: pd.DataFrame) -> float:
    """The stored share of the expected windows; NaN when no window of the range has closed yet,
    so there is nothing to sync (say NO_CLOSED_WINDOW, not "0% synced")."""
    expected = frame["expected"].sum()
    return float(frame["stored"].sum() / expected) if expected else math.nan


def floor_pct(share: float) -> str:
    """A share as a percent with one decimal, rounded down: 94.96% reads 94.9%, never 95.0%
    next to the 95% minimum."""
    if math.isnan(share):
        return "n/a"
    return f"{math.floor(share * 1000 + 1e-9) / 10:.1f}%"
