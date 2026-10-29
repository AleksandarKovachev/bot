import pandas as pd
import pytest

from po3bt.stats.proxy import proxy_disagreement
from po3bt.timeutil import REGIME_CUTOVER_1

COLUMNS = ["regime", "n", "disagree", "rate"]
AFTER = 1_800_000_000  # twap60 for 5m; divisible by 300
BEFORE = REGIME_CUTOVER_1 - 3_000  # single-price for 5m; divisible by 300
FLAT = 100.0


def market(slug: str, start_ts: int, outcome: int, duration_s: int = 300) -> dict:
    return {"slug": slug, "start_ts": start_ts, "end_ts": start_ts + duration_s, "outcome": outcome}


def markets_frame(*rows: dict) -> pd.DataFrame:
    return pd.DataFrame(list(rows), columns=["slug", "start_ts", "end_ts", "outcome"])


def window(
    start_ts: int, first_open: float, last_close: float, minutes: int = 5, skip: tuple = ()
) -> pd.DataFrame:
    """1m bars from start_ts for `minutes` minutes, flat except the first open and last close."""
    rows = []
    for i in range(minutes):
        if i in skip:
            continue
        rows.append(
            {
                "ts": start_ts + 60 * i,
                "open": first_open if i == 0 else FLAT,
                "high": 200.0,
                "low": 50.0,
                "close": last_close if i == minutes - 1 else FLAT,
                "volume": 1.0,
            }
        )
    return pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])


def bars(*windows: pd.DataFrame) -> pd.DataFrame:
    return pd.concat(windows, ignore_index=True)


def only_row(result: pd.DataFrame) -> pd.Series:
    assert len(result) == 1
    return result.iloc[0]


def test_one_binance_up_against_a_down_outcome_is_one_third_disagreement():
    markets = markets_frame(
        market("up-agrees", AFTER, outcome=1),
        market("down-agrees", AFTER + 300, outcome=0),
        market("up-vs-down", AFTER + 600, outcome=0),
    )
    df_1m = bars(
        window(AFTER, first_open=100.0, last_close=101.0),
        window(AFTER + 300, first_open=100.0, last_close=99.0),
        window(AFTER + 600, first_open=100.0, last_close=102.0),
    )

    result = proxy_disagreement(markets, df_1m, "5m")

    assert list(result.columns) == COLUMNS
    row = only_row(result)
    assert row["regime"] == "twap60"
    assert (row["n"], row["disagree"]) == (3, 1)
    assert row["rate"] == pytest.approx(1 / 3)


def test_close_equal_to_open_agrees_with_an_up_outcome():
    markets = markets_frame(
        market("tie-a", AFTER, outcome=1),
        market("tie-b", AFTER + 300, outcome=1),
    )
    df_1m = bars(
        window(AFTER, first_open=100.0, last_close=100.0),
        window(AFTER + 300, first_open=100.0, last_close=100.0),
    )

    row = only_row(proxy_disagreement(markets, df_1m, "5m"))

    assert (row["n"], row["disagree"]) == (2, 0)


def test_close_equal_to_open_disagrees_with_a_down_outcome():
    markets = markets_frame(market("tie", AFTER, outcome=0))
    df_1m = window(AFTER, first_open=100.0, last_close=100.0)

    row = only_row(proxy_disagreement(markets, df_1m, "5m"))

    assert (row["n"], row["disagree"]) == (1, 1)


def test_direction_uses_the_first_open_and_the_last_close_of_the_window():
    markets = markets_frame(market("m", AFTER, outcome=1))
    df_1m = window(AFTER, first_open=100.0, last_close=99.0)
    df_1m.loc[2, ["open", "close"]] = [500.0, 500.0]  # middle bars must not matter

    row = only_row(proxy_disagreement(markets, df_1m, "5m"))

    assert (row["n"], row["disagree"]) == (1, 1)


def test_bars_outside_the_half_open_window_are_ignored():
    markets = markets_frame(market("m", AFTER, outcome=1))
    df_1m = bars(
        window(AFTER - 60, first_open=1.0, last_close=1.0, minutes=1),  # minute before start
        window(AFTER, first_open=100.0, last_close=101.0),
        window(AFTER + 300, first_open=9_999.0, last_close=1.0, minutes=1),  # minute at end_ts
    )

    row = only_row(proxy_disagreement(markets, df_1m, "5m"))

    assert (row["n"], row["disagree"]) == (1, 0)


@pytest.mark.parametrize("missing_minute", [0, 2, 4])
def test_a_market_with_a_missing_minute_is_excluded(missing_minute):
    markets = markets_frame(
        market("complete", AFTER, outcome=1),
        market("gappy", AFTER + 300, outcome=0),
    )
    df_1m = bars(
        window(AFTER, first_open=100.0, last_close=101.0),
        window(AFTER + 300, first_open=100.0, last_close=101.0, skip=(missing_minute,)),
    )

    row = only_row(proxy_disagreement(markets, df_1m, "5m"))

    assert (row["n"], row["disagree"]) == (1, 0)


def test_a_market_with_no_bars_is_excluded():
    markets = markets_frame(
        market("covered", AFTER, outcome=1),
        market("uncovered", AFTER + 3_000, outcome=0),
    )
    df_1m = window(AFTER, first_open=100.0, last_close=101.0)

    row = only_row(proxy_disagreement(markets, df_1m, "5m"))

    assert (row["n"], row["disagree"]) == (1, 0)


def test_unresolved_markets_are_excluded():
    markets = markets_frame(
        market("resolved", AFTER, outcome=1),
        market("unresolved", AFTER + 300, outcome=-1),
    )
    df_1m = bars(
        window(AFTER, first_open=100.0, last_close=101.0),
        window(AFTER + 300, first_open=100.0, last_close=99.0),
    )

    row = only_row(proxy_disagreement(markets, df_1m, "5m"))

    assert (row["n"], row["disagree"]) == (1, 0)


def test_rows_are_split_by_regime_across_the_cutover_and_sorted():
    markets = markets_frame(
        market("old-agrees", BEFORE, outcome=1),
        market("old-disagrees", BEFORE + 300, outcome=1),
        market("new-agrees", AFTER, outcome=0),
    )
    df_1m = bars(
        window(BEFORE, first_open=100.0, last_close=101.0),
        window(BEFORE + 300, first_open=100.0, last_close=99.0),
        window(AFTER, first_open=100.0, last_close=99.0),
    )

    result = proxy_disagreement(markets, df_1m, "5m")

    assert list(result["regime"]) == ["single-price", "twap60"]
    assert list(result["n"]) == [2, 1]
    assert list(result["disagree"]) == [1, 0]
    assert list(result["rate"]) == pytest.approx([0.5, 0.0])


def test_the_duration_selects_the_regime_label():
    markets = markets_frame(market("h", AFTER, outcome=1, duration_s=3_600))
    df_1m = window(AFTER, first_open=100.0, last_close=101.0, minutes=60)

    row = only_row(proxy_disagreement(markets, df_1m, "1h"))

    assert (row["regime"], row["n"], row["disagree"]) == ("binance-1h", 1, 0)


def test_unsorted_bars_give_the_same_answer():
    markets = markets_frame(
        market("a", AFTER, outcome=1),
        market("b", AFTER + 300, outcome=1),
    )
    df_1m = bars(
        window(AFTER, first_open=100.0, last_close=101.0),
        window(AFTER + 300, first_open=100.0, last_close=99.0),
    ).iloc[::-1]

    row = only_row(proxy_disagreement(markets, df_1m, "5m"))

    assert (row["n"], row["disagree"]) == (2, 1)


def test_no_markets_gives_an_empty_frame_with_the_columns():
    result = proxy_disagreement(
        markets_frame(), window(AFTER, first_open=100.0, last_close=101.0), "5m"
    )

    assert result.empty
    assert list(result.columns) == COLUMNS


def test_nothing_countable_gives_an_empty_frame_with_the_columns():
    resolved = markets_frame(market("m", AFTER, outcome=1))
    unresolved = markets_frame(market("m", AFTER, outcome=-1))

    no_bars = proxy_disagreement(resolved, window(AFTER, 100.0, 101.0, minutes=0), "5m")
    all_unresolved = proxy_disagreement(unresolved, window(AFTER, 100.0, 101.0), "5m")

    for result in (no_bars, all_unresolved):
        assert result.empty
        assert list(result.columns) == COLUMNS
