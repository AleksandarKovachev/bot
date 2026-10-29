"""Ranked list of errors, warnings and notes about a backtest run, so silent problems are visible."""

import math
from dataclasses import dataclass

import pandas as pd

from po3bt.data.coverage import (
    COVERAGE_MIN,
    COVERAGE_MIN_TEXT,
    NO_CLOSED_WINDOW,
    floor_pct,
    range_share,
)
from po3bt.settings import BacktestSettings
from po3bt.ui_model import LATE_FILL_S, LATE_FILL_WARN_ABOVE, fmt_p, fmt_pct

MIN_MONTH_SHARE = 0.80
MAX_LOST_SIGNALS = 0.10
TOP_BETS = 10
MAX_CLUSTERED = 0.20
MIN_BETS = 200
MIN_HOLDOUT = 50
SIGNIFICANT = 0.05
LEVELS = ("error", "warning", "info")


@dataclass(frozen=True)
class Check:
    level: str
    code: str
    message: str


def health_checks(
    bets: pd.DataFrame,
    counts: dict[str, int],
    s: BacktestSettings,
    coverage: pd.DataFrame,
    split: dict,
    flagged_groups: int = 0,
) -> list[Check]:
    """Return the checks that fire, errors first, then warnings, then notes, each in table order."""
    n = len(bets)
    checks: list[Check] = []

    def add(level: str, code: str, message: str) -> None:
        checks.append(Check(level, code, message))

    share = range_share(coverage)
    if math.isnan(share):
        add("error", "coverage", NO_CLOSED_WINDOW)
    elif share < COVERAGE_MIN:
        add(
            "error",
            "coverage",
            f"Only {floor_pct(share)} of the range's windows are synced (minimum {COVERAGE_MIN_TEXT}).",
        )
    for month, month_share in zip(coverage["month"], coverage["share"]):
        if month_share < MIN_MONTH_SHARE:
            add("warning", "coverage_month", f"{month}: only {floor_pct(month_share)} of its windows are synced.")

    if s.fill == "last_quote":
        add(
            "error",
            "last_quote",
            "Prices come from quotes before the decision (last_quote): "
            "not tradable in TWAP regimes or intrabar.",
        )

    if n:
        slow = float((bets["entry_delay_s"] > LATE_FILL_S).mean())
        if slow > LATE_FILL_WARN_ABOVE:
            add(
                "warning",
                "fill_delay",
                f"{fmt_pct(slow)} of bets were filled more than {LATE_FILL_S} s after the decision.",
            )

    signals = counts.get("signals", 0)
    if signals:
        lost = (counts.get("no_price", 0) + counts.get("no_fill", 0) + counts.get("no_trades", 0)) / signals
        if lost > MAX_LOST_SIGNALS:
            add("warning", "lost_signals", f"{fmt_pct(lost)} of signals got no price or fill.")

    if n:
        total = float(bets["pnl"].sum())
        without_best = total - float(bets["pnl"].nlargest(TOP_BETS).sum())
        if total > 0 and without_best <= 0:
            add("warning", "few_big_wins", "Without its 10 best bets the run loses money.")

    has_first_touch = n > 0 and "first_touch" in bets
    if has_first_touch:
        first = bets["first_touch"].fillna(True).astype(bool)
        repeated = float((~first).mean())
        if repeated > MAX_CLUSTERED:
            add("info", "clustered", f"{fmt_pct(repeated)} of bets repeat a level and side within 3 windows.")
        all_edge = _edge(bets)
        first_edge = _edge(bets[first])
        if all_edge * first_edge < 0:
            add("warning", "cluster_flip", "The first bet per level has the opposite edge to all bets.")

    if n:
        regimes = sorted(bets["regime"].dropna().unique())
        if len(regimes) > 1:
            add("warning", "mixed_regimes", f"The run mixes resolution rules: {', '.join(map(str, regimes))}.")

    if n < MIN_BETS:
        add("warning", "few_bets", f"Only {n} bets: too few to judge (200+).")

    p_value = split["all"].get("p_value", math.nan)
    p_boot = split["all"].get("p_boot", math.nan)
    if p_value < SIGNIFICANT and p_boot >= SIGNIFICANT:
        add(
            "warning",
            "clustered_significance",
            f"Significant per bet (p {fmt_p(p_value)}) but not per day (p_boot {fmt_p(p_boot)}): bets cluster.",
        )

    holdout_n = split["holdout"]["n"]
    if holdout_n < MIN_HOLDOUT:
        add("warning", "small_holdout", f"The holdout has only {holdout_n} bets.")

    fee_unknown = counts.get("fee_unknown", 0)
    if fee_unknown:
        add("warning", "fee_unknown", f"{fee_unknown} windows have fees without a usable schedule and were skipped.")

    unresolved = counts.get("unresolved", 0)
    if unresolved:
        add("info", "unresolved", f"{unresolved} windows are not resolved yet.")

    if flagged_groups:
        add("info", "worth_a_gate", f"{flagged_groups} condition groups stand out in Diagnostics.")

    return sorted(checks, key=lambda check: LEVELS.index(check.level))


def _edge(bets: pd.DataFrame) -> float:
    """Win rate minus the mean price paid (entry plus fee per share)."""
    if bets.empty:
        return 0.0
    return float(bets["won"].astype(float).mean() - (bets["entry"] + bets["fee_ps"]).mean())
