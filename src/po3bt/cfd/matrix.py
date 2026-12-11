"""The two setups of the "Po43 · The Matrix Unlocked" indicator, on 1m bars, as testable rules.

From the user's screenshots (Gold, NQ and Dow on 5s-1m charts), each setup is drawn with its
checklist, entry, invalidation and two targets, and tracked until filled / missed / target hit:

1. Purge & Revert ("SELL · Purge & Revert LO M · 04:20"; table: 1. Purge 04:07, 2. SMT (at
   sweep) ✓, 3. MSS confirmed 04:20, 4. Target (DOL) prev L): a bar of a London / NY AM 90m
   cycle takes the previous cycle's high (short) and then confirms, by an MSS (a close below the
   last swing low before the purge) or by a close back below the purged high (confirm="reclaim"),
   before the cycle ends. T1 = the previous cycle's low (the DOL), T2 = the next untaken liquidity
   below it.
2. Sweep Reversal ("SHORT · Sweep Reversal LO A · 03:53, Swept: 30m 03:00 H +6, reclaimed"): a
   bar takes the previous 30-minute cycle's high and a 1m close comes back below it within
   reclaim_bars. T1 / T2 = the nearest two untaken liquidity levels below the entry.

Both: the SMT must stand at the sweep (a new SMT of the trade's side within smt_lookback bars of
the sweep bar, and not after the decision): any cycle on the 1m chart (the fractal 3M / 10M too,
like "1m / 3m / 6m SMT ES"), only 30M and longer ("SMT ✓ 30m / 90m-60m-30m / 90m-Daily"), or not required. The
stop sits beyond the sweep's extreme. phase="AM" keeps setups whose extreme printed in an A or M
90m cycle ("High in A", "Low in M"); order_flow keeps those with the 90m order flow
("Bearish ▼ (90m cycles)"). The extreme's macro window ("- macro") is recorded, not filtered.

Liquidity ("LIQUIDITY" table: PD, PW, Asia, LO A / M / D, London, AM A / M, ✓ = taken): the
previous day / week, the last Asia and London sessions and today's finished 90m cycles, each
with its high and low, standing until price trades beyond it after it formed.
Decisions are made at a 1m close; the trades enter at the next minute's open.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

from po3bt.cfd.setup import last_swings, order_flow
from po3bt.data.bars import resample
from po3bt.indicator.smt import smt_series
from po3bt.indicator.tmu import TmuConfig, tmu_frames
from po3bt.signals.smt_signal import SmtCfg, smt_signal_series
from po3bt.timeutil import NY

TF_S = 60
SMT_GROUPS = {
    "any": frozenset({"3M", "10M", "30M", "90M", "AM/PM", "SESS", "D"}),
    "30m+": frozenset({"30M", "90M", "AM/PM", "SESS", "D"}),
}
SETUP_COLUMNS = ("decision_ts", "dir", "extreme", "t1", "t2", "setup", "label", "phase", "macro",
                 "smt", "sweep_ts")  # fmt: skip


@dataclass(frozen=True)
class MatrixCfg:
    setup: str  # purge | sweep
    smt: str = "30m+"  # any | 30m+ | none
    confirm: str = "mss"  # purge only: mss | reclaim
    phase: str = "any"  # any | AM: the extreme printed in an A or M 90m cycle
    order_flow: bool = False
    sessions: tuple[str, ...] = ("LO", "AM")
    reclaim_bars: int = 5  # sweep: the 1m close back inside within this many bars
    smt_lookback: int = 10  # an SMT counts within this many bars before / after the sweep
    swing_n: int = 3  # bars on each side of an MSS swing

    def __post_init__(self):
        if self.setup not in ("purge", "sweep"):
            raise ValueError(f"unknown setup {self.setup!r}, expected purge or sweep")
        if self.smt not in ("any", "30m+", "none"):
            raise ValueError(f"unknown smt {self.smt!r}, expected any, 30m+ or none")
        if self.confirm not in ("mss", "reclaim"):
            raise ValueError(f"unknown confirm {self.confirm!r}, expected mss or reclaim")
        if self.phase not in ("any", "AM"):
            raise ValueError(f"unknown phase {self.phase!r}, expected any or AM")

    def key(self) -> str:
        parts = [self.setup, f"smt:{self.smt}"]
        if self.setup == "purge":
            parts.append(self.confirm)
        if self.phase == "AM":
            parts.append("A/M")
        if self.order_flow:
            parts.append("flow")
        return " ".join(parts)


@dataclass(frozen=True)
class MatrixInputs:
    ts: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    ny_day: np.ndarray
    label90: np.ndarray
    phase90: np.ndarray
    cycle90: np.ndarray  # the 90m cycle's start ts, -1 outside 02:30-16:00 NY
    pch90: np.ndarray
    pcl90: np.ndarray
    pch90_taken: np.ndarray
    pcl90_taken: np.ndarray
    pch30: np.ndarray
    pcl30: np.ndarray
    pch30_taken: np.ndarray
    pcl30_taken: np.ndarray
    flow: np.ndarray
    macro: np.ndarray
    swing_high: np.ndarray
    swing_low: np.ndarray
    smt: dict[str, np.ndarray]  # group -> dir of a new SMT on the bar (+1 / -1 / 0)
    levels: list[tuple[str, np.ndarray, np.ndarray, np.ndarray, np.ndarray]]
    cycles: dict[int, list[tuple[int, str, float, float]]]  # NY day -> (end index, label, h, l)
    cycle_end: np.ndarray  # the last bar index of each bar's 90m cycle (or the bar itself)
    in_cycle: np.ndarray  # the 2-letter session of each bar's 90m cycle label: LO / AM / PM


def build_matrix_inputs(
    chart_1m: pd.DataFrame,
    corr_1m: Sequence[pd.DataFrame],
    kind: str = "index",
    inverted: Sequence[bool] = (),
    swing_n: int = 3,
) -> MatrixInputs:
    crypto = kind == "crypto"
    bars = resample(chart_1m, "1m").reset_index(drop=True)  # adds close_ts
    corr_1m = [resample(frame, "1m") for frame in corr_1m]
    ts = bars["ts"].to_numpy(dtype=np.int64)
    high, low = bars["high"].to_numpy(dtype=float), bars["low"].to_numpy(dtype=float)
    tmu = tmu_frames(bars, TF_S, TmuConfig(sizes=("90m", "30m"), crypto=crypto))
    c90, c30 = tmu.cycles["90m"], tmu.cycles["30m"]
    cycle90 = np.where(c90["slot"].to_numpy() >= 0, c90["start_ts"].to_numpy(), -1)
    series = smt_series(bars, corr_1m, TF_S, SMT_GROUPS["any"], 0.0, inverted, crypto)
    smt = {name: smt_signal_series(series, TF_S, SmtCfg(cycles=group, state="new"))["dir"]
           .to_numpy(dtype=np.int64) for name, group in SMT_GROUPS.items()}  # fmt: skip
    swing_high, swing_low = last_swings(high, low, swing_n)
    local = pd.to_datetime(ts, unit="s", utc=True).tz_convert(NY)
    ny_day = np.array([d.toordinal() for d in local.date], dtype=np.int64)
    macro = np.zeros(len(ts), dtype=bool)
    if tmu.macro_zone is not None:
        macro = tmu.macro_zone.to_numpy(dtype=bool)
    levels = []
    for name in ("Asia", "London"):
        frame = tmu.sessions[name]
        levels.append((name, frame["high"].to_numpy(dtype=float),
                       frame["low"].to_numpy(dtype=float), frame["high_untaken"].to_numpy(),
                       frame["low_untaken"].to_numpy()))  # fmt: skip
    for period, name in (("D", "PD"), ("W", "PW")):
        frame = tmu.levels[period]
        levels.append((name, frame["high"].to_numpy(dtype=float),
                       frame["low"].to_numpy(dtype=float), frame["high_untaken"].to_numpy(),
                       frame["low_untaken"].to_numpy()))  # fmt: skip
    return MatrixInputs(
        ts, high, low, bars["close"].to_numpy(dtype=float), ny_day,
        c90["label"].to_numpy(), c90["phase"].to_numpy(), cycle90,
        c90["pch"].to_numpy(dtype=float), c90["pcl"].to_numpy(dtype=float),
        c90["pch_taken_ts"].to_numpy(), c90["pcl_taken_ts"].to_numpy(),
        c30["pch"].to_numpy(dtype=float), c30["pcl"].to_numpy(dtype=float),
        c30["pch_taken_ts"].to_numpy(), c30["pcl_taken_ts"].to_numpy(),
        order_flow(cycle90, c90["pch"].to_numpy(dtype=float), c90["pcl"].to_numpy(dtype=float)),
        macro,
        swing_high, swing_low, smt, levels,
        _finished_cycles(cycle90, c90["label"].to_numpy(), high, low, ny_day),
        _cycle_end(cycle90), np.array([str(lb)[:2] for lb in c90["label"].to_numpy()]),
    )  # fmt: skip


def _cycle_end(cycle90: np.ndarray) -> np.ndarray:
    end = np.arange(len(cycle90))
    for i in range(len(cycle90) - 2, -1, -1):
        if cycle90[i] >= 0 and cycle90[i + 1] == cycle90[i]:
            end[i] = end[i + 1]
    return end


def _finished_cycles(cycle90, label, high, low, ny_day):
    # Today's 90m cycles once they ended: NY day -> [(last index, label, high, low)].
    out: dict[int, list] = {}
    start = None
    for i in range(len(cycle90) + 1):
        if i < len(cycle90) and start is not None and cycle90[i] == cycle90[start]:
            continue
        if start is not None and cycle90[start] >= 0:
            end = i - 1
            out.setdefault(int(ny_day[start]), []).append(
                (end, str(label[start]), float(high[start:i].max()), float(low[start:i].min())))
        start = i if i < len(cycle90) else None
    return out


def liquidity(m: MatrixInputs, i: int, d: int, beyond: float) -> list[tuple[float, str]]:
    """The untaken liquidity at bar i on the trade's side (below `beyond` for a short, above it
    for a long), nearest first."""
    out = []
    for name, highs, lows, high_ok, low_ok in m.levels:
        price, ok = (lows[i], low_ok[i]) if d < 0 else (highs[i], high_ok[i])
        if ok and not math.isnan(price):
            out.append((float(price), name))
    for end, label, hi, lo in m.cycles.get(int(m.ny_day[i]), ()):
        if end >= i:
            continue
        if d < 0 and m.low[end + 1 : i + 1].min() >= lo:
            out.append((lo, label))
        if d > 0 and m.high[end + 1 : i + 1].max() <= hi:
            out.append((hi, label))
    out = [(p, n) for p, n in out if (p < beyond if d < 0 else p > beyond)]
    return sorted(out, key=lambda x: -x[0] if d < 0 else x[0])


def _smt_ok(m: MatrixInputs, cfg: MatrixCfg, d: int, lo: int, hi: int) -> str:
    if cfg.smt == "none":
        return "-"
    hits = m.smt[cfg.smt][max(0, lo) : hi + 1] == d
    return cfg.smt if hits.any() else ""


def find_matrix_setups(m: MatrixInputs, cfg: MatrixCfg) -> pd.DataFrame:
    """Every setup of cfg, one per cycle and side (SETUP_COLUMNS), oldest first."""
    rows = []
    n = len(m.ts)
    in_session = np.isin(m.in_cycle, list(cfg.sessions))
    if cfg.setup == "purge":
        sides = ((-1, m.pch90, m.pch90_taken), (1, m.pcl90, m.pcl90_taken))
    else:
        sides = ((-1, m.pch30, m.pch30_taken), (1, m.pcl30, m.pcl30_taken))
    for d, level, taken in sides:
        for i in np.flatnonzero((taken == m.ts) & in_session):
            lvl = float(level[i])
            swing = m.swing_low[i - 1] if d < 0 else m.swing_high[i - 1]
            if cfg.setup == "purge":
                last = int(m.cycle_end[i])  # the MSS / reclaim must come before the cycle ends
            else:
                last = min(n - 1, i + cfg.reclaim_bars - 1)
            for j in range(i, last + 1):
                if m.ny_day[j] != m.ny_day[i]:
                    break
                c = m.close[j]
                if cfg.setup == "purge" and cfg.confirm == "mss":
                    hit = not math.isnan(swing) and (c < swing if d < 0 else c > swing)
                else:
                    hit = c < lvl if d < 0 else c > lvl
                if not hit:
                    continue
                smt = _smt_ok(m, cfg, d, i - cfg.smt_lookback, min(j, i + cfg.smt_lookback))
                if not smt:
                    break  # confirmed without an SMT at the sweep: no setup
                leg = slice(i, j + 1)
                at = i + int(m.high[leg].argmax() if d < 0 else m.low[leg].argmin())
                extreme = m.high[at] if d < 0 else m.low[at]
                phase = str(m.phase90[at])
                if cfg.phase == "AM" and phase not in ("A", "M"):
                    break
                if cfg.order_flow and m.flow[i] != d:
                    break
                targets = liquidity(m, j, d, c)
                if cfg.setup == "purge":
                    t1 = float(m.pcl90[i] if d < 0 else m.pch90[i])
                    rest = [p for p, _ in targets if (p < t1 if d < 0 else p > t1)]
                    t2 = rest[0] if rest else math.nan
                else:
                    t1 = targets[0][0] if targets else math.nan
                    t2 = targets[1][0] if len(targets) > 1 else math.nan
                rows.append((int(m.ts[j]) + TF_S, d, float(extreme), t1, t2, cfg.key(),
                             str(m.label90[i]), phase, bool(m.macro[at]), smt,
                             int(m.ts[i])))  # fmt: skip
                break
    frame = pd.DataFrame(rows, columns=list(SETUP_COLUMNS))
    return frame.sort_values("decision_ts", kind="stable", ignore_index=True)


def matrix_grid() -> list[MatrixCfg]:
    """The variants fixed before the run: 24 Purge & Revert, 12 Sweep Reversal."""
    grid = []
    for smt in ("any", "30m+", "none"):
        for phase in ("any", "AM"):
            for flow in (False, True):
                for confirm in ("mss", "reclaim"):
                    grid.append(MatrixCfg("purge", smt, confirm, phase, flow))
                grid.append(MatrixCfg("sweep", smt, "mss", phase, flow))
    return grid
