import math

import numpy as np
import pandas as pd
import pytest
from scipy.stats import binomtest

from po3bt.stats.diagnostics import (
    CONDITIONS,
    FLAG_MIN_N,
    FLAG_Q,
    accuracy,
    bh,
    condition_table,
    horizon_table,
    strength_bucket,
)

BASE_TS = 1_800_000_000
WINDOW = 300


def make_bets(won, entry=0.5, **columns) -> pd.DataFrame:
    n = len(won)
    frame = pd.DataFrame(
        {
            "won": np.asarray(won, dtype=bool),
            "entry": entry,
            "fee_ps": 0.02,
            "start_ts": BASE_TS + np.arange(n) * 86_400 // 7,
            "dir": 1,
        }
    )
    for name, values in columns.items():
        frame[name] = values
    return frame


def test_constants():
    assert FLAG_Q == 0.10
    assert FLAG_MIN_N == 100
    assert CONDITIONS[0] == "vol_bucket"
    assert len(CONDITIONS) == 10


def test_accuracy_numbers():
    bets = make_bets([True] * 60 + [False] * 40)

    result = accuracy(bets)

    assert result["n"] == 100
    assert result["hit_rate"] == pytest.approx(0.6)
    assert result["excess"] == pytest.approx(0.10)
    assert result["p_vs_half"] == pytest.approx(binomtest(60, 100, 0.5).pvalue)
    assert result["excess_ci_low"] < 0.10 < result["excess_ci_high"]


def test_accuracy_ci_ignores_fee():
    bets = make_bets([True] * 60 + [False] * 40)
    bets["fee_ps"] = 0.3

    result = accuracy(bets)

    assert result["excess_ci_low"] < 0.10 < result["excess_ci_high"]
    assert bets["fee_ps"].eq(0.3).all()


def test_accuracy_empty():
    result = accuracy(make_bets([]))

    assert result["n"] == 0
    assert math.isnan(result["hit_rate"])
    assert math.isnan(result["p_vs_half"])
    assert math.isnan(result["excess"])
    assert math.isnan(result["excess_ci_low"])


def test_strength_bucket_terciles_and_nan():
    strength = pd.Series([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, np.nan])

    result = strength_bucket(strength)

    assert list(result) == ["low", "low", "mid", "mid", "high", "high", "n/a"]


def test_strength_bucket_few_distinct_values():
    strength = pd.Series([1.0, 1.0, 2.0, np.nan])

    result = strength_bucket(strength)

    assert list(result) == ["all", "all", "all", "n/a"]


def test_strength_bucket_all_nan():
    assert list(strength_bucket(pd.Series([np.nan, np.nan]))) == ["n/a", "n/a"]


def test_bh_known_values():
    assert bh([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.04, 0.04])


def test_bh_caps_at_one_and_keeps_order():
    assert bh([0.9, 0.8]) == pytest.approx([0.9, 0.9])
    assert bh([]) == []


def test_bh_nan_excluded_from_count():
    result = bh([0.01, float("nan"), 0.04])

    assert result[0] == pytest.approx(0.02)
    assert math.isnan(result[1])
    assert result[2] == pytest.approx(0.04)


def planted_frame() -> pd.DataFrame:
    rng = np.random.default_rng(1)
    planted = [True] * 140 + [False] * 60
    rest = rng.permutation([True] * 200 + [False] * 200).tolist()
    session = ["planted"] * 200 + ["rest"] * 400
    kind = ["bull", "bear"] * 300
    return make_bets(planted + rest, session=session, kind=kind)


def test_condition_table_flags_planted_group_only():
    table = condition_table(planted_frame())

    assert list(table.columns) == [
        "condition", "group", "n", "hit_rate", "excess", "p_vs_rest", "q", "flagged",
    ]  # fmt: skip
    rows = table.set_index(["condition", "group"])
    planted = rows.loc[("session", "planted")]
    assert planted["flagged"]
    assert planted["hit_rate"] == pytest.approx(0.7)
    assert planted["excess"] == pytest.approx(0.2)
    assert planted["p_vs_rest"] == pytest.approx(binomtest(140, 200, 0.5).pvalue)
    assert not rows.loc[("kind", "bull"), "flagged"]
    assert not rows.loc[("kind", "bear"), "flagged"]
    assert set(table["condition"]) == {"session", "kind"}


def test_condition_table_small_group_not_flagged():
    won = [True] * 20 + [False] * 5 + [True] * 100 + [False] * 100
    bets = make_bets(won, session=["tiny"] * 25 + ["big"] * 200)

    table = condition_table(bets).set_index("group")

    assert table.loc["tiny", "q"] < FLAG_Q
    assert not table.loc["tiny", "flagged"]


def test_condition_table_single_group_is_nan():
    bets = make_bets([True, False, True], kind="bull")

    table = condition_table(bets)

    assert len(table) == 1
    assert math.isnan(table.loc[0, "p_vs_rest"])
    assert math.isnan(table.loc[0, "q"])
    assert not table.loc[0, "flagged"]


def test_condition_table_empty_frame():
    table = condition_table(make_bets([], session=[]))

    assert len(table) == 0
    assert "flagged" in table.columns


def test_condition_table_skips_absent_conditions_and_buckets_strength():
    bets = make_bets([True, False] * 6, strength=[float(i) for i in range(11)] + [np.nan])

    table = condition_table(bets)

    assert set(table["condition"]) == {"strength_bucket"}
    assert set(table["group"]) == {"low", "mid", "high", "n/a"}


def test_condition_table_no_conditions():
    assert len(condition_table(make_bets([True, False]))) == 0


def test_horizon_k2_reads_next_window_and_skips_missing():
    bets = make_bets([True] * 3, dir=[1, -1, 1])
    bets["start_ts"] = [BASE_TS, BASE_TS + WINDOW * 10, BASE_TS + WINDOW * 20]
    markets = pd.DataFrame(
        {
            "start_ts": [BASE_TS, BASE_TS + WINDOW, BASE_TS + WINDOW * 11, BASE_TS + WINDOW * 21],
            "outcome": [1, 0, 1, -1],
        }
    )

    table = horizon_table(bets, markets, WINDOW)

    assert list(table["k"]) == [1, 2, 3]
    assert list(table["n"]) == [1, 3 - 1, 0]
    by_k = table.set_index("k")
    assert by_k.loc[1, "hit_rate"] == pytest.approx(1.0)
    # k=2: bet 1 (dir +1) vs Down -> miss; bet 2 (dir -1) vs Up -> miss; bet 3 unresolved.
    assert by_k.loc[2, "hit_rate"] == pytest.approx(0.0)
    assert math.isnan(by_k.loc[3, "hit_rate"])
