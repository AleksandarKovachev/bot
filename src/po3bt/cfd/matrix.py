"""The setups of the "Po43 · The Matrix Unlocked" indicator, on 1m bars, as testable rules (v2).

From the user's screenshots (data/screenshots/matrix-unlocked/CATALOGUE.md), replayed on our
Vantage bars in tests/replay; the liquidity comes from po3bt.indicator.sweeper:

1. Purge & Revert ("SELL · Purge & Revert LO M · 04:20"; 1. Purge 04:07, 2. SMT (at sweep),
   3. MSS confirmed 04:20, 4. Target (DOL)): a London / NY AM / NY PM 90m cycle takes the
   previous cycle's high (short) or low (long), then confirms before the cycle ends: by an MSS
   (a close beyond the last swing before the purge), a close back inside the purged level
   (reclaim), the first of the two (the default), or a CISD (a close through the open of the
   candle run into the extreme).
2. Sweep Reversal ("SHORT · Sweep Reversal LO D · 05:31, Swept: 30m 05:00 H"): any level of the
   Sweeper's book, or a failed level, is swept; it stays armed until a 1m close comes back
   inside (the setup), a 15m candle closes beyond it (purged) or the session ends.

Both: one setup per level and side per arming; an invalidated setup (price beyond its stop)
re-arms its level and leaves a failed level ("BSL Failed high") at the invalidating bar's
extreme. The stop sits beyond the extreme by stop_atr x ATR(14). T1 / T2 are the nearest
untaken session, 90m-cycle, PD, PPD or PW levels beyond the decision close (equal prices merged:
"London L · LO D L"). The entry is a limit at the newest gap of the trade's side formed from the
sweep to the decision plus gap_bars (its near edge, or its middle). Tags: the 90m cycle, the 30m
third of the cycle holding the extreme ("High in A"), the macro window (xx:45-xx:15), the 90m
order flow, the SMT at the sweep and the Sweeper's correlated-market mark.
Decisions are made at a 1m close (decision_ts = that bar's close, the label time).
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

from po3bt.cfd.setup import last_swings, order_flow
from po3bt.data.bars import resample
from po3bt.indicator.smt import smt_series
from po3bt.indicator.sweeper import (
    CYCLE_LABELS,
    ROWS,
    TARGET_KINDS,
    BarIndex,
    Level,
    correlate_sweeps,
    cycle_frame,
    smt_mark,
    sweeper_levels,
    trading_day,
    untaken,
)
from po3bt.signals.smt_signal import SmtCfg, smt_signal_series
from po3bt.timeutil import NY

TF_S = 60
SMT_GROUPS = {
    "any": frozenset({"3M", "10M", "30M", "90M", "AM/PM", "SESS", "D"}),
    "30m+": frozenset({"30M", "90M", "AM/PM", "SESS", "D"}),
}
CONFIRMS = ("first", "mss", "reclaim", "cisd")
SETUP_COLUMNS = ("decision_ts", "dir", "setup", "label", "level", "depth", "sweep_ts", "extreme",
                 "extreme_ts", "stop", "invalid_ts", "gap_ts", "limit_edge", "limit_ce", "t1",
                 "t1_name", "t2", "t2_name", "phase", "macro", "flow", "smt",
                 "level_smt")  # fmt: skip
CISD_LOOKBACK = 30  # bars searched back from the extreme for the run into it


@dataclass(frozen=True)
class MatrixCfg:
    confirm: str = "first"  # Purge & Revert: first | mss | reclaim | cisd
    swing_n: int = 1  # bars on each side of an MSS swing
    stop_atr: float = 0.15  # the stop's buffer beyond the extreme, in ATR(14) of 1m
    smt_lookback: int = 10  # an SMT counts within this many bars around the sweep
    gap_bars: int = 2  # the entry gap may form up to this many bars after the decision
    sessions: tuple[str, ...] = ("LO", "AM", "PM")

    def __post_init__(self):
        if self.confirm not in CONFIRMS:
            raise ValueError(f"unknown confirm {self.confirm!r}, expected one of {list(CONFIRMS)}")
        if self.swing_n < 1 or self.smt_lookback < 0 or self.gap_bars < 0:
            raise ValueError("swing_n must be >= 1, smt_lookback and gap_bars >= 0")
        if not self.stop_atr >= 0:
            raise ValueError(f"stop_atr must be >= 0, got {self.stop_atr}")

    def key(self) -> str:
        return self.confirm


@dataclass(frozen=True)
class MatrixInputs:
    bars: pd.DataFrame  # 1m: ts, close_ts, open, high, low, close
    levels: list[Level]
    cycles: pd.DataFrame  # cycle_frame(bars)
    flow: np.ndarray
    macro: np.ndarray
    atr: np.ndarray
    smt: dict[str, np.ndarray]  # group -> the dir of a new SMT on the bar (+1 / -1 / 0)
    corr_swept: list[tuple[int, ...]]  # per level: each correlate's sweep of it
    index: BarIndex
    day: np.ndarray  # the trading day of each bar
    block_end: np.ndarray  # the end of each bar's session block (LO 07:00, AM 11:30, PM 16:00)


def _with_volume(frame: pd.DataFrame) -> pd.DataFrame:
    return frame if "volume" in frame else frame.assign(volume=0.0)


def build_matrix_inputs(
    chart_1m: pd.DataFrame,
    corr_1m: Sequence[pd.DataFrame] = (),
    inverted: Sequence[bool] = (),
    kind: str = "index",
) -> MatrixInputs:
    crypto = kind == "crypto"
    bars = resample(_with_volume(chart_1m), "1m").reset_index(drop=True)  # adds close_ts
    corr = [resample(_with_volume(frame), "1m") for frame in corr_1m]
    ts = bars["ts"].to_numpy(dtype=np.int64)
    high, low = bars["high"].to_numpy(dtype=float), bars["low"].to_numpy(dtype=float)
    close = bars["close"].to_numpy(dtype=float)
    levels = sweeper_levels(bars)
    cycles = cycle_frame(bars)
    cycle_ts = cycles["cycle_ts"].to_numpy(dtype=np.int64)
    flow = order_flow(cycle_ts, cycles["pch"].to_numpy(dtype=float),
                      cycles["pcl"].to_numpy(dtype=float))  # fmt: skip
    minute = np.asarray(pd.to_datetime(ts, unit="s", utc=True).tz_convert(NY).minute)
    macro = (cycle_ts >= 0) & ((minute >= 45) | (minute < 15))
    prev = np.r_[close[0], close[:-1]]
    tr = np.maximum(high - low, np.maximum(np.abs(high - prev), np.abs(low - prev)))
    atr = pd.Series(tr).rolling(14, min_periods=1).mean().to_numpy()
    if corr:
        series = smt_series(bars, corr, TF_S, SMT_GROUPS["any"], 0.0, inverted, crypto)
        smt = {name: smt_signal_series(series, TF_S, SmtCfg(cycles=group, state="new"))["dir"]
               .to_numpy(dtype=np.int64) for name, group in SMT_GROUPS.items()}  # fmt: skip
        corr_swept = correlate_sweeps(levels, [sweeper_levels(f) for f in corr], inverted)
    else:
        smt = {name: np.zeros(len(ts), dtype=np.int64) for name in SMT_GROUPS}
        corr_swept = [() for _ in levels]
    slot = np.array([CYCLE_LABELS.index(lb) if lb else -1 for lb in cycles["label"]])
    block_end = np.where(slot >= 0, cycle_ts + (3 - slot % 3) * 5400, -1)
    return MatrixInputs(bars, levels, cycles, flow, macro, atr, smt, corr_swept, BarIndex(bars),
                        trading_day(ts), block_end)  # fmt: skip


class _Engine:
    def __init__(self, m: MatrixInputs, cfg: MatrixCfg):
        self.m, self.cfg = m, cfg
        b = m.bars
        self.ts = b["ts"].to_numpy(dtype=np.int64)
        self.o, self.h = b["open"].to_numpy(dtype=float), b["high"].to_numpy(dtype=float)
        self.lo, self.c = b["low"].to_numpy(dtype=float), b["close"].to_numpy(dtype=float)
        self.cycle_ts = m.cycles["cycle_ts"].to_numpy(dtype=np.int64)
        self.label = m.cycles["label"].to_numpy()
        self.swing_hi, self.swing_lo = last_swings(self.h, self.lo, cfg.swing_n)
        self.targets_by_day: dict[int, list[Level]] = {}
        self.cycle_levels: dict[tuple[int, str], tuple[int, Level]] = {}
        for k, lv in enumerate(m.levels):
            if lv.kind in TARGET_KINDS:
                self.targets_by_day.setdefault(lv.day, []).append(lv)
            if lv.kind == "cycle":
                self.cycle_levels[(lv.day, lv.name)] = (k, lv)
        self.failed: list[Level] = []

    def at(self, ts: int) -> int:
        return int(np.searchsorted(self.ts, ts))

    def in_session(self, i: int) -> bool:
        return str(self.label[i])[:2] in self.cfg.sessions

    # -- confirmation ------------------------------------------------------------------------

    def _cisd_open(self, d: int, ext: int) -> float:
        # The open of the first bar of the run of closes against the trade into the extreme.
        against = (self.c > self.o) if d < 0 else (self.c < self.o)
        r = ext
        while r > ext - CISD_LOOKBACK and r > 0 and not against[r]:
            r -= 1
        if not against[r]:
            return math.nan
        while r > 0 and against[r - 1]:
            r -= 1
        return float(self.o[r])

    def confirmed(self, mode: str, d: int, price: float, ref: int, ext: int, j: int) -> bool:
        c = self.c[j]

        def past(level: float) -> bool:
            return not math.isnan(level) and (c < level if d < 0 else c > level)

        if mode in ("reclaim", "first") and past(price):
            return True
        if mode in ("mss", "first") and ref > 0:
            if past(self.swing_lo[ref - 1] if d < 0 else self.swing_hi[ref - 1]):
                return True
        return mode == "cisd" and past(self._cisd_open(d, ext))

    # -- the setup row -----------------------------------------------------------------------

    def targets(self, d: int, j: int) -> list[tuple[float, str]]:
        found = untaken(self.targets_by_day.get(int(self.m.day[j]), ()), int(self.ts[j]), d)
        c = self.c[j]
        groups: list[tuple[float, list[str]]] = []
        for lv in found:
            if not (lv.price < c if d < 0 else lv.price > c):
                continue
            if groups and groups[-1][0] == lv.price:
                groups[-1][1].append(lv.name)
            else:
                groups.append((lv.price, [lv.name]))

        def order(name: str) -> int:
            return ROWS.index(name[:-2]) if name[:-2] in ROWS else len(ROWS)

        return [(p, " · ".join(sorted(names, key=order))) for p, names in groups[:2]]

    def gap(self, d: int, p: int, j: int) -> tuple[float, float, int]:
        for k in range(min(j + self.cfg.gap_bars, len(self.ts) - 1), p + 1, -1):
            if d < 0 and self.h[k] < self.lo[k - 2]:
                return float(self.h[k]), (self.h[k] + self.lo[k - 2]) / 2, int(self.ts[k]) + 60
            if d > 0 and self.lo[k] > self.h[k - 2]:
                return float(self.lo[k]), (self.lo[k] + self.h[k - 2]) / 2, int(self.ts[k]) + 60
        return math.nan, math.nan, -1

    def smt_tag(self, d: int, p: int, j: int) -> str:
        lo, hi = max(0, p - self.cfg.smt_lookback), min(j, p + self.cfg.smt_lookback)
        for group in ("30m+", "any"):
            if (self.m.smt[group][lo : hi + 1] == d).any():
                return group
        return ""

    def row(self, setup: str, d: int, name: str, price: float, level_smt: bool, p: int,
            ext: int, j: int) -> dict:  # fmt: skip
        extreme = float(self.h[ext] if d < 0 else self.lo[ext])
        targets = self.targets(d, j)
        (t1, t1_name), (t2, t2_name) = (targets + [(math.nan, "")] * 2)[:2]
        edge, ce, gap_ts = self.gap(d, p, j)
        start = self.cycle_ts[ext]
        phase = "AMD"[(int(self.ts[ext]) - int(start)) // 1800] if start >= 0 else ""
        return {
            "decision_ts": int(self.ts[j]) + 60, "dir": d, "setup": setup,
            "label": str(self.label[j]), "level": name, "depth": abs(extreme - price),
            "sweep_ts": int(self.ts[p]), "extreme": extreme, "extreme_ts": int(self.ts[ext]),
            "stop": extreme - d * self.cfg.stop_atr * float(self.m.atr[j]), "invalid_ts": -1,
            "gap_ts": gap_ts, "limit_edge": edge, "limit_ce": ce, "t1": t1, "t1_name": t1_name,
            "t2": t2, "t2_name": t2_name, "phase": phase, "macro": bool(self.m.macro[ext]),
            "flow": int(self.m.flow[p]), "smt": self.smt_tag(d, p, j), "level_smt": level_smt,
        }  # fmt: skip

    # -- arming, confirming, invalidating ---------------------------------------------------

    def scan(self, setup: str, mode: str, d: int, name: str, price: float, level_smt: bool,
             p: int, e: int) -> list[dict]:  # fmt: skip
        """The setups of one armed level from its sweep bar p to bar e (inclusive)."""
        out: list[dict] = []
        ext = ref = p
        live = None
        for j in range(p, e + 1):
            if live is not None:
                if not (self.h[j] > live["stop"] if d < 0 else self.lo[j] < live["stop"]):
                    continue
                live["invalid_ts"] = int(self.ts[j])
                self.fail(-d, j)
                live, ext, ref = None, j, j
            elif self.h[j] > self.h[ext] if d < 0 else self.lo[j] < self.lo[ext]:
                ext = j
            if self.confirmed(mode, d, price, ref, ext, j):
                live = self.row(setup, d, name, price, level_smt, p, ext, j)
                out.append(live)
        return out

    def fail(self, side: int, k: int) -> None:
        price = float(self.h[k] if side > 0 else self.lo[k])
        ready, expires = int(self.ts[k]) + 60, int(self.m.block_end[k])
        if expires <= ready:
            return
        idx = self.m.index
        self.failed.append(Level(
            "Failed H" if side > 0 else "Failed L", "failed", side, price, int(self.ts[k]), ready,
            expires, idx.first_beyond(side, price, ready, expires),
            idx.first_close_beyond(side, price, ready, expires), int(self.m.day[k])))  # fmt: skip

    def purges(self) -> list[dict]:
        rows: list[dict] = []
        changed = self.cycle_ts != np.r_[-2, self.cycle_ts[:-1]]
        starts = np.flatnonzero((self.cycle_ts >= 0) & changed)
        for s in starts:
            e = s
            while e + 1 < len(self.ts) and self.cycle_ts[e + 1] == self.cycle_ts[s]:
                e += 1
            slot = CYCLE_LABELS.index(str(self.label[s]))
            if slot == 0 or not self.in_session(s):
                continue
            prev = CYCLE_LABELS[slot - 1]
            for d, suffix in ((-1, "H"), (1, "L")):
                found = self.cycle_levels.get((int(self.m.day[s]), f"{prev} {suffix}"))
                if found is None:
                    continue
                k, lv = found
                if not self.ts[s] <= lv.swept_ts <= self.ts[e]:
                    continue
                p = self.at(lv.swept_ts)
                mark = smt_mark(lv, self.m.corr_swept[k], int(self.ts[p])) == "chart"
                rows += self.scan("purge", self.cfg.confirm, d, lv.name, lv.price, mark, p, e)
        return rows


def find_matrix_setups(m: MatrixInputs, cfg: MatrixCfg = MatrixCfg()) -> pd.DataFrame:
    """Every Purge & Revert and Sweep Reversal setup (SETUP_COLUMNS), by decision time."""
    engine = _Engine(m, cfg)
    rows = engine.purges()
    frame = pd.DataFrame(rows, columns=list(SETUP_COLUMNS))
    return frame.sort_values(["decision_ts", "setup"], kind="stable", ignore_index=True)


def select(
    setups: pd.DataFrame, setup: str, smt: str, phase: str, order_flow: bool
) -> pd.DataFrame:
    """The setups of one variant: smt "30m+" (an SMT of 30m or more at the sweep), "any" or
    "none" (no filter); phase "AM" (the extreme in the cycle's A or M third) or "any";
    order_flow keeps the setups that trade with the 90m order flow."""
    if smt not in ("any", "30m+", "none") or phase not in ("any", "AM"):
        raise ValueError(f"unknown smt {smt!r} or phase {phase!r}")
    keep = setups["setup"] == setup
    if smt == "30m+":
        keep &= setups["smt"] == "30m+"
    elif smt == "any":
        keep &= setups["smt"] != ""
    if phase == "AM":
        keep &= setups["phase"].isin(["A", "M"])
    if order_flow:
        keep &= setups["flow"] == setups["dir"]
    return setups[keep]
