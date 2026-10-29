from datetime import datetime
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")

# (start, end) in NY minutes-of-day; start inclusive, end exclusive; start > end wraps midnight.
DEFAULT_SESSIONS: dict[str, tuple[int, int]] = {
    "Asia": (19 * 60, 2 * 60 + 30),
    "London": (2 * 60 + 30, 7 * 60),
    "NY": (7 * 60, 16 * 60),
}

# UTC instants (unix seconds) at which Polymarket's resolution regime changes.
REGIME_CUTOVER_1 = 1786060800  # 2026-08-07 00:00Z
REGIME_CUTOVER_2 = 1786665600  # 2026-08-14 00:00Z


def _ny_dt(ts: int) -> datetime:
    return datetime.fromtimestamp(ts, tz=NY)


def ny_minutes(ts: int) -> int:
    dt = _ny_dt(ts)
    return dt.hour * 60 + dt.minute


def ny_hour(ts: int) -> int:
    return _ny_dt(ts).hour


def ny_weekday(ts: int) -> int:
    return _ny_dt(ts).weekday()


def session_of(
    ts: int, windows: dict[str, tuple[int, int]] = DEFAULT_SESSIONS
) -> str | None:
    minutes = ny_minutes(ts)
    for name, (start, end) in windows.items():
        if start <= end:
            inside = start <= minutes < end
        else:
            inside = minutes >= start or minutes < end
        if inside:
            return name
    return None


def regime_of(ts: int, duration: str) -> str:
    if duration == "1h":
        return "binance-1h"
    if duration == "5m":
        if ts < REGIME_CUTOVER_1:
            return "single-price"
        if ts < REGIME_CUTOVER_2:
            return "twap30"
        return "twap60"
    if duration == "15m":
        return "single-price" if ts < REGIME_CUTOVER_1 else "twap60"
    raise ValueError(f"unknown duration: {duration!r}")
