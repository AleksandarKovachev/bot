"""Edge statistics for a backtest's bets: is the win rate above break-even, or just luck?"""

import math

import numpy as np
import pandas as pd
from scipy.stats import binomtest

Z_95 = 1.959963984540054  # two-sided 95% standard-normal quantile

SUMMARY_KEYS = (
    "n", "wins", "win_rate", "break_even", "p_value", "ci_low", "ci_high",
    "pnl", "roi", "max_drawdown", "longest_losing_streak", "avg_entry",
)  # fmt: skip
BREAKDOWN_BY = frozenset(
    {
        "tfs", "kind", "session", "hour", "weekday", "regime", "fee_regime", "entry_bucket",
        "signal", "smt_cycle",
    }
)  # fmt: skip

ENTRY_EDGES = (0.50, 0.52, 0.55, 0.60)
ENTRY_BUCKETS = ("<0.50", "0.50-0.52", "0.52-0.55", "0.55-0.60", ">=0.60")


def summary(bets: pd.DataFrame) -> dict:
    """Win rate against break-even, with a one-sided binomial p-value and a Wilson 95% CI.

    break_even is the mean of entry + fee_ps, the win rate at which the bets earn nothing, and
    p_value is the chance of winning at least this often if the true win rate were break_even.
    roi is pnl over the total stake. max_drawdown is the largest fall of the cumulative pnl from
    its running peak, with the equity starting at 0, and longest_losing_streak counts
    consecutive losses; both follow start_ts order.

    An empty input gives n = wins = 0, pnl = max_drawdown = 0.0, streak 0 and NaN for the rest.
    """
    n = len(bets)
    if n == 0:
        return _empty_summary()

    ordered = bets.sort_values("start_ts", kind="stable")
    won = ordered["won"].to_numpy(dtype=bool)
    pnl = ordered["pnl"].to_numpy(dtype=float)
    wins = int(won.sum())
    break_even = float((ordered["entry"] + ordered["fee_ps"]).mean())
    ci_low, ci_high = _wilson_interval(wins, n)

    return {
        "n": n,
        "wins": wins,
        "win_rate": wins / n,
        "break_even": break_even,
        "p_value": float(binomtest(wins, n, p=break_even, alternative="greater").pvalue),
        "ci_low": ci_low,
        "ci_high": ci_high,
        "pnl": float(pnl.sum()),
        "roi": float(pnl.sum() / ordered["stake"].sum()),
        "max_drawdown": _max_drawdown(pnl),
        "longest_losing_streak": _longest_losing_streak(won),
        "avg_entry": float(ordered["entry"].mean()),
    }


def split_summary(bets: pd.DataFrame) -> dict[str, dict]:
    """Summaries of all bets, the in-sample bets and the holdout bets."""
    holdout = bets["holdout"].astype(bool)
    return {
        "all": summary(bets),
        "in_sample": summary(bets[~holdout]),
        "holdout": summary(bets[holdout]),
    }


def breakdown(bets: pd.DataFrame, by: str) -> pd.DataFrame:
    """One summary row per value of `by`, sorted by that value.

    entry_bucket groups the entry price into half-open [lo, hi) buckets and is ordered from the
    cheapest bucket to the dearest rather than alphabetically.
    """
    if by not in BREAKDOWN_BY:
        raise ValueError(f"unknown breakdown {by!r}, expected one of {sorted(BREAKDOWN_BY)}")
    columns = [by, *SUMMARY_KEYS]
    if len(bets) == 0:
        return pd.DataFrame(columns=columns)

    if by == "entry_bucket":
        bets = bets.assign(entry_bucket=_entry_bucket(bets["entry"]))
    rows = [
        {by: key, **summary(group)} for key, group in bets.groupby(by, sort=True, observed=True)
    ]
    return pd.DataFrame(rows, columns=columns)


def equity_curve(bets: pd.DataFrame) -> pd.Series:
    """Cumulative pnl indexed by start_ts, in time order."""
    ordered = bets.sort_values("start_ts", kind="stable")
    return pd.Series(
        ordered["pnl"].cumsum().to_numpy(dtype=float),
        index=pd.Index(ordered["start_ts"].to_numpy(), name="start_ts"),
        name="equity",
    )


def _empty_summary() -> dict:
    nan = float("nan")
    return {
        "n": 0,
        "wins": 0,
        "win_rate": nan,
        "break_even": nan,
        "p_value": nan,
        "ci_low": nan,
        "ci_high": nan,
        "pnl": 0.0,
        "roi": nan,
        "max_drawdown": 0.0,
        "longest_losing_streak": 0,
        "avg_entry": nan,
    }


def _wilson_interval(wins: int, n: int) -> tuple[float, float]:
    p = wins / n
    z2 = Z_95 * Z_95
    denominator = 1 + z2 / n
    center = (p + z2 / (2 * n)) / denominator
    half_width = Z_95 * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / denominator
    return max(0.0, center - half_width), min(1.0, center + half_width)


def _max_drawdown(pnl: np.ndarray) -> float:
    equity = np.concatenate(([0.0], np.cumsum(pnl)))
    return float((np.maximum.accumulate(equity) - equity).max())


def _longest_losing_streak(won: np.ndarray) -> int:
    longest = current = 0
    for bet_won in won:
        current = 0 if bet_won else current + 1
        longest = max(longest, current)
    return longest


def _entry_bucket(entry: pd.Series) -> pd.Categorical:
    # Round away float noise such as 0.5499999999999999 so a price on an edge lands above it.
    return pd.cut(
        entry.round(9),
        bins=[-math.inf, *ENTRY_EDGES, math.inf],
        labels=list(ENTRY_BUCKETS),
        right=False,
    )
