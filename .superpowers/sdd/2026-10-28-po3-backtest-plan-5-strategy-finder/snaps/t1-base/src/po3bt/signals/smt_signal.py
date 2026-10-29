"""Signal B: the SMT engine's per-cycle flags, read as a bet direction for every closed bar.

A bullish SMT bets Up (+1), a bearish one Down (-1). The frame smt_signal_series returns has the
close_ts and dir columns of mid_reaction_series, so the timeframe combiner takes it unchanged.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from po3bt.indicator.cycles import CYCLES, DEFAULT_CYCLES, NC, runs_on
from po3bt.indicator.smt import SmtLine, SmtSeries, SmtStep

SMT_STATES = ("new", "forming", "carried", "on_chart")

# The reads of a state, each (flags, count) in fields of SmtStep / SmtSeries before the _bear /
# _bull suffix. A read holds when every flag is set ("~" in front: clear) and the count is at
# least min_corr; a cycle fires when any read of the state holds. Forming implies chart, so
# carried is the protected carry-over, and on_chart is either, counted as each counts.
_STATE_READS = {
    "new": ((("new",), "n"),),
    "forming": ((("forming",), "n"),),
    "carried": ((("chart", "~forming"), "chart_n"),),
    "on_chart": ((("chart", "forming"), "n"), (("chart", "~forming"), "chart_n")),
}

NO_SIGNAL = (0, (), None, "none")
CONFLICT = (0, (), None, "conflict")

_CYCLE_BITS = 1 << np.arange(NC, dtype=np.int64)


@dataclass(frozen=True)
class SmtCfg:
    cycles: frozenset[str] = DEFAULT_CYCLES
    state: str = "forming"
    min_corr: int = 1
    tol_pct: float = 0.0

    def __post_init__(self):
        unknown = set(self.cycles) - set(CYCLES)
        if unknown:
            raise ValueError(f"unknown cycles {sorted(unknown)}, expected some of {list(CYCLES)}")
        if self.state not in SMT_STATES:
            raise ValueError(f"unknown state {self.state!r}, expected one of {list(SMT_STATES)}")
        if self.min_corr < 1:
            raise ValueError(f"min_corr must be at least 1, got {self.min_corr}")
        if not self.tol_pct >= 0:
            raise ValueError(f"tol_pct must be >= 0, got {self.tol_pct}")


def smt_dir(
    step: SmtStep, tf_secs: int, cfg: SmtCfg
) -> tuple[int, tuple[str, ...], SmtLine | None, str]:
    """Read one closed bar's SMT step: (dir, cycles_fired, line, reason).

    A cycle counts when it is enabled in the cfg, runs on the timeframe and, in the cfg's
    state, has its flag set with at least min_corr correlates behind it. The states read:
    new the new_* flag with n_*, forming the forming_* flag with n_*, carried chart_* without
    forming_* (the protected carry-over) with chart_n_*, and on_chart the chart_* flag (any
    drawn line) with n_* while it forms and chart_n_* once carried.

    A bar with only bullish cycles is +1 (Up) and with only bearish ones -1 (Down). Both
    sides at once is a "conflict" and neither is "none"; both are (0, (), None, reason).
    cycles_fired are the winning side's cycles in cycle order, and line is the line of the
    longest of them. tol_pct is not applied here: it goes to the engine that made the step.
    """
    active = _active_cycles(tf_secs, cfg)
    bull = [ci for ci in active if _fires(step, "bull", ci, cfg)]
    bear = [ci for ci in active if _fires(step, "bear", ci, cfg)]
    if bull and bear:
        return CONFLICT
    if not bull and not bear:
        return NO_SIGNAL
    if bull:
        fired, direction, lines = bull, 1, step.line_bull
    else:
        fired, direction, lines = bear, -1, step.line_bear
    return direction, tuple(CYCLES[ci] for ci in fired), lines[fired[-1]], "signal"


def smt_signal_series(series: SmtSeries, tf_secs: int, cfg: SmtCfg) -> pd.DataFrame:
    """smt_dir for every bar of the series at once; row i equals smt_dir of bar i's step.

    Columns: close_ts, dir, cycles (the fired cycles joined by "+", "" when none), reason,
    line_id (-1 when there is no line) and the line's x1, y1, x2, y2 (NaN when there is none).
    """
    n = len(series.close_ts)
    active = np.zeros(NC, dtype=bool)
    active[list(_active_cycles(tf_secs, cfg))] = True
    bull = _fired_matrix(series, "bull", cfg) & active
    bear = _fired_matrix(series, "bear", cfg) & active
    any_bull = bull.any(axis=1)
    any_bear = bear.any(axis=1)
    signal = any_bull != any_bear
    fired = np.where(any_bull[:, None], bull, bear) & signal[:, None]

    direction = np.where(signal, np.where(any_bull, 1, -1), 0).astype(np.int64)
    reason = np.where(signal, "signal", np.where(any_bull & any_bear, "conflict", "none"))

    rows = np.arange(n)
    longest = NC - 1 - fired[:, ::-1].argmax(axis=1)
    line_id = np.where(
        any_bull, series.line_bull_id[rows, longest], series.line_bear_id[rows, longest]
    )
    coords = np.where(
        any_bull[:, None], series.line_bull[rows, longest], series.line_bear[rows, longest]
    )

    return pd.DataFrame(
        {
            "close_ts": series.close_ts.astype(np.int64),
            "dir": direction,
            "cycles": _joined_cycles(fired),
            "reason": reason.astype(object),
            "line_id": np.where(signal, line_id, -1).astype(np.int64),
            "x1": np.where(signal, coords[:, 0], np.nan),
            "y1": np.where(signal, coords[:, 1], np.nan),
            "x2": np.where(signal, coords[:, 2], np.nan),
            "y2": np.where(signal, coords[:, 3], np.nan),
        }
    )


def _active_cycles(tf_secs: int, cfg: SmtCfg) -> tuple[int, ...]:
    return tuple(
        ci for ci, name in enumerate(CYCLES) if name in cfg.cycles and runs_on(name, tf_secs)
    )


def _fires(step: SmtStep, side: str, ci: int, cfg: SmtCfg) -> bool:
    return any(
        all(
            getattr(step, f"{flag.lstrip('~')}_{side}")[ci] != flag.startswith("~")
            for flag in flags
        )
        and getattr(step, f"{count}_{side}")[ci] >= cfg.min_corr
        for flags, count in _STATE_READS[cfg.state]
    )


def _fired_matrix(series: SmtSeries, side: str, cfg: SmtCfg) -> np.ndarray:
    # The (n, NC) matrix of _fires, before the cfg.cycles / runs_on mask.
    return np.logical_or.reduce(
        [
            np.logical_and.reduce(
                [
                    getattr(series, f"{flag.lstrip('~')}_{side}") != flag.startswith("~")
                    for flag in flags
                ]
            )
            & (getattr(series, f"{count}_{side}") >= cfg.min_corr)
            for flags, count in _STATE_READS[cfg.state]
        ]
    )


def _joined_cycles(fired: np.ndarray) -> np.ndarray:
    # One label per distinct pattern of fired cycles, then looked up per bar.
    codes = fired.astype(np.int64) @ _CYCLE_BITS
    patterns, inverse = np.unique(codes, return_inverse=True)
    labels = np.array(
        [
            "+".join(name for ci, name in enumerate(CYCLES) if code >> ci & 1)
            for code in patterns.tolist()
        ],
        dtype=object,
    )
    return labels[inverse.reshape(-1)]
