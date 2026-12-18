from pathlib import Path

import pandas as pd
import pytest

from po3bt.timeutil import NY

DATA = Path(__file__).resolve().parents[2] / "data"
START = pd.Timestamp("2026-11-08 18:00", tz=NY)  # a week before the first replay day's PW
STOP = pd.Timestamp("2026-12-17 17:00", tz=NY)  # the cache ends Dec. 17 14:24

if not (DATA / "vantage" / "NAS100ft").is_dir():
    pytest.skip("the Vantage cache (data/vantage) is not here", allow_module_level=True)


def _bars(symbol: str) -> pd.DataFrame:
    # Only the cached UTC days of the span (the cache holds years; load_cached_1m reads them all).
    first, last = START.tz_convert("UTC").date(), STOP.tz_convert("UTC").date()
    files = [f for f in sorted((DATA / "vantage" / symbol).glob("*.parquet"))
             if first.isoformat() <= f.name[:10] <= last.isoformat()]  # fmt: skip
    frame = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
    frame = frame.drop_duplicates("ts").sort_values("ts", ignore_index=True)
    keep = (frame["ts"] >= int(START.timestamp())) & (frame["ts"] < int(STOP.timestamp()))
    return frame[keep].reset_index(drop=True)


@pytest.fixture(scope="session")
def nq_1m() -> pd.DataFrame:
    return _bars("NAS100ft")


@pytest.fixture(scope="session")
def spx_1m() -> pd.DataFrame:
    return _bars("SP500ft")


@pytest.fixture(scope="session")
def dow_1m() -> pd.DataFrame:
    return _bars("DJ30ft")


@pytest.fixture(scope="session")
def replay_bars(nq_1m, dow_1m) -> dict[str, pd.DataFrame]:
    return {"NAS100ft": nq_1m, "DJ30ft": dow_1m}
