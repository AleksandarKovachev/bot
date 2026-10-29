import dataclasses
import math
from pathlib import Path

import pandas as pd
import pytest

from po3bt.data.coverage import (
    COVERAGE_MIN,
    COVERAGE_MIN_TEXT,
    coverage_by_month,
    floor_pct,
    range_share,
)
from po3bt.data.polymarket import slug_for
from po3bt.data.store import markets_frame, save_markets
from fixtures.synthetic_cache import ASSET, DURATION, synthetic_market

JAN_31_2330 = 1738366200  # 2025-01-31 23:30Z
FEB_1 = 1738368000  # 2025-02-01 00:00Z
FALL_BACK_04Z = 1762056000  # 2025-11-02 04:00Z, 00:00 in New York (EDT)


def _store(cache_dir: Path, starts: list[int], duration: str = DURATION) -> None:
    markets = []
    for start in starts:
        market = dataclasses.replace(
            synthetic_market(start, outcome=1), slug=slug_for(ASSET, duration, start)
        )
        markets.append(market)
    save_markets(cache_dir, ASSET, duration, markets_frame(markets))


def test_coverage_min_is_95_percent():
    assert COVERAGE_MIN == 0.95


def test_coverage_by_month_two_months_gives_one_row_each(tmp_path):
    # 12 windows from 23:30Z on Jan 31: 6 in January, 6 in February; 2 and 1 stored
    _store(tmp_path, [JAN_31_2330, JAN_31_2330 + 300, FEB_1 + 600])

    frame = coverage_by_month(
        tmp_path, ASSET, DURATION, JAN_31_2330, FEB_1 + 1800, now_ts=FEB_1 + 10_000
    )

    assert list(frame["month"]) == ["2025-01", "2025-02"]
    assert list(frame["expected"]) == [6, 6]
    assert list(frame["stored"]) == [2, 1]
    assert list(frame["share"]) == [2 / 6, 1 / 6]
    assert range_share(frame) == 3 / 12


def test_future_windows_are_not_expected(tmp_path):
    _store(tmp_path, [JAN_31_2330])

    frame = coverage_by_month(
        tmp_path, ASSET, DURATION, JAN_31_2330, JAN_31_2330 + 1500, now_ts=JAN_31_2330 + 600
    )

    # only the windows closed by now: opens at +0 (closes +300) and +300 (closes +600)
    assert list(frame["expected"]) == [2]
    assert list(frame["stored"]) == [1]
    assert range_share(frame) == 0.5


def test_dst_repeated_hourly_slug_is_counted_once(tmp_path):
    # 00:00 EDT, 01:00 EDT, 01:00 EST, 02:00 EST: the 1am slug repeats
    starts = [FALL_BACK_04Z + 3600 * i for i in range(4)]
    _store(tmp_path, starts, "1h")

    frame = coverage_by_month(
        tmp_path, ASSET, "1h", FALL_BACK_04Z, FALL_BACK_04Z + 4 * 3600, now_ts=FALL_BACK_04Z + 10**6
    )

    assert list(frame["expected"]) == [3]
    assert list(frame["stored"]) == [3]
    assert range_share(frame) == 1.0


def test_empty_store_gives_zero_share(tmp_path):
    frame = coverage_by_month(
        tmp_path, ASSET, DURATION, JAN_31_2330, JAN_31_2330 + 900, now_ts=FEB_1 + 10_000
    )

    assert list(frame["stored"]) == [0]
    assert range_share(frame) == 0.0


def test_range_share_of_nothing_expected_is_nan():
    frame = pd.DataFrame(columns=["month", "expected", "stored", "share"])

    assert math.isnan(range_share(frame))


def test_range_share_of_a_range_with_no_closed_window_is_nan(tmp_path):
    frame = coverage_by_month(tmp_path, ASSET, DURATION, 4_000_000_000, 4_000_001_000)

    assert math.isnan(range_share(frame))


@pytest.mark.parametrize(
    "share, text",
    [(0.9496, "94.9%"), (0.95, "95.0%"), (0.0, "0.0%"), (1.0, "100.0%"), (0.57, "57.0%"),
     (0.29, "29.0%"), (math.nan, "n/a")],
)  # fmt: skip
def test_floor_pct_rounds_down_to_a_tenth_of_a_percent(share, text):
    assert floor_pct(share) == text


def test_the_minimum_reads_95_percent():
    assert COVERAGE_MIN_TEXT == "95%"


def test_default_now_excludes_future_windows(tmp_path):
    frame = coverage_by_month(tmp_path, ASSET, DURATION, 4_000_000_000, 4_000_001_000)

    assert frame.empty


def test_window_opening_at_end_ts_is_excluded(tmp_path):
    frame = coverage_by_month(
        tmp_path, ASSET, DURATION, JAN_31_2330, JAN_31_2330 + 600, now_ts=FEB_1 + 10_000
    )

    assert list(frame["expected"]) == [2]


def test_window_closing_exactly_at_now_ts_is_included(tmp_path):
    frame = coverage_by_month(
        tmp_path, ASSET, DURATION, JAN_31_2330, JAN_31_2330 + 300, now_ts=JAN_31_2330 + 300
    )

    assert list(frame["expected"]) == [1]


def test_stored_markets_outside_the_range_do_not_count(tmp_path):
    end = JAN_31_2330 + 600
    _store(tmp_path, [JAN_31_2330 - 300, end])

    frame = coverage_by_month(tmp_path, ASSET, DURATION, JAN_31_2330, end, now_ts=FEB_1 + 10_000)

    assert list(frame["stored"]) == [0]


def test_unknown_duration_raises_value_error(tmp_path):
    with pytest.raises(ValueError, match="unknown duration"):
        coverage_by_month(tmp_path, ASSET, "2m", 0, 600, now_ts=10_000)


def test_empty_result_has_typed_columns(tmp_path):
    frame = coverage_by_month(tmp_path, ASSET, DURATION, 4_000_000_000, 4_000_001_000)

    assert frame.empty
    assert [str(d) for d in frame.dtypes] == ["object", "int64", "int64", "float64"]
