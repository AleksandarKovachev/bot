"""Signal diagnostics: does the signal know the direction, and more than the market price?"""

from collections.abc import Sequence

import numpy as np
import pandas as pd
from scipy.stats import binomtest

from po3bt.stats.metrics import day_block_bootstrap

CONDITIONS = (
    "vol_bucket", "trend_rel", "strength_bucket", "first_touch",
    "session", "hour", "weekday", "kind", "tfs", "regime",
)  # fmt: skip
FLAG_Q = 0.10
FLAG_MIN_N = 100
HORIZONS = (1, 2, 3)
TABLE_COLUMNS = ["condition", "group", "n", "hit_rate", "excess", "p_vs_rest", "q", "flagged"]
STRENGTH_LABELS = ["low", "mid", "high"]


def accuracy(bets: pd.DataFrame) -> dict:
    """Hit rate against a coin flip and against the market price, before fees.

    p_vs_half is the two-sided binomial p of the hits against 0.5. excess is the hit rate minus
    the mean entry, and its CI is the day-block bootstrap edge of the bets with fee_ps = 0.
    An empty input gives n = 0 and NaN for the rest.
    """
    n = len(bets)
    if n == 0:
        nan = float("nan")
        return {
            "n": 0, "hit_rate": nan, "p_vs_half": nan, "excess": nan,
            "excess_ci_low": nan, "excess_ci_high": nan,
        }  # fmt: skip

    wins = int(bets["won"].sum())
    hit_rate = wins / n
    free = bets.assign(fee_ps=0.0)
    if "pnl" not in free:
        free["pnl"] = free["won"].astype(float) - free["entry"]
    _, ci_low, ci_high = day_block_bootstrap(free)
    return {
        "n": n,
        "hit_rate": hit_rate,
        "p_vs_half": float(binomtest(wins, n, p=0.5).pvalue),
        "excess": hit_rate - float(bets["entry"].mean()),
        "excess_ci_low": ci_low,
        "excess_ci_high": ci_high,
    }


def strength_bucket(strength: pd.Series) -> pd.Series:
    """low / mid / high by terciles of the non-NaN strength; "n/a" for NaN.

    Fewer than 3 distinct values cannot be split into terciles and all get "all".
    """
    result = pd.Series("n/a", index=strength.index, dtype=object)
    valid = strength.notna()
    values = strength[valid]
    if values.nunique() < 3:
        result[valid] = "all"
        return result

    codes = pd.qcut(values, 3, labels=False, duplicates="drop")
    if codes.nunique() < 3:
        result[valid] = "all"
        return result
    result[valid] = codes.map(dict(enumerate(STRENGTH_LABELS)))
    return result


def bh(pvalues: Sequence[float]) -> list[float]:
    """Benjamini-Hochberg adjusted p-values: monotone, capped at 1, NaN kept and not counted."""
    p = np.asarray(pvalues, dtype=float)
    adjusted = np.full(len(p), np.nan)
    valid = np.flatnonzero(~np.isnan(p))
    m = len(valid)
    if m == 0:
        return adjusted.tolist()

    order = valid[np.argsort(p[valid], kind="stable")]
    scaled = p[order] * m / np.arange(1, m + 1)
    monotone = np.minimum.accumulate(scaled[::-1])[::-1]
    adjusted[order] = np.minimum(monotone, 1.0)
    return adjusted.tolist()


def condition_table(bets: pd.DataFrame) -> pd.DataFrame:
    """One row per group of every CONDITIONS column present, with hit rate and excess.

    p_vs_rest is the two-sided binomial p of the group's hits against the hit rate of the other
    groups of the same condition (NaN for a single group). q is bh over all rows, and flagged
    means q < FLAG_Q with at least FLAG_MIN_N bets.
    """
    frame = bets
    if "strength" in bets and "strength_bucket" not in bets:
        frame = bets.assign(strength_bucket=strength_bucket(bets["strength"]))

    rows = []
    for condition in CONDITIONS:
        if condition not in frame:
            continue
        total_n = int(frame[condition].notna().sum())
        total_wins = int(frame.loc[frame[condition].notna(), "won"].sum())
        for group, part in frame.groupby(condition, sort=True, observed=True):
            n = len(part)
            wins = int(part["won"].sum())
            rest_n = total_n - n
            p_vs_rest = float("nan")
            if n > 0 and rest_n > 0:
                rest_rate = (total_wins - wins) / rest_n
                p_vs_rest = float(binomtest(wins, n, p=rest_rate).pvalue)
            rows.append(
                {
                    "condition": condition,
                    "group": group,
                    "n": n,
                    "hit_rate": wins / n,
                    "excess": wins / n - float(part["entry"].mean()),
                    "p_vs_rest": p_vs_rest,
                }
            )

    table = pd.DataFrame(rows, columns=TABLE_COLUMNS[:6])
    table["q"] = bh(table["p_vs_rest"].tolist())
    table["flagged"] = (table["q"] < FLAG_Q) & (table["n"] >= FLAG_MIN_N)
    return table[TABLE_COLUMNS]


def horizon_table(bets: pd.DataFrame, markets: pd.DataFrame, window_s: int) -> pd.DataFrame:
    """Hit rate of the bets' direction against the market k - 1 windows later, k = 1, 2, 3.

    A bet scores when its dir matches the resolved outcome (Up = +1) of the market opening at
    start_ts + (k - 1) * window_s. Missing and unresolved markets are skipped.
    """
    resolved = markets[markets["outcome"].isin((0, 1))]
    direction = dict(zip(resolved["start_ts"], np.where(resolved["outcome"] == 1, 1, -1)))
    rows = []
    for k in HORIZONS:
        target = bets["start_ts"] + (k - 1) * window_s
        outcome = target.map(direction)
        known = outcome.notna()
        n = int(known.sum())
        hits = int((outcome[known] == bets.loc[known, "dir"]).sum())
        rows.append({"k": k, "n": n, "hit_rate": hits / n if n else float("nan")})
    return pd.DataFrame(rows, columns=["k", "n", "hit_rate"])
