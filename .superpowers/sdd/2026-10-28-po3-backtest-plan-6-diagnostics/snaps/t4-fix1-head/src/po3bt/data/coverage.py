import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from po3bt.data.polymarket import WINDOW_S, slug_for, window_starts
from po3bt.data.store import load_markets

COVERAGE_MIN = 0.95
_COLUMNS = ["month", "expected", "stored", "share"]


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
    length = WINDOW_S[duration]
    stored_slugs = set(load_markets(cache_dir, asset, duration)["slug"])
    month_of: dict[str, str] = {}  # hourly slugs can repeat on the fall-back day: keep the first
    for start in window_starts(duration, start_ts, end_ts):
        if start + length > now:
            continue
        month_of.setdefault(
            slug_for(asset, duration, start),
            datetime.fromtimestamp(start, tz=timezone.utc).strftime("%Y-%m"),
        )
    rows = []
    for month in sorted(set(month_of.values())):
        slugs = {slug for slug, m in month_of.items() if m == month}
        stored = len(slugs & stored_slugs)
        rows.append((month, len(slugs), stored, stored / len(slugs)))
    return pd.DataFrame(rows, columns=_COLUMNS)


def range_share(frame: pd.DataFrame) -> float:
    expected = frame["expected"].sum()
    return float(frame["stored"].sum() / expected) if expected else 0.0
