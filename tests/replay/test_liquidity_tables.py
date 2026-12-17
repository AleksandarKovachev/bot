import pytest

from po3bt.indicator.sweeper import liquidity_table, sweeper_levels
from replay.expected import KNOWN_DIFFS, OFFSET_RANGE, TABLES, TOLERANCE, day_offset, ny_ts

CASES = sorted(TABLES)


@pytest.fixture(scope="module")
def our_levels(replay_bars):
    return {symbol: sweeper_levels(bars) for symbol, bars in replay_bars.items()}


def our_cells(levels, day: str, as_of: str) -> dict[str, tuple[float, int]]:
    # Read a little after the screenshot so a taken time one minute late still shows.
    frame = liquidity_table(levels, ny_ts(day, as_of) + 120)
    cells = {}
    for r in frame.itertuples(index=False):
        cells[f"{r.row} H"] = (float(r.high), int(r.high_taken_ts))
        cells[f"{r.row} L"] = (float(r.low), int(r.low_taken_ts))
    return cells


def compare(symbol: str, day: str, levels) -> tuple[float, dict[str, str]]:
    """The day's offset and every check that fails ("PD H price" / "PD H taken" -> why)."""
    table = TABLES[(symbol, day)]
    ours = our_cells(levels, day, table.as_of)
    offset = day_offset(table.cells, {c: v[0] for c, v in ours.items()})
    bad = {}
    for cell, (price, taken) in table.cells.items():
        if cell not in ours:
            bad[f"{cell} price"] = "missing"
            continue
        our_price, our_taken = ours[cell]
        if abs(price - offset - our_price) > TOLERANCE[symbol]:
            bad[f"{cell} price"] = f"{price} - {offset:.2f} vs ours {our_price}"
        if taken == "-" and not (our_taken == -1 or our_taken >= ny_ts(day, table.as_of) - 60):
            bad[f"{cell} taken"] = f"untaken vs ours {our_taken}"
        elif taken not in (None, "-") and abs(our_taken - ny_ts(day, taken)) > 60:
            bad[f"{cell} taken"] = f"{taken} vs ours {our_taken}"
    return offset, bad


@pytest.mark.parametrize(("symbol", "day"), CASES)
def test_the_day_offset_is_in_the_expected_range(symbol, day, our_levels):
    offset, _ = compare(symbol, day, our_levels[symbol])

    lo, hi = OFFSET_RANGE[symbol]
    assert lo <= offset <= hi


@pytest.mark.parametrize(("symbol", "day"), CASES)
def test_every_level_and_taken_time_matches_the_screenshot(symbol, day, our_levels):
    _, bad = compare(symbol, day, our_levels[symbol])

    unexplained = {c: why for c, why in bad.items() if (symbol, day, c) not in KNOWN_DIFFS}
    assert unexplained == {}


@pytest.mark.parametrize(("symbol", "day", "check"), sorted(KNOWN_DIFFS))
def test_known_differences_still_differ(symbol, day, check, our_levels):
    _, bad = compare(symbol, day, our_levels[symbol])

    assert check in bad  # fixed: remove it from KNOWN_DIFFS
