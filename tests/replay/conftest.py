from pathlib import Path

import pandas as pd
import pytest

from po3bt.cfd.patterns import load_cached_1m
from po3bt.timeutil import NY

DATA = Path(__file__).resolve().parents[2] / "data"
START = pd.Timestamp("2026-11-08 18:00", tz=NY)  # a week before the first replay day's PW
STOP = pd.Timestamp("2026-12-08 17:00", tz=NY)

if not (DATA / "vantage" / "NAS100ft").is_dir():
    pytest.skip("the Vantage cache (data/vantage) is not here", allow_module_level=True)


def _bars(symbol: str) -> pd.DataFrame:
    frame = load_cached_1m(DATA, "vantage", symbol)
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
