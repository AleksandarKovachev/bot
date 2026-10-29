import warnings
from pathlib import Path

import pytest

from po3bt.data.sync import default_cache_dir
from po3bt.parity import DEFAULT_TICK, check_export

FIXTURES = Path(__file__).parent / "fixtures"
NO_EXPORTS = "no TradingView exports yet — see docs/parity.md"
EXPORTS = [pytest.param(path, id=path.name) for path in sorted(FIXTURES.glob("*.csv"))] or [
    pytest.param(None, marks=pytest.mark.skip(reason=NO_EXPORTS))
]


@pytest.mark.parametrize("path", EXPORTS)
def test_port_matches_tradingview_export(path):
    # Each export is named <asset>_<tf>_<anything>.csv, e.g. btc_5m_2026-10-22.csv.
    asset, tf = path.stem.split("_")[:2]

    report = check_export(path, asset, tf, DEFAULT_TICK, default_cache_dir())

    assert report.passed, report.summary()
    if report.last_row_only:
        warnings.warn(f"{path.name}: the last bar was still forming and is ignored", stacklevel=1)
    if report.not_compared:
        warnings.warn(
            f"{path.name}: SMT not compared for {', '.join(report.not_compared)}, the export "
            "holds fewer than two of their rollovers; export more history",
            stacklevel=1,
        )
