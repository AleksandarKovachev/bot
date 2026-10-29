import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pandas as pd

from po3bt.search.space import FILTERS, Filter

Z_ONE_SIDED_95 = 1.6448536269514722
MONTHS_MIN_SPAN_S = 183 * 86_400
WEEK_S = 7 * 86_400
_EPOCH_MONDAY = 4 * 86_400  # 1970-01-05, the first Monday 00:00 UTC


@dataclass(frozen=True)
class WalkForward:
    picks: list[tuple[int, int, str | None]]
    oos_bets: pd.DataFrame


def apply_filter(bets: pd.DataFrame, f: Filter) -> pd.DataFrame:
    keep = bets["entry"] <= f.price_cap
    if f.sessions is not None:
        keep &= bets["session"].isin(f.sessions)
    return bets[keep]


def candidates(
    bets_by_hash: Mapping[str, pd.DataFrame], holdout_start: int, filters=FILTERS
) -> dict[str, pd.DataFrame]:
    out = {}
    for digest, bets in bets_by_hash.items():
        pre = bets[bets["start_ts"] < holdout_start]
        for f in filters:
            out[f"{digest}|{f.id}"] = apply_filter(pre, f)
    return out


def score(bets: pd.DataFrame) -> float:
    """Wilson lower bound of the win rate minus the break-even (mean entry + fee_ps).

    The same win rate and break-even that metrics.summary reports, without its bootstrap, which
    is too slow to run once per candidate and fold.
    """
    n = len(bets)
    if n == 0:
        return -math.inf
    wins = int(bets["won"].sum())
    break_even = float((bets["entry"] + bets["fee_ps"]).mean())
    return _wilson_lower(wins, n, Z_ONE_SIDED_95) - break_even


def _wilson_lower(wins: int, n: int, z: float) -> float:
    p = wins / n
    z2 = z * z
    center = p + z2 / (2 * n)
    half_width = z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n))
    return max(0.0, (center - half_width) / (1 + z2 / n))


def make_folds(start_ts: int, stop_ts: int) -> list[tuple[int, int]]:
    if stop_ts - start_ts >= MONTHS_MIN_SPAN_S:
        bounds = _month_bounds(start_ts, stop_ts)
    else:
        bounds = _week_bounds(start_ts, stop_ts)
    folds = []
    for lo, hi in zip(bounds, bounds[1:], strict=False):
        lo, hi = max(lo, start_ts), min(hi, stop_ts)
        if lo < hi:
            folds.append((lo, hi))
    return folds


def _week_bounds(start_ts: int, stop_ts: int) -> list[int]:
    first = start_ts - (start_ts - _EPOCH_MONDAY) % WEEK_S
    return list(range(first, stop_ts + WEEK_S, WEEK_S))


def _month_bounds(start_ts: int, stop_ts: int) -> list[int]:
    cursor = datetime.fromtimestamp(start_ts, tz=timezone.utc).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    bounds = []
    while True:
        bounds.append(int(cursor.timestamp()))
        if bounds[-1] >= stop_ts:
            return bounds
        cursor = (cursor + timedelta(days=32)).replace(day=1)


def walk_forward(
    cands: Mapping[str, pd.DataFrame], folds: list[tuple[int, int]], min_bets_per_fold: int
) -> WalkForward:
    if len(folds) < 3:
        raise ValueError(f"need at least 3 folds before the holdout, got {len(folds)}")
    picks: list[tuple[int, int, str | None]] = []
    parts = []
    for i in range(2, len(folds)):
        lo, hi = folds[i]
        train = {
            key: bets[bets["start_ts"] < lo]
            for key, bets in cands.items()
        }
        key = _best(train, min_bets_per_fold * i)
        picks.append((lo, hi, key))
        if key is not None:
            bets = cands[key]
            parts.append(bets[(bets["start_ts"] >= lo) & (bets["start_ts"] < hi)])
    oos = pd.concat(parts) if parts else _empty_like(cands)
    return WalkForward(picks, oos)


def _empty_like(cands: Mapping[str, pd.DataFrame]) -> pd.DataFrame:
    for bets in cands.values():
        return bets.iloc[0:0]
    return pd.DataFrame()


def _best(cands: Mapping[str, pd.DataFrame], min_bets: int) -> str | None:
    best = None
    for key, bets in cands.items():
        if len(bets) < min_bets or len(bets) == 0:
            continue
        rank = (-score(bets), -float(bets["pnl"].sum()), key)
        if best is None or rank < best[0]:
            best = (rank, key)
    return None if best is None else best[1]


def recommend(
    cands: Mapping[str, pd.DataFrame], n_folds: int, min_bets_per_fold: int
) -> str | None:
    return _best(cands, min_bets_per_fold * n_folds)


def fold_pnls(bets: pd.DataFrame, folds: list[tuple[int, int]]) -> list[float]:
    return [
        float(bets.loc[(bets["start_ts"] >= lo) & (bets["start_ts"] < hi), "pnl"].sum())
        for lo, hi in folds
    ]


def holm(pvalues: Sequence[float]) -> list[float]:
    valid = sorted(
        (p, i) for i, p in enumerate(pvalues) if not math.isnan(p)
    )
    m = len(valid)
    out = [math.nan] * len(pvalues)
    running = 0.0
    for rank, (p, i) in enumerate(valid):
        running = max(running, min(1.0, (m - rank) * p))
        out[i] = running
    return out
