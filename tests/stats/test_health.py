import numpy as np
import pandas as pd

from po3bt.settings import BacktestSettings
from po3bt.stats import health

START = 1735914600
END = START + 86_400
SETTINGS = BacktestSettings(asset="btc", duration="5m", start_ts=START, end_ts=END)
SPLIT = {
    "all": {"n": 300, "p_value": 0.5, "p_boot": 0.5},
    "in_sample": {"n": 200},
    "holdout": {"n": 100},
}


def make_bets(n=300, **columns) -> pd.DataFrame:
    frame = pd.DataFrame(
        {
            "entry_delay_s": [2.0] * n,
            "pnl": ([1.0, -1.0] * n)[:n],
            "regime": ["a"] * n,
            "first_touch": [True] * n,
            "won": ([True, False] * n)[:n],
            "entry": [0.5] * n,
            "fee_ps": [0.0] * n,
            "start_ts": np.arange(n) * 300 + START,
        }
    )
    for name, values in columns.items():
        frame[name] = values
    return frame


def cov(*shares) -> pd.DataFrame:
    rows = [(f"2025-{i + 1:02d}", 1000, round(share * 1000), share) for i, share in enumerate(shares)]
    return pd.DataFrame(rows, columns=["month", "expected", "stored", "share"])


def run(bets=None, counts=None, s=SETTINGS, coverage=None, split=SPLIT, flagged=0):
    bets = make_bets() if bets is None else bets
    counts = {"signals": 300} if counts is None else counts
    coverage = cov(1.0) if coverage is None else coverage
    return health.health_checks(bets, counts, s, coverage, split, flagged)


def codes(checks) -> list[str]:
    return [check.code for check in checks]


def with_all(**summary) -> dict:
    return {**SPLIT, "all": {"n": 300, **summary}}


def test_clean_run_has_no_checks():
    assert run() == []


def test_coverage_below_95_is_an_error():
    checks = run(coverage=cov(0.94))

    assert checks[0] == health.Check(
        "error", "coverage", "Only 94.0% of the range's windows are synced (minimum 95%)."
    )


def test_coverage_at_95_is_fine():
    assert "coverage" not in codes(run(coverage=cov(0.95)))


def test_coverage_with_nothing_expected_says_no_window_has_closed_yet():
    empty = pd.DataFrame({"month": [], "expected": [], "stored": [], "share": []})

    assert run(coverage=empty)[0] == health.Check(
        "error", "coverage", "No window of this range has closed yet."
    )


def test_coverage_never_rounds_up_to_the_minimum():
    frame = pd.DataFrame(
        {"month": ["2026-01"], "expected": [10_000], "stored": [9_499], "share": [0.9499]}
    )

    (check,) = [check for check in run(coverage=frame) if check.code == "coverage"]

    assert check.message == "Only 94.9% of the range's windows are synced (minimum 95%)."


def test_coverage_month_below_80_is_a_warning_per_month():
    checks = run(coverage=cov(0.79, 1.0, 0.5, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0))

    months = [check for check in checks if check.code == "coverage_month"]
    assert [check.message for check in months] == [
        "2025-01: only 79.0% of its windows are synced.",
        "2025-03: only 50.0% of its windows are synced.",
    ]
    assert all(check.level == "warning" for check in months)


def test_coverage_month_at_80_is_fine():
    assert "coverage_month" not in codes(run(coverage=cov(0.8, *[1.0] * 9)))


def test_last_quote_is_an_error():
    s = BacktestSettings(asset="btc", duration="5m", start_ts=START, end_ts=END, fill="last_quote")

    checks = run(s=s)

    assert checks == [
        health.Check(
            "error",
            "last_quote",
            "Prices come from quotes before the decision (last_quote): "
            "not tradable in TWAP regimes or intrabar.",
        )
    ]


def test_fill_delay_over_20_percent_warns():
    delays = [61.0] * 61 + [2.0] * 239

    checks = run(bets=make_bets(entry_delay_s=delays))

    assert health.Check(
        "warning", "fill_delay", "20.3% of bets were filled more than 60 s after the decision."
    ) in checks


def test_fill_delay_edge_is_fine():
    delays = [61.0] * 60 + [60.0] * 20 + [2.0] * 220

    assert "fill_delay" not in codes(run(bets=make_bets(entry_delay_s=delays)))


def test_lost_signals_over_10_percent_warns():
    checks = run(counts={"signals": 100, "no_price": 6, "no_fill": 5})

    assert health.Check("warning", "lost_signals", "11.0% of signals got no price or fill.") in checks


def test_lost_signals_counts_no_trades():
    assert "lost_signals" in codes(run(counts={"signals": 100, "no_trades": 11}))


def test_lost_signals_edge_is_fine():
    assert "lost_signals" not in codes(run(counts={"signals": 100, "no_price": 5, "no_fill": 5}))


def test_lost_signals_without_signals_is_fine():
    assert "lost_signals" not in codes(run(counts={}))


def test_few_big_wins_triggers():
    pnl = [5.0] * 10 + [-0.5] * 100 + [0.1] * 190

    checks = run(bets=make_bets(pnl=pnl))

    assert health.Check(
        "warning", "few_big_wins", "Without its 10 best bets the run loses money."
    ) in checks


def test_few_big_wins_broad_profit_is_fine():
    assert "few_big_wins" not in codes(run(bets=make_bets(pnl=[1.0] * 300)))


def test_few_big_wins_skipped_when_run_loses():
    assert "few_big_wins" not in codes(run(bets=make_bets(pnl=[5.0] * 10 + [-5.0] * 290)))


def test_few_big_wins_exactly_zero_without_best_warns():
    assert "few_big_wins" in codes(run(bets=make_bets(pnl=[5.0] * 10 + [0.0] * 290)))


def test_few_big_wins_just_above_zero_is_fine():
    assert "few_big_wins" not in codes(run(bets=make_bets(pnl=[5.0] * 10 + [0.01] * 290)))


def test_clustered_over_20_percent_is_info():
    checks = run(bets=make_bets(first_touch=[True] * 230 + [False] * 70))

    assert health.Check(
        "info", "clustered", "23.3% of bets repeat a level and side within 3 windows."
    ) in checks


def test_clustered_edge_is_fine():
    assert "clustered" not in codes(run(bets=make_bets(first_touch=[True] * 240 + [False] * 60)))


def test_clustered_checks_skipped_without_first_touch():
    bets = make_bets().drop(columns=["first_touch"])

    assert not {"clustered", "cluster_flip"} & set(codes(run(bets=bets)))


def test_cluster_flip_when_signs_differ():
    won = [True] * 20 + [False] * 30 + [True] * 50
    bets = make_bets(n=100, first_touch=[True] * 50 + [False] * 50, won=won)

    checks = run(bets=bets)

    assert health.Check(
        "warning", "cluster_flip", "The first bet per level has the opposite edge to all bets."
    ) in checks


def test_cluster_flip_same_sign_is_fine():
    won = [True] * 40 + [False] * 10 + [True] * 40 + [False] * 10
    bets = make_bets(n=100, first_touch=[True] * 50 + [False] * 50, won=won)

    assert "cluster_flip" not in codes(run(bets=bets))


def test_cluster_flip_zero_edge_is_fine():
    assert "cluster_flip" not in codes(run(bets=make_bets(first_touch=[True, False] * 150)))


def test_mixed_regimes():
    checks = run(bets=make_bets(regime=["b"] * 100 + ["a"] * 200))

    assert health.Check("warning", "mixed_regimes", "The run mixes resolution rules: a, b.") in checks


def test_single_regime_is_fine():
    assert "mixed_regimes" not in codes(run())


def test_few_bets_under_200():
    checks = run(bets=make_bets(n=199))

    assert health.Check("warning", "few_bets", "Only 199 bets: too few to judge (200+).") in checks


def test_200_bets_is_fine():
    assert "few_bets" not in codes(run(bets=make_bets(n=200)))


def test_empty_bets_does_not_crash():
    checks = run(bets=make_bets(n=0), counts={"signals": 0})

    assert health.Check("warning", "few_bets", "Only 0 bets: too few to judge (200+).") in checks


def test_clustered_significance():
    checks = run(split=with_all(p_value=0.01, p_boot=0.2))

    assert health.Check(
        "warning",
        "clustered_significance",
        "Significant per bet (p 0.010) but not per day (p_boot 0.200): bets cluster.",
    ) in checks


def test_clustered_significance_not_when_both_or_neither_or_nan():
    assert "clustered_significance" not in codes(run(split=with_all(p_value=0.01, p_boot=0.02)))
    assert "clustered_significance" not in codes(run(split=with_all(p_value=0.2, p_boot=0.3)))
    assert "clustered_significance" not in codes(
        run(split=with_all(p_value=0.01, p_boot=float("nan")))
    )


def test_small_holdout():
    small = {**SPLIT, "holdout": {"n": 49}}
    edge = {**SPLIT, "holdout": {"n": 50}}

    assert health.Check("warning", "small_holdout", "The holdout has only 49 bets.") in run(split=small)
    assert "small_holdout" not in codes(run(split=edge))


def test_fee_unknown():
    checks = run(counts={"signals": 300, "fee_unknown": 4})

    assert health.Check(
        "warning", "fee_unknown", "4 windows have fees without a usable schedule and were skipped."
    ) in checks


def test_unresolved():
    checks = run(counts={"signals": 300, "unresolved": 2})

    assert health.Check("info", "unresolved", "2 windows are not resolved yet.") in checks


def test_worth_a_gate():
    checks = run(flagged=3)

    assert health.Check("info", "worth_a_gate", "3 condition groups stand out in Diagnostics.") in checks
    assert "worth_a_gate" not in codes(run(flagged=0))


def test_order_is_error_warning_info_then_table_order():
    s = BacktestSettings(asset="btc", duration="5m", start_ts=START, end_ts=END, fill="last_quote")
    checks = run(
        s=s,
        bets=make_bets(first_touch=[True] * 200 + [False] * 100),
        counts={"signals": 300, "fee_unknown": 1, "unresolved": 1},
        coverage=cov(0.5),
        split={**SPLIT, "holdout": {"n": 10}},
        flagged=1,
    )

    assert codes(checks) == [
        "coverage",
        "last_quote",
        "coverage_month",
        "small_holdout",
        "fee_unknown",
        "clustered",
        "unresolved",
        "worth_a_gate",
    ]


def test_the_late_fill_thresholds_are_the_fill_notes():
    from po3bt import ui_model

    assert (health.LATE_FILL_S, health.LATE_FILL_WARN_ABOVE) == (60, 0.2)
    assert health.LATE_FILL_S is ui_model.LATE_FILL_S
    assert not hasattr(health, "SLOW_FILL_S") and not hasattr(health, "MAX_SLOW_FILLS")
