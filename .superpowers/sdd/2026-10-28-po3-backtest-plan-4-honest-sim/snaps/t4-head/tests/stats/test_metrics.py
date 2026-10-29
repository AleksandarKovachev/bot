import math
import time
import warnings

import pandas as pd
import pytest
from scipy.stats import binomtest

from po3bt.sim.fees import bet_result, fee_per_share
from po3bt.stats.metrics import (
    BOOT_REPS,
    breakdown,
    day_block_bootstrap,
    edge_at,
    equity_curve,
    split_summary,
    summary,
)

BET_COLUMNS = [
    "slug", "start_ts", "dir", "signal", "tfs", "kind", "mid", "cycles", "smt_cycle", "entry",
    "fee_ps", "outcome", "won", "pnl", "stake", "session", "hour", "weekday", "regime",
    "fee_regime", "holdout",
]  # fmt: skip
SUMMARY_KEYS = [
    "n", "wins", "win_rate", "break_even", "p_value", "ci_low", "ci_high",
    "pnl", "roi", "max_drawdown", "longest_losing_streak", "avg_entry",
    "p_boot", "edge_ci_low", "edge_ci_high",
]  # fmt: skip
RATE_KEYS = [
    "win_rate", "break_even", "p_value", "ci_low", "ci_high", "roi", "avg_entry",
    "p_boot", "edge_ci_low", "edge_ci_high",
]  # fmt: skip
BASE_TS = 1_800_000_000
DEFAULTS = {
    "dir": 1, "signal": "mid", "tfs": "3m+5m", "kind": "bull", "mid": 0.5, "cycles": "",
    "smt_cycle": "", "entry": 0.50, "fee_ps": 0.0175, "outcome": 1, "won": True, "pnl": 1.0,
    "stake": 10.0,
    "session": "NY", "hour": 9, "weekday": 0, "regime": "r1", "fee_regime": "0.07^1",
    "holdout": False,
}  # fmt: skip


def make_bets(n: int, **overrides) -> pd.DataFrame:
    """n bets, 300 s apart, built from DEFAULTS; a list override is the column, else broadcast."""
    columns = {
        "slug": [f"m{i}" for i in range(n)],
        "start_ts": [BASE_TS + 300 * i for i in range(n)],
        **DEFAULTS,
        **overrides,
    }
    data = {
        name: list(value) if isinstance(value, list) else [value] * n
        for name, value in columns.items()
    }
    return pd.DataFrame(data)[BET_COLUMNS]


def from_wins(outcomes: str) -> pd.DataFrame:
    """One bet per character, W = win and L = loss, in time order."""
    won = [c == "W" for c in outcomes]
    return make_bets(len(won), won=won, pnl=[1.0 if w else -1.0 for w in won])


def with_pnl(*pnl: float) -> pd.DataFrame:
    return make_bets(len(pnl), pnl=list(pnl), won=[p > 0 for p in pnl])


def test_summary_55_wins_of_100_is_not_significant_against_break_even():
    bets = make_bets(100, won=[True] * 55 + [False] * 45, entry=0.50, fee_ps=0.0175)

    result = summary(bets)

    assert result["n"] == 100
    assert result["wins"] == 55
    assert result["win_rate"] == pytest.approx(0.55)
    assert result["break_even"] == pytest.approx(0.5175)
    assert result["p_value"] == pytest.approx(binomtest(55, 100, 0.5175, "greater").pvalue)
    assert result["p_value"] == pytest.approx(0.2914, abs=1e-3)
    assert result["p_value"] > 0.05


def test_summary_wilson_interval_for_55_of_100():
    bets = make_bets(100, won=[True] * 55 + [False] * 45)

    result = summary(bets)

    assert result["ci_low"] == pytest.approx(0.4524, abs=1e-3)
    assert result["ci_high"] == pytest.approx(0.6439, abs=1e-3)


def test_summary_wilson_interval_stays_inside_unit_range_when_all_win_or_all_lose():
    all_win = summary(from_wins("WWWW"))
    all_lose = summary(from_wins("LLLL"))

    assert 0.0 < all_win["ci_low"] < all_win["ci_high"] == pytest.approx(1.0)
    assert all_lose["ci_low"] == pytest.approx(0.0, abs=1e-12)
    assert 0.0 < all_lose["ci_high"] < 1.0


def test_summary_break_even_is_mean_of_entry_plus_fee():
    bets = make_bets(2, entry=[0.50, 0.60], fee_ps=[0.01, 0.03])

    result = summary(bets)

    assert result["break_even"] == pytest.approx((0.51 + 0.63) / 2)
    assert result["avg_entry"] == pytest.approx(0.55)


def test_summary_pnl_is_the_sum_and_roi_is_pnl_over_total_stake():
    bets = make_bets(2, pnl=[5.0, -10.0], stake=[10.0, 30.0], won=[True, False])

    result = summary(bets)

    assert result["pnl"] == pytest.approx(-5.0)
    assert result["roi"] == pytest.approx(-5.0 / 40.0)


def test_summary_returns_plain_python_numbers():
    result = summary(from_wins("WLW"))

    assert type(result["n"]) is int
    assert type(result["wins"]) is int
    assert type(result["longest_losing_streak"]) is int
    assert all(type(result[key]) is float for key in RATE_KEYS + ["pnl", "max_drawdown"])


def test_summary_has_exactly_the_documented_keys():
    assert list(summary(from_wins("WL"))) == SUMMARY_KEYS


def test_longest_losing_streak_counts_consecutive_losses():
    assert summary(from_wins("WLLLWL"))["longest_losing_streak"] == 3


def test_longest_losing_streak_is_zero_without_losses_and_full_length_without_wins():
    assert summary(from_wins("WWW"))["longest_losing_streak"] == 0
    assert summary(from_wins("LLLL"))["longest_losing_streak"] == 4


def test_longest_losing_streak_follows_start_ts_order_not_row_order():
    bets = make_bets(
        4,
        start_ts=[BASE_TS + 300, BASE_TS + 900, BASE_TS, BASE_TS + 600],
        won=[False, True, False, False],
    )

    assert summary(bets)["longest_losing_streak"] == 3


def test_max_drawdown_is_the_largest_peak_to_trough_fall():
    assert summary(with_pnl(5, -3, -4, 6))["max_drawdown"] == pytest.approx(7.0)


def test_max_drawdown_starts_from_zero_equity():
    assert summary(with_pnl(-2, 1))["max_drawdown"] == pytest.approx(2.0)


def test_max_drawdown_is_zero_when_equity_never_falls():
    result = summary(with_pnl(1, 2, 3))["max_drawdown"]

    assert result == 0.0
    assert type(result) is float


def test_max_drawdown_follows_start_ts_order_not_row_order():
    # Row order [-4, -1, 5, -2] would draw down 5; start_ts order [5, -2, -4, -1] draws down 7.
    bets = make_bets(
        4,
        start_ts=[BASE_TS + 600, BASE_TS + 900, BASE_TS, BASE_TS + 300],
        pnl=[-4.0, -1.0, 5.0, -2.0],
        won=[False, False, True, False],
    )

    assert summary(bets)["max_drawdown"] == pytest.approx(7.0)


def test_summary_of_empty_frame_has_zero_counts_and_nan_rates():
    with warnings.catch_warnings():
        warnings.simplefilter("error")

        result = summary(make_bets(0))

    assert list(result) == SUMMARY_KEYS
    assert result["n"] == 0
    assert result["wins"] == 0
    assert all(math.isnan(result[key]) for key in RATE_KEYS)
    assert result["pnl"] == 0.0
    assert result["max_drawdown"] == 0.0
    assert result["longest_losing_streak"] == 0


def test_summary_of_frame_without_columns_is_the_empty_summary():
    result = summary(pd.DataFrame())

    assert result["n"] == 0
    assert math.isnan(result["win_rate"])


def test_split_summary_has_all_in_sample_and_holdout():
    bets = make_bets(4, holdout=[False, False, False, True], won=[True, False, True, True])

    result = split_summary(bets)

    assert list(result) == ["all", "in_sample", "holdout"]
    assert result["all"]["n"] == 4
    assert result["in_sample"]["n"] == 3
    assert result["in_sample"]["wins"] == 2
    assert result["holdout"]["n"] == 1
    assert result["holdout"]["wins"] == 1


def test_split_summary_with_nothing_held_out_gives_an_empty_holdout():
    with warnings.catch_warnings():
        warnings.simplefilter("error")

        result = split_summary(make_bets(3))

    assert result["all"]["n"] == 3
    assert result["in_sample"]["n"] == 3
    assert result["holdout"]["n"] == 0
    assert math.isnan(result["holdout"]["win_rate"])


def test_breakdown_has_group_column_then_summary_keys_one_row_per_group_sorted():
    bets = make_bets(
        4,
        kind=["bull", "bear", "bull", "bear"],
        won=[True, False, True, True],
        pnl=[1.0, -1.0, 1.0, 1.0],
    )

    result = breakdown(bets, "kind")

    assert list(result.columns) == ["kind", *SUMMARY_KEYS]
    assert result["kind"].tolist() == ["bear", "bull"]
    assert result["n"].tolist() == [2, 2]
    assert result["wins"].tolist() == [1, 2]
    assert result["pnl"].tolist() == [0.0, 2.0]


def test_breakdown_rows_match_summary_of_each_group():
    bets = make_bets(
        6,
        tfs=["5m", "3m", "5m", "3m", "5m", "3m"],
        won=[True, False, False, False, True, True],
        pnl=[1.0, -1.0, -1.0, -1.0, 1.0, 1.0],
    )

    result = breakdown(bets, "tfs").set_index("tfs")

    expected = summary(bets[bets["tfs"] == "5m"])
    assert result.loc["5m", "n"] == expected["n"]
    assert result.loc["5m", "p_value"] == pytest.approx(expected["p_value"])
    assert result.loc["5m", "max_drawdown"] == pytest.approx(expected["max_drawdown"])
    assert result.loc["3m", "longest_losing_streak"] == 2


def test_breakdown_sorts_numeric_groups_numerically():
    bets = make_bets(3, hour=[10, 2, 9])

    result = breakdown(bets, "hour")

    assert result["hour"].tolist() == [2, 9, 10]


@pytest.mark.parametrize(
    "by",
    [
        "tfs", "kind", "session", "hour", "weekday", "regime", "fee_regime", "entry_bucket",
        "signal", "smt_cycle", "month",
    ],
)  # fmt: skip
def test_breakdown_accepts_every_documented_dimension(by):
    result = breakdown(make_bets(3), by)

    assert list(result.columns) == [by, *SUMMARY_KEYS]
    assert len(result) == 1
    assert result["n"].tolist() == [3]


def test_breakdown_by_signal_and_smt_cycle():
    bets = make_bets(
        6,
        signal=["smt", "mid", "confluence", "smt", "smt", "smt"],
        cycles=["30M+D", "", "30M", "30M", "30M+D", "D"],
        smt_cycle=["D", "", "30M", "30M", "D", "D"],
        tfs=["5m", "5m", "A:5m|B:5m", "5m", "5m", "5m"],
        won=[True, False, True, False, True, False],
        pnl=[1.0, -1.0, 1.0, -1.0, 1.0, -1.0],
    )

    by_signal = breakdown(bets, "signal")
    by_cycle = breakdown(bets, "smt_cycle")

    assert by_signal["signal"].tolist() == ["confluence", "mid", "smt"]
    assert by_signal["n"].tolist() == [1, 1, 4]
    assert by_signal["wins"].tolist() == [1, 0, 2]
    # one group per longest fired cycle, whatever else fired with it; "" holds the mid bets
    assert by_cycle["smt_cycle"].tolist() == ["", "30M", "D"]
    assert by_cycle["n"].tolist() == [1, 2, 3]
    assert by_cycle["pnl"].tolist() == [-1.0, 0.0, 1.0]
    expected = summary(bets[bets["smt_cycle"] == "D"])
    assert by_cycle.set_index("smt_cycle").loc["D", "p_value"] == pytest.approx(
        expected["p_value"]
    )


def test_breakdown_no_longer_groups_by_the_full_fired_cycles():
    with pytest.raises(ValueError, match="unknown breakdown 'cycles'"):
        breakdown(make_bets(2), "cycles")


def test_breakdown_unknown_dimension_raises_value_error():
    with pytest.raises(ValueError, match="start_ts"):
        breakdown(make_bets(2), "start_ts")


def test_breakdown_unknown_dimension_raises_even_for_an_empty_frame():
    with pytest.raises(ValueError, match="nope"):
        breakdown(make_bets(0), "nope")


def test_breakdown_of_empty_frame_is_empty_with_the_right_columns():
    result = breakdown(make_bets(0), "session")

    assert len(result) == 0
    assert list(result.columns) == ["session", *SUMMARY_KEYS]


def test_breakdown_does_not_modify_the_input_frame():
    bets = make_bets(3)
    before = bets.copy()

    breakdown(bets, "entry_bucket")

    pd.testing.assert_frame_equal(bets, before)


def test_entry_bucket_edges_are_half_open():
    entries = [0.4999, 0.50, 0.5199, 0.52, 0.5499, 0.55, 0.5999, 0.60]
    bets = make_bets(len(entries), entry=entries)

    result = breakdown(bets, "entry_bucket")

    assert result["entry_bucket"].tolist() == [
        "<0.50", "0.50-0.52", "0.52-0.55", "0.55-0.60", ">=0.60"
    ]  # fmt: skip
    assert result["n"].tolist() == [1, 2, 2, 2, 1]


def test_entry_bucket_groups_follow_bucket_order_and_skip_empty_buckets():
    bets = make_bets(3, entry=[0.65, 0.40, 0.53])

    result = breakdown(bets, "entry_bucket")

    assert result["entry_bucket"].tolist() == ["<0.50", "0.52-0.55", ">=0.60"]


def test_entry_bucket_ignores_float_noise_just_below_an_edge():
    noisy = (1 - 0.455) + 0.005
    assert noisy < 0.55
    bets = make_bets(1, entry=noisy)

    result = breakdown(bets, "entry_bucket")

    assert result["entry_bucket"].tolist() == ["0.55-0.60"]


def test_equity_curve_is_cumulative_pnl_indexed_by_sorted_start_ts():
    bets = make_bets(
        3,
        start_ts=[BASE_TS + 600, BASE_TS, BASE_TS + 300],
        pnl=[4.0, 5.0, -3.0],
        won=[True, True, False],
    )

    curve = equity_curve(bets)

    assert curve.index.tolist() == [BASE_TS, BASE_TS + 300, BASE_TS + 600]
    assert curve.tolist() == [5.0, 2.0, 6.0]
    assert curve.index.name == "start_ts"


def test_equity_curve_of_empty_frame_is_an_empty_series():
    curve = equity_curve(make_bets(0))

    assert isinstance(curve, pd.Series)
    assert len(curve) == 0


DAY = 86_400


def day_bets(outcomes: list[str]) -> pd.DataFrame:
    """One bet per character at 1 h spacing, a new UTC day every len(outcomes) bets / days."""
    won = [c == "W" for c in outcomes]
    n = len(won)
    return make_bets(
        n,
        start_ts=[BASE_TS - BASE_TS % DAY + i * DAY for i in range(n)],
        won=won,
        pnl=[1.0 if w else -1.0 for w in won],
    )


def test_day_block_bootstrap_p_is_zero_when_every_day_wins():
    p_boot, _, _ = day_block_bootstrap(day_bets(list("WWWWWW")))

    assert p_boot == 0.0


def test_day_block_bootstrap_p_is_one_when_every_day_loses():
    p_boot, _, _ = day_block_bootstrap(day_bets(list("LLLLLL")))

    assert p_boot == 1.0


def test_day_block_bootstrap_is_deterministic_for_a_seed_and_varies_between_seeds():
    bets = day_bets(list("WLWWLWLLWW"))

    first = day_block_bootstrap(bets, seed=3)
    second = day_block_bootstrap(bets, seed=3)
    other = day_block_bootstrap(bets, seed=4)

    assert first == second
    assert first != other


def test_day_block_bootstrap_of_one_day_is_degenerate_at_the_sample_edge():
    bets = make_bets(4, won=[True, True, False, True], pnl=[1.0, 1.0, -1.0, 1.0])

    p_boot, low, high = day_block_bootstrap(bets)

    edge = 3 / 4 - 0.5175
    assert low == pytest.approx(edge)
    assert high == pytest.approx(edge)
    assert p_boot == 0.0


def test_day_block_bootstrap_groups_bets_by_utc_date_of_start_ts():
    midnight = BASE_TS - BASE_TS % DAY
    bets = make_bets(
        3,
        start_ts=[midnight - 1, midnight, midnight + DAY - 1],
        won=[False, True, True],
        pnl=[-1.0, 1.0, 1.0],
    )

    p_boot, _, _ = day_block_bootstrap(bets, reps=1000)

    # Two days (the loss alone, then two wins): a rep loses only when it draws the first day twice.
    assert p_boot == pytest.approx(0.25, abs=0.05)


def test_day_block_bootstrap_of_empty_input_is_nan():
    result = day_block_bootstrap(make_bets(0))

    assert len(result) == 3
    assert all(math.isnan(value) for value in result)


def test_day_block_bootstrap_ci_brackets_the_sample_edge_and_is_ordered():
    bets = day_bets(list("WLWWLWLLWWWLWLWWLWLW"))

    _, low, high = day_block_bootstrap(bets)

    sample_edge = 12 / 20 - 0.5175
    assert low < sample_edge < high


def test_day_block_bootstrap_250_days_of_20_bets_runs_in_under_a_second():
    days = 250
    rng_won = [(i * 7 + j * 3) % 5 < 3 for i in range(days) for j in range(20)]
    bets = make_bets(
        days * 20,
        start_ts=[BASE_TS + (i // 20) * DAY + (i % 20) * 60 for i in range(days * 20)],
        won=rng_won,
        pnl=[1.0 if w else -1.0 for w in rng_won],
    )

    started = time.perf_counter()
    day_block_bootstrap(bets, reps=BOOT_REPS)

    assert time.perf_counter() - started < 1.0


def test_summary_fills_the_bootstrap_keys():
    bets = day_bets(list("WWWWWW"))

    result = summary(bets)

    assert result["p_boot"] == 0.0
    assert result["edge_ci_low"] == pytest.approx(1.0 - 0.5175)
    assert result["edge_ci_high"] == pytest.approx(1.0 - 0.5175)


def test_breakdown_by_month_is_ordered_by_utc_year_month():
    jan = 1_767_225_600  # 2026-01-01 00:00 UTC
    bets = make_bets(
        4, start_ts=[jan + 40 * DAY, jan - 1, jan + 1, jan + 70 * DAY]
    )

    result = breakdown(bets, "month")

    assert result["month"].tolist() == ["2025-12", "2026-01", "2026-02", "2026-03"]
    assert result["n"].tolist() == [1, 1, 1, 1]


def fee_frame(entries: list[float], won: list[bool], **overrides) -> pd.DataFrame:
    n = len(entries)
    return make_bets(n, entry=entries, won=won).assign(
        fee_rate=overrides.get("fee_rate", 0.07), fee_exponent=overrides.get("fee_exponent", 1.0)
    )


def test_edge_at_recomputes_price_fee_and_pnl_with_the_extra():
    bets = fee_frame([0.50, 0.50], [True, False])

    result = edge_at(bets, 0.01)

    price = 0.51
    fee = fee_per_share(price, 0.07, 1.0, True)
    pnl = bet_result(10.0, price, fee, True) + bet_result(10.0, price, fee, False)
    assert result["n"] == 2
    assert result["win_rate"] == 0.5
    assert result["break_even"] == pytest.approx(price + fee)
    assert result["edge"] == pytest.approx(0.5 - (price + fee))
    assert result["pnl"] == pytest.approx(pnl)
    assert result["roi"] == pytest.approx(pnl / 20.0)
    assert list(result) == ["n", "win_rate", "break_even", "edge", "pnl", "roi"]


def test_edge_at_caps_the_price_at_0_99():
    bets = fee_frame([0.985], [True])

    result = edge_at(bets, 0.02)

    fee = fee_per_share(0.99, 0.07, 1.0, True)
    assert result["break_even"] == pytest.approx(0.99 + fee)


def test_edge_at_without_fee_rate_charges_no_fee():
    bets = fee_frame([0.50], [True], fee_rate=0.0)

    result = edge_at(bets, 0.0)

    assert result["break_even"] == pytest.approx(0.50)
    assert result["pnl"] == pytest.approx(bet_result(10.0, 0.50, 0.0, True))


def test_edge_at_of_empty_input_is_zero_n_and_nan_rates():
    result = edge_at(fee_frame([], []), 0.01)

    assert result["n"] == 0
    assert result["pnl"] == 0.0
    assert all(math.isnan(result[key]) for key in ("win_rate", "break_even", "edge", "roi"))
