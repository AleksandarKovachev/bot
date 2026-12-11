"""Score SMT strategies on CFD trades with the backtester's protocol.

A Strategy reads the SMT on several timeframes at once and combines them (any / all / at least
N agree, a conflict means no trade), optionally only in the direction of an SMT standing on a
higher "bias" timeframe (top-down). Its signals become trades (po3bt.cfd.sim).

research() never lets the result choose itself:
- the last holdout_weeks are LOCKED: no choice looks at them; the final pick is scored there once;
- walk-forward: for each fold from the third on, the candidate with the best training score
  (all earlier folds) trades that fold; the concatenated out-of-sample trades are the honest
  result, scored like any other;
- every candidate gets a p-value on the training span, adjusted for the number tried (Holm and
  Benjamini-Hochberg), so a lucky pick out of many is visible;
- a baseline trades the same decision times with a random direction and the same risk, so an
  edge that is only timing or volatility shows up as the baseline doing as well.
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from po3bt.cfd.metrics import summary
from po3bt.cfd.sim import TradeCfg, simulate
from po3bt.data.bars import ALL_TF_SECONDS, resample
from po3bt.indicator.po3 import auto_mult, dr_low_for, po3_series
from po3bt.indicator.smt import SmtSeries, smt_series
from po3bt.search.evaluate import holm, make_folds
from po3bt.signals.combine import CONFLICT_DIR, combine_dirs
from po3bt.signals.smt_signal import SmtCfg, smt_signal_series
from po3bt.timeutil import NY, session_of

MIN_TRADES_TO_PICK = 10
BASELINE_SEED = 0
WEEK_S = 7 * 86_400
SIGNAL_COLUMNS = ["decision_ts", "dir", "extreme", "dr_low", "dr_range", "tfs", "cycles"]


@dataclass(frozen=True)
class Strategy:
    tfs: tuple[str, ...]
    rule: str = "any"
    n: int = 1
    smt: SmtCfg = field(default_factory=lambda: SmtCfg(state="new"))
    bias_tf: str | None = None  # an SMT of the trade's side must stand on this TF's chart
    trade: TradeCfg = field(default_factory=TradeCfg)

    def key(self) -> str:
        bias = f" bias {self.bias_tf}" if self.bias_tf else ""
        t = self.trade
        target = f"{t.target_r:g}R" if t.target == "rr" else t.target
        rule = f"{self.rule}{self.n if self.rule == 'atleast' else ''}"
        cycles = "+".join(sorted(self.smt.cycles))
        return f"{'+'.join(self.tfs)} {rule} {self.smt.state} {cycles}{bias} -> {target}"


@dataclass(frozen=True)
class TfFrame:
    bars: pd.DataFrame
    smt: SmtSeries
    dr_low: np.ndarray
    dr_range: np.ndarray


def tf_frames(
    chart_1m: pd.DataFrame,
    corr_1m: Sequence[pd.DataFrame],
    tfs: Sequence[str],
    cycles: frozenset[str],
    kind: str,
    mintick: float,
    tol_pct: float = 0.0,
    inverted: Sequence[bool] = (),
) -> dict[str, TfFrame]:
    """The indicator on every timeframe, computed once for all strategies that use them."""
    out = {}
    for tf in tfs:
        bars = resample(chart_1m, tf).reset_index(drop=True)
        corr = [resample(frame, tf) for frame in corr_1m]
        tf_secs = ALL_TF_SECONDS[tf]
        po3 = po3_series(bars, tf_secs, mintick=mintick, kind=kind).to_numpy()
        close = bars["close"].to_numpy(dtype=float)
        mult = np.array([auto_mult(c, kind) for c in close])
        dr_low = np.array([dr_low_for(c, p, m) for c, p, m in zip(close, po3, mult)])
        smt = smt_series(bars, corr, tf_secs, cycles, tol_pct, inverted, kind == "crypto")
        out[tf] = TfFrame(bars, smt, dr_low, po3 / mult)
    return out


def _last_closed(close_ts: np.ndarray, decision_ts: np.ndarray) -> np.ndarray:
    # Index of each decision's last bar with close_ts <= decision_ts (-1: none yet).
    return np.searchsorted(close_ts, decision_ts, side="right") - 1


def signals(strategy: Strategy, frames: Mapping[str, TfFrame]) -> pd.DataFrame:
    """One row per decision (every close of the strategy's shortest timeframe) that trades."""
    tfs = sorted(strategy.tfs, key=ALL_TF_SECONDS.__getitem__)
    base = frames[tfs[0]]
    decision_ts = base.bars["close_ts"].to_numpy(dtype=np.int64)
    window = ALL_TF_SECONDS[tfs[0]]
    reads = {}
    for tf in tfs:
        sig = smt_signal_series(frames[tf].smt, ALL_TF_SECONDS[tf], strategy.smt)
        close_ts = sig["close_ts"].to_numpy(dtype=np.int64)
        idx = _last_closed(close_ts, decision_ts)
        fresh = (idx >= 0) & (close_ts[np.maximum(idx, 0)] > decision_ts - window)
        dirs = sig["dir"].to_numpy(dtype=np.int64)[np.maximum(idx, 0)]
        conflict = sig["reason"].to_numpy()[np.maximum(idx, 0)] == "conflict"
        at = np.maximum(idx, 0)
        reads[tf] = (np.where(fresh, dirs, 0), fresh & conflict, sig["y2"].to_numpy()[at],
                     sig["cycles"].to_numpy()[at], idx >= 0)  # fmt: skip
    bias = None
    if strategy.bias_tf:
        cfg = SmtCfg(cycles=strategy.smt.cycles, state="on_chart", min_corr=strategy.smt.min_corr)
        sig = smt_signal_series(frames[strategy.bias_tf].smt, ALL_TF_SECONDS[strategy.bias_tf], cfg)
        idx = _last_closed(sig["close_ts"].to_numpy(dtype=np.int64), decision_ts)
        bias = np.where(idx >= 0, sig["dir"].to_numpy(dtype=np.int64)[np.maximum(idx, 0)], 0)

    rows = []
    for i, ts in enumerate(decision_ts.tolist()):
        dirs = {tf: None if not reads[tf][4][i] else CONFLICT_DIR if reads[tf][1][i]
                else int(reads[tf][0][i]) for tf in tfs}  # fmt: skip
        direction, fired, reason = combine_dirs(dirs, strategy.rule, strategy.n)
        if reason != "signal" or (bias is not None and bias[i] != direction):
            continue
        extremes = [reads[tf][2][i] for tf in fired]
        extreme = max(extremes) if direction < 0 else min(extremes)
        cycles = "|".join(f"{tf}:{reads[tf][3][i]}" for tf in fired)
        rows.append((ts, direction, extreme, base.dr_low[i], base.dr_range[i], "+".join(fired),
                     cycles))  # fmt: skip
    return pd.DataFrame(rows, columns=SIGNAL_COLUMNS)


def with_context(trades: pd.DataFrame) -> pd.DataFrame:
    """Adds session, hour (NY) and weekday columns for breakdowns."""
    stamps = pd.to_datetime(trades["start_ts"], unit="s", utc=True).dt.tz_convert(NY)
    return trades.assign(
        session=[session_of(int(ts)) or "off" for ts in trades["start_ts"]],
        hour=stamps.dt.hour.to_numpy(),
        weekday=stamps.dt.day_name().to_numpy(),
    )


def baseline_signals(
    sig: pd.DataFrame, candles_1m: pd.DataFrame, seed: int = BASELINE_SEED
) -> pd.DataFrame:
    """The same decisions with a random direction and the same stop (and level target, when
    the signals carry one) distance from the entry."""
    if len(sig) == 0:
        return sig
    ts = candles_1m["ts"].to_numpy(dtype=np.int64)
    opens = candles_1m["open"].to_numpy(dtype=float)
    i = np.minimum(np.searchsorted(ts, sig["decision_ts"].to_numpy(dtype=np.int64)), len(ts) - 1)
    entry = opens[i]
    risk = np.abs(entry - sig["extreme"].to_numpy(dtype=float))
    direction = np.random.default_rng(seed).choice([-1, 1], size=len(sig))
    out = sig.assign(dir=direction, extreme=entry - direction * risk, tfs="baseline")
    if "target" in sig.columns:
        reward = np.abs(sig["target"].to_numpy(dtype=float) - entry)
        out = out.assign(target=entry + direction * reward)
    return out


def benjamini_hochberg(pvalues: Sequence[float]) -> list[float]:
    valid = sorted((p, i) for i, p in enumerate(pvalues) if not math.isnan(p))
    m = len(valid)
    out = [math.nan] * len(pvalues)
    running = 1.0
    for rank in range(m - 1, -1, -1):
        p, i = valid[rank]
        running = min(running, p * m / (rank + 1))
        out[i] = running
    return out


def _score(trades: pd.DataFrame) -> float:
    # A conservative mean R: the mean minus one standard error; too few trades never win.
    if len(trades) < MIN_TRADES_TO_PICK:
        return -math.inf
    r = trades["r"].to_numpy(dtype=float)
    return float(r.mean() - r.std(ddof=1) / math.sqrt(len(r)))


def _between(trades: pd.DataFrame, lo: int, hi: int) -> pd.DataFrame:
    return trades[(trades["start_ts"] >= lo) & (trades["start_ts"] < hi)]


@dataclass(frozen=True)
class TradeEvaluation:
    candidates: pd.DataFrame  # one row per key: its training summary, p_holm, p_bh
    walk_forward: pd.DataFrame  # one row per fold: lo, hi, pick
    oos: dict
    oos_trades: pd.DataFrame
    final_pick: str | None
    holdout: dict
    holdout_span: tuple[int, int]


def evaluate_trades(
    trades: Mapping[str, pd.DataFrame], start: int, stop: int, holdout_weeks: int = 4
) -> TradeEvaluation:
    """The honest numbers of candidates already traded on [start, stop) (start_ts and r).

    The last holdout_weeks are locked: nothing below looks at them except the final pick, once.
    Before them, weekly (or monthly) folds: from the third on, each fold is traded by the
    candidate that scored best (mean R minus one standard error, at least MIN_TRADES_TO_PICK
    trades) on everything before it. p_holm / p_bh adjust each candidate's one-sided p-value
    for the number of candidates.
    """
    holdout_start = stop - holdout_weeks * WEEK_S
    if holdout_start <= start:
        raise ValueError("the data is shorter than the holdout")
    folds = make_folds(start, holdout_start)
    if len(folds) < 3:
        raise ValueError(f"need at least 3 folds before the holdout, got {len(folds)}")
    keys = list(trades)
    train = {key: _between(t, start, holdout_start) for key, t in trades.items()}
    table = pd.DataFrame([{"strategy": key, **summary(train[key])} for key in keys])
    table["p_holm"] = holm(table["p_value"].tolist())
    table["p_bh"] = benjamini_hochberg(table["p_value"].tolist())

    picks, parts = [], []
    for i in range(2, len(folds)):
        lo, hi = folds[i]
        scores = {key: _score(_between(train[key], start, lo)) for key in keys}
        best = max(scores, key=scores.get)
        pick = best if scores[best] > -math.inf else None
        picks.append((lo, hi, pick))
        if pick is not None:
            parts.append(_between(train[pick], lo, hi))
    oos_trades = pd.concat(parts, ignore_index=True) if parts else train[keys[0]].iloc[0:0]

    final_scores = {key: _score(train[key]) for key in keys}
    final = max(final_scores, key=final_scores.get)
    final_pick = final if final_scores[final] > -math.inf else None
    held = _between(trades[final_pick], holdout_start, stop) if final_pick else oos_trades.iloc[0:0]
    return TradeEvaluation(
        candidates=table,
        walk_forward=pd.DataFrame(picks, columns=["lo", "hi", "pick"]),
        oos=summary(oos_trades),
        oos_trades=oos_trades,
        final_pick=final_pick,
        holdout=summary(held),
        holdout_span=(holdout_start, stop),
    )


@dataclass(frozen=True)
class ResearchReport:
    candidates: pd.DataFrame  # one row per strategy: its training summary, p_holm, p_bh
    walk_forward: pd.DataFrame  # one row per fold: lo, hi, pick
    oos: dict  # summary of the walk-forward out-of-sample trades
    oos_trades: pd.DataFrame
    baseline: dict  # summary of the baseline on the same training span
    final_pick: str | None
    holdout: dict  # the final pick on the locked holdout, scored once
    holdout_span: tuple[int, int]


def research(
    strategies: Sequence[Strategy],
    frames: Mapping[str, TfFrame],
    candles_1m: pd.DataFrame,
    holdout_weeks: int = 4,
) -> ResearchReport:
    start = int(candles_1m["ts"].iloc[0])
    stop = int(candles_1m["ts"].iloc[-1]) + 60
    keys = [s.key() for s in strategies]
    trades = {}
    sigs = {}
    for strategy, key in zip(strategies, keys):
        sigs[key] = signals(strategy, frames)
        trades[key] = with_context(simulate(sigs[key], candles_1m, strategy.trade).trades)
    ev = evaluate_trades(trades, start, stop, holdout_weeks)

    base_key = ev.final_pick or keys[0]
    base_strategy = strategies[keys.index(base_key)]
    base_sig = baseline_signals(sigs[base_key], candles_1m)
    base_trades = simulate(base_sig, candles_1m, base_strategy.trade).trades
    return ResearchReport(
        candidates=ev.candidates,
        walk_forward=ev.walk_forward,
        oos=ev.oos,
        oos_trades=ev.oos_trades,
        baseline=summary(_between(base_trades, start, ev.holdout_span[0])),
        final_pick=ev.final_pick,
        holdout=ev.holdout,
        holdout_span=ev.holdout_span,
    )
