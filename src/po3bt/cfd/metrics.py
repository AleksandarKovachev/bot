"""Edge statistics for CFD trades in R: is the mean R above 0, or just luck?

p_value is a one-sided t-test of mean R > 0 over the trades. p_boot resamples whole UTC days of
trades (trades on one day are not independent): the share of resamples whose total R is <= 0,
with the 2.5 / 97.5 percentiles of the resampled mean R as its CI.
"""

import math

import numpy as np
import pandas as pd
from scipy.stats import ttest_1samp

BOOT_REPS = 2000
BOOT_SEED = 0
SECONDS_PER_DAY = 86_400
SUMMARY_KEYS = (
    "n", "wins", "win_rate", "avg_r", "total_r", "profit_factor", "max_drawdown_r",
    "longest_losing_streak", "t_stat", "p_value", "p_boot", "r_ci_low", "r_ci_high",
)  # fmt: skip


def day_block_bootstrap(
    trades: pd.DataFrame, reps: int = BOOT_REPS, seed: int = BOOT_SEED
) -> tuple[float, float, float]:
    nan = math.nan
    if len(trades) == 0:
        return nan, nan, nan
    day = trades["start_ts"].to_numpy(dtype=np.int64) // SECONDS_PER_DAY
    _, inverse = np.unique(day, return_inverse=True)
    per_day = np.zeros((inverse.max() + 1, 2))
    counts_and_r = np.column_stack((np.ones(len(trades)), trades["r"].to_numpy(float)))
    np.add.at(per_day, inverse, counts_and_r)
    drawn = np.random.default_rng(seed).integers(0, len(per_day), size=(reps, len(per_day)))
    totals = per_day[drawn].sum(axis=1)
    mean_r = totals[:, 1] / totals[:, 0]
    low, high = np.percentile(mean_r, [2.5, 97.5])
    return float((totals[:, 1] <= 0).mean()), float(low), float(high)


def summary(trades: pd.DataFrame) -> dict:
    n = len(trades)
    if n == 0:
        return {key: (0 if key in ("n", "wins", "longest_losing_streak") else math.nan)
                for key in SUMMARY_KEYS} | {"total_r": 0.0, "max_drawdown_r": 0.0}  # fmt: skip
    ordered = trades.sort_values("start_ts", kind="stable")
    r = ordered["r"].to_numpy(dtype=float)
    won = r > 0
    gains, losses = r[won].sum(), -r[~won].sum()
    equity = np.concatenate(([0.0], np.cumsum(r)))
    drawdown = float((np.maximum.accumulate(equity) - equity).max())
    streak = longest = 0
    for w in won:
        streak = 0 if w else streak + 1
        longest = max(longest, streak)
    if n > 1 and r.std() > 0:
        test = ttest_1samp(r, 0.0, alternative="greater")
        t_stat, p_value = float(test.statistic), float(test.pvalue)
    else:
        t_stat = p_value = math.nan
    p_boot, ci_low, ci_high = day_block_bootstrap(ordered)
    return {
        "n": n,
        "wins": int(won.sum()),
        "win_rate": float(won.mean()),
        "avg_r": float(r.mean()),
        "total_r": float(r.sum()),
        "profit_factor": float(gains / losses) if losses > 0 else math.inf,
        "max_drawdown_r": drawdown,
        "longest_losing_streak": longest,
        "t_stat": t_stat,
        "p_value": p_value,
        "p_boot": p_boot,
        "r_ci_low": ci_low,
        "r_ci_high": ci_high,
    }


def breakdown(trades: pd.DataFrame, by: str) -> pd.DataFrame:
    """n, win_rate, avg_r and total_r per value of a trades column (e.g. tfs, cycles, session)."""
    if len(trades) == 0:
        return pd.DataFrame(columns=[by, "n", "win_rate", "avg_r", "total_r"])
    grouped = trades.groupby(by, sort=True)["r"]
    out = pd.DataFrame({
        "n": grouped.size(),
        "win_rate": grouped.apply(lambda r: float((r > 0).mean())),
        "avg_r": grouped.mean(),
        "total_r": grouped.sum(),
    })  # fmt: skip
    return out.reset_index()
