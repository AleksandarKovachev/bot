import math
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from po3bt.search.space import BASELINE_FILTER, Filter, filters_for
from po3bt.search.spec import check_profile
from po3bt.settings import BacktestSettings

Z_ONE_SIDED_95 = 1.6448536269514722
Z_ONE_SIDED_99 = 2.3263478740408408
Z_AGGRESSIVE = 1.0
MONTHS_MIN_SPAN_S = 183 * 86_400
WEEK_S = 7 * 86_400
_EPOCH_MONDAY = 4 * 86_400  # 1970-01-05, the first Monday 00:00 UTC


@dataclass(frozen=True)
class WalkForward:
    picks: list[tuple[int, int, str | None]]
    oos_bets: pd.DataFrame


def apply_filter(bets: pd.DataFrame, f: Filter) -> pd.DataFrame:
    return bets[_keep(bets, f)]


def _keep(bets: pd.DataFrame, f: Filter) -> pd.Series:
    keep = bets["entry"] <= f.price_cap
    if f.sessions is not None:
        keep &= bets["session"].isin(f.sessions)
    return keep


class Candidates(Mapping):
    """The bets of each candidate, "<settings hash>|<filter id>", built when asked for.

    It holds each configuration's bets once, plus the row positions of every filter: one
    filtered copy per filter of every configuration would multiply the finder's memory by the
    number of filters. A candidate is the same frame the filter's mask would give.
    """

    def __init__(
        self, frames: Mapping[str, pd.DataFrame], rows: dict[str, tuple[str, np.ndarray]]
    ) -> None:
        self._frames = frames
        self._rows = rows  # key -> (settings hash, row positions in its frame)

    def __getitem__(self, key: str) -> pd.DataFrame:
        digest, positions = self._rows[key]
        return self._frames[digest].take(positions)

    def __contains__(self, key: object) -> bool:
        return key in self._rows

    def __iter__(self) -> Iterator[str]:
        return iter(self._rows)

    def __len__(self) -> int:
        return len(self._rows)


def candidates(
    bets_by_hash: Mapping[str, pd.DataFrame],
    holdout_start: int,
    filters: Sequence[Filter] | None = None,
    profile: str = "balanced",
) -> Candidates:
    """Candidates to select from: each config's bets before holdout_start under the filters
    (the profile's, by default)."""
    if filters is None:
        filters = filters_for(profile)
    rows = {}
    for digest, bets in bets_by_hash.items():
        pre = (bets["start_ts"] < holdout_start).to_numpy()
        small = len(bets) < 2**31
        for f in filters:
            positions = np.flatnonzero(pre & _keep(bets, f).to_numpy())
            rows[f"{digest}|{f.id}"] = (digest, positions.astype(np.int32) if small else positions)
    return Candidates(bets_by_hash, rows)


def baseline_candidates(
    bets_by_hash: Mapping[str, pd.DataFrame],
    settings_by_hash: Mapping[str, BacktestSettings],
    holdout_start: int,
) -> Candidates:
    """Every baseline config on the unfiltered bets, whatever the profile's filters are."""
    baselines = {
        digest: bets
        for digest, bets in bets_by_hash.items()
        if settings_by_hash[digest].signal == "baseline"
    }
    return candidates(baselines, holdout_start, (BASELINE_FILTER,))


def min_bets_factor(profile: str) -> int:
    check_profile(profile)
    return 2 if profile == "conservative" else 1


def score(bets: pd.DataFrame, profile: str = "balanced") -> float:
    """The selection score of the bets under the profile; -inf means not eligible.

    Conservative and balanced: Wilson lower bound of the win rate minus the break-even (mean
    entry + fee_ps), at z = 2.326 and 1.645. Aggressive: the PnL, when the bound at z = 1.0
    still clears the break-even.

    The same win rate and break-even that metrics.summary reports, without its bootstrap, which
    is too slow to run once per candidate and fold.
    """
    n = len(bets)
    return _score_from(
        n,
        int(bets["won"].sum()),
        float((bets["entry"] + bets["fee_ps"]).sum()) if n else 0.0,
        float(bets["pnl"].sum()),
        profile,
    )


def _score_from(
    n: int, wins: int, break_even_sum: float, pnl: float, profile: str = "balanced"
) -> float:
    check_profile(profile)
    if n == 0:
        return -math.inf
    if profile == "aggressive":
        bound = _wilson_lower(wins, n, Z_AGGRESSIVE) - break_even_sum / n
        return pnl if bound > 0 else -math.inf
    z = Z_ONE_SIDED_99 if profile == "conservative" else Z_ONE_SIDED_95
    return _wilson_lower(wins, n, z) - break_even_sum / n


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
    cands: Mapping[str, pd.DataFrame],
    folds: list[tuple[int, int]],
    min_bets_per_fold: int,
    profile: str = "balanced",
) -> WalkForward:
    if len(folds) < 3:
        raise ValueError(f"need at least 3 folds before the holdout, got {len(folds)}")
    keys = list(cands)
    min_bets_per_fold *= min_bets_factor(profile)
    totals = {key: _cumulative_totals(cands[key], folds) for key in keys}
    picks: list[tuple[int, int, str | None]] = []
    parts = []
    for i in range(2, len(folds)):
        lo, hi = folds[i]
        # Bin 0 holds the bets before the first fold, bin k + 1 fold k: training is bins 0..i.
        stats = {key: tuple(column[i] for column in totals[key]) for key in keys}
        key = _best_of(stats, min_bets_per_fold * i, profile)
        picks.append((lo, hi, key))
        if key is not None:
            bets = cands[key]
            parts.append(bets[(bets["start_ts"] >= lo) & (bets["start_ts"] < hi)])
    oos = pd.concat(parts, ignore_index=True) if parts else _empty_like(cands)
    return WalkForward(picks, oos)


def _cumulative_totals(bets: pd.DataFrame, folds: list[tuple[int, int]]) -> tuple:
    """Cumulative (n, wins, entry + fee_ps, pnl) over the bins before each fold's start."""
    bins = len(folds) + 1
    lows = [lo for lo, _ in folds]
    index = np.searchsorted(lows, bets["start_ts"].to_numpy(), side="right")
    weights = (
        None,
        bets["won"].to_numpy(dtype=float),
        (bets["entry"] + bets["fee_ps"]).to_numpy(dtype=float),
        bets["pnl"].to_numpy(dtype=float),
    )
    return tuple(
        np.cumsum(np.bincount(index, weights=w, minlength=bins)) for w in weights
    )


def _empty_like(cands: Mapping[str, pd.DataFrame]) -> pd.DataFrame:
    for bets in cands.values():
        return bets.iloc[0:0]
    return pd.DataFrame()


def _best_of(stats: Mapping[str, tuple], min_bets: int, profile: str) -> str | None:
    best = None
    for key, (n, wins, break_even_sum, pnl) in stats.items():
        if n < min_bets or n == 0:
            continue
        value = _score_from(int(n), int(round(wins)), float(break_even_sum), float(pnl), profile)
        if value == -math.inf:
            continue
        rank = (-value, -float(pnl), key)
        if best is None or rank < best[0]:
            best = (rank, key)
    return None if best is None else best[1]


def recommend(
    cands: Mapping[str, pd.DataFrame],
    n_folds: int,
    min_bets_per_fold: int,
    profile: str = "balanced",
) -> str | None:
    stats = {
        key: (
            len(bets),
            float(bets["won"].sum()),
            float((bets["entry"] + bets["fee_ps"]).sum()),
            float(bets["pnl"].sum()),
        )
        for key, bets in cands.items()
    }
    return _best_of(stats, min_bets_per_fold * min_bets_factor(profile) * n_folds, profile)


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
