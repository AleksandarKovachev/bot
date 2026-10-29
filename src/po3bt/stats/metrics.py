"""Edge statistics for a backtest's bets: is the win rate above break-even, or just luck?"""

import math

import numpy as np
import pandas as pd
from scipy.stats import binomtest

from po3bt.sim.fees import bet_result, fee_per_share

Z_95 = 1.959963984540054  # two-sided 95% standard-normal quantile

SUMMARY_KEYS = (
    "n", "wins", "win_rate", "break_even", "p_value", "ci_low", "ci_high",
    "pnl", "roi", "max_drawdown", "longest_losing_streak", "avg_entry",
    "p_boot", "edge_ci_low", "edge_ci_high",
)  # fmt: skip
BREAKDOWN_BY = frozenset(
    {
        "tfs", "kind", "session", "hour", "weekday", "regime", "fee_regime", "entry_bucket",
        "signal", "smt_cycle", "month",
    }
)  # fmt: skip

BOOT_REPS = 2000
BOOT_SEED = 0
SECONDS_PER_DAY = 86_400
PRICE_CAP = 0.99

ENTRY_EDGES = (0.50, 0.52, 0.55, 0.60)
ENTRY_BUCKETS = ("<0.50", "0.50-0.52", "0.52-0.55", "0.55-0.60", ">=0.60")


def summary(bets: pd.DataFrame) -> dict:
    """Win rate against break-even, with a one-sided binomial p-value and a Wilson 95% CI.

    break_even is the mean of entry + fee_ps, the win rate at which the bets earn nothing, and
    p_value is the chance of winning at least this often if the true win rate were break_even.
    roi is pnl over the total stake. max_drawdown is the largest fall of the cumulative pnl from
    its running peak, with the equity starting at 0, and longest_losing_streak counts
    consecutive losses; both follow start_ts order.

    p_boot and edge_ci_low / edge_ci_high come from day_block_bootstrap.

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
    p_boot, edge_ci_low, edge_ci_high = day_block_bootstrap(ordered)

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
        "p_boot": p_boot,
        "edge_ci_low": edge_ci_low,
        "edge_ci_high": edge_ci_high,
    }


def day_block_bootstrap(
    bets: pd.DataFrame, reps: int = BOOT_REPS, seed: int = BOOT_SEED
) -> tuple[float, float, float]:
    """(p_boot, edge_ci_low, edge_ci_high) from resampling whole UTC days of bets.

    Bets are aggregated per UTC day of start_ts (n, wins, sum of break-even, sum of pnl), and
    each of the reps draws as many days as there are, with replacement. p_boot is the share of
    reps whose pnl is <= 0; the CI is the 2.5 and 97.5 percentiles of the reps' edge, wins / n
    minus the mean break-even. Resampling days keeps the correlation of same-day bets that a
    per-bet test ignores. Empty input gives NaN for all three.
    """
    nan = float("nan")
    if len(bets) == 0:
        return nan, nan, nan

    day = bets["start_ts"].to_numpy(dtype=np.int64) // SECONDS_PER_DAY
    _, inverse = np.unique(day, return_inverse=True)
    columns = np.column_stack(
        (
            np.ones(len(bets)),
            bets["won"].to_numpy(dtype=float),
            (bets["entry"] + bets["fee_ps"]).to_numpy(dtype=float),
            bets["pnl"].to_numpy(dtype=float),
        )
    )
    per_day = np.zeros((inverse.max() + 1, 4))
    np.add.at(per_day, inverse, columns)

    drawn = np.random.default_rng(seed).integers(0, len(per_day), size=(reps, len(per_day)))
    totals = per_day[drawn].sum(axis=1)
    edge = (totals[:, 1] - totals[:, 2]) / totals[:, 0]
    low, high = np.percentile(edge, [2.5, 97.5])
    return float((totals[:, 3] <= 0).mean()), float(low), float(high)


def edge_at(bets: pd.DataFrame, extra: float) -> dict:
    """The bets re-priced `extra` higher per share: n, win_rate, break_even, edge, pnl, roi.

    Each entry becomes min(entry + extra, 0.99), the fee is recomputed at that price from the
    bet's fee_rate and fee_exponent (a fee_rate of 0 means no fee) and the pnl with bet_result.
    edge is win_rate - break_even. An empty input gives n = 0, pnl = 0.0 and NaN for the rest.
    """
    n = len(bets)
    if n == 0:
        nan = float("nan")
        return {"n": 0, "win_rate": nan, "break_even": nan, "edge": nan, "pnl": 0.0, "roi": nan}

    prices = np.minimum(bets["entry"].to_numpy(dtype=float) + extra, PRICE_CAP)
    fees = np.array(
        [
            fee_per_share(price, rate, exponent, rate != 0)
            for price, rate, exponent in zip(
                prices, bets["fee_rate"], bets["fee_exponent"], strict=True
            )
        ]
    )
    stakes = bets["stake"].to_numpy(dtype=float)
    won = bets["won"].to_numpy(dtype=bool)
    pnl = float(
        sum(
            bet_result(stake, price, fee, bet_won)
            for stake, price, fee, bet_won in zip(stakes, prices, fees, won, strict=True)
        )
    )
    win_rate = float(won.mean())
    break_even = float((prices + fees).mean())
    return {
        "n": n,
        "win_rate": win_rate,
        "break_even": break_even,
        "edge": win_rate - break_even,
        "pnl": pnl,
        "roi": pnl / float(stakes.sum()),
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
    elif by == "month":
        bets = bets.assign(month=_utc_month(bets["start_ts"]))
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
        "p_boot": nan,
        "edge_ci_low": nan,
        "edge_ci_high": nan,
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


def _utc_month(start_ts: pd.Series) -> pd.Series:
    return pd.to_datetime(start_ts, unit="s", utc=True).dt.strftime("%Y-%m")


def _entry_bucket(entry: pd.Series) -> pd.Categorical:
    # Round away float noise such as 0.5499999999999999 so a price on an edge lands above it.
    return pd.cut(
        entry.round(9),
        bins=[-math.inf, *ENTRY_EDGES, math.inf],
        labels=list(ENTRY_BUCKETS),
        right=False,
    )
