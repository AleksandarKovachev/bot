"""Pattern families for the CFD research: per-bar features -> trade signals -> R, honestly scored.

A signal: decision_ts (the close of the 5m bar that decides; nothing after it is used), dir,
extreme (the stop), target (a price, read with TradeCfg(target="level"); NaN otherwise), dr_low /
dr_range (the PO3 range, for the eq / dr targets), tfs (the candidate) and cycles (a detail).
po3bt.cfd.sim trades them on 1m candles; po3bt.cfd.research.evaluate_trades scores them.

Families, from the ICT ideas of the indicators and the 90-minute setup engine the user shared:
- sweep: a London / Asia / previous-day high (low) taken during NY AM (07:00-11:30 NY) and a 5m
  close back below (above) it within 3 bars, the Judas swing; optionally with an SMT on the sweep.
  Stop beyond the sweep, target the other side of the swept range or a multiple of the risk.
- csd: a CSD at the PO3 range high / low (optionally the FCL bands too), all day or in the
  killzones (02:00-05:00 and 08:30-11:00 NY). Stop beyond the tap, target the EQ or RR.
- checklist: the 90-minute Purge -> SMT -> MSS / CSD setup (po3bt.cfd.setup) entered at market,
  stop beyond the purge, target T1 (the previous cycle's opposite extreme) or RR; with and without
  its premium / order-flow filters and with and without the SMT (what the SMT adds).
- orb: the 09:30-10:00 NY opening range broken by a 5m close before 12:00 (a non-ICT control).
- midnight: at 09:30 NY, price on the premium side of the 00:00 NY open: fade toward it, stop
  beyond the day's extreme; optionally only after London swept Asia's extreme on that side.
- smt: the SMT signal research of po3bt.cfd.research on 15m / 30m / 1h (stops wide enough for
  the spread), traded through the same pipeline.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from po3bt.cfd.research import Strategy, signals, tf_frames
from po3bt.cfd.setup import SetupCfg, build_inputs, find_setups
from po3bt.cfd.sim import TradeCfg, simulate
from po3bt.data.bars import ALL_TF_SECONDS, resample
from po3bt.indicator.csd import CsdSettings, events_frame, find_csds
from po3bt.indicator.tmu import TmuConfig, tmu_frames
from po3bt.signals.smt_signal import SmtCfg
from po3bt.timeutil import NY

TF_S = 300
SIGNAL_COLUMNS = ["decision_ts", "dir", "extreme", "target", "dr_low", "dr_range", "tfs", "cycles"]
NY_AM = (420, 690)  # 07:00-11:30 NY, TMU's NY AM session
KILLZONES = ((120, 300), (510, 660))  # 02:00-05:00 and 08:30-11:00 NY
RECLAIM_BARS = 3


@dataclass(frozen=True)
class Features:
    bars: pd.DataFrame  # 5m bars: ts, close_ts, open, high, low, close
    inputs: pd.DataFrame  # po3bt.cfd.setup.build_inputs on the same bars
    gaps: pd.DataFrame
    sessions: dict[str, pd.DataFrame]  # TMU sessions (Asia, London, NY AM, NY PM)
    prev_day: pd.DataFrame  # TMU previous day high / low
    csd: pd.DataFrame  # CSD events (po3bt.indicator.csd.events_frame)
    ny_min: np.ndarray  # minute of the NY day of each bar's open
    ny_day: np.ndarray  # NY date (proleptic ordinal) of each bar's open


def build_features(
    chart_1m: pd.DataFrame,
    corr_1m: Sequence[pd.DataFrame],
    kind: str,
    mintick: float,
    tol_pct: float = 0.0,
    inverted: Sequence[bool] = (),
) -> Features:
    bars = resample(chart_1m, "5m").reset_index(drop=True)
    inputs, gaps = build_inputs(chart_1m, corr_1m, "5m", kind, mintick, tol_pct, inverted)
    tmu = tmu_frames(bars, TF_S, TmuConfig(sizes=("90m",), crypto=kind == "crypto"))
    # The FCL scan is off in the indicator by default; on here, csd_signals filters the bands.
    csd = events_frame(find_csds(bars, TF_S, mintick=mintick, kind=kind,
                                 settings=CsdSettings(fcl=True)))  # fmt: skip
    local = pd.to_datetime(bars["ts"], unit="s", utc=True).dt.tz_convert(NY)
    ny_min = (local.dt.hour * 60 + local.dt.minute).to_numpy(dtype=np.int64)
    ny_day = np.array([d.toordinal() for d in local.dt.date], dtype=np.int64)
    return Features(bars, inputs, gaps, tmu.sessions, tmu.levels["D"], csd, ny_min, ny_day)


def _frame(rows: list[tuple]) -> pd.DataFrame:
    frame = pd.DataFrame(rows, columns=SIGNAL_COLUMNS)
    return frame.astype({"decision_ts": "int64", "dir": "int64"}).sort_values(
        "decision_ts", kind="stable", ignore_index=True)  # fmt: skip


def _row(f: Features, i: int, direction: int, extreme: float, target: float, name: str,
         detail: str = "") -> tuple:  # fmt: skip
    inp = f.inputs
    return (int(f.bars["close_ts"].iat[i]), direction, float(extreme), float(target),
            float(inp["dr_low"].iat[i]), float(inp["dr_range"].iat[i]), name, detail)  # fmt: skip


def _in(minute: int, window: tuple[int, int]) -> bool:
    return window[0] <= minute < window[1]


def sweep_signals(f: Features, level: str, with_smt: bool, window=NY_AM) -> pd.DataFrame:
    """The Judas swing at one level: London, Asia (the sessions' last high / low) or pd (the
    previous day's). A sweep counts once per side and NY day, when it happens inside window."""
    if level == "pd":
        source = f.prev_day
    else:
        source = f.sessions["London" if level == "london" else "Asia"]
    ts = f.bars["ts"].to_numpy(dtype=np.int64)
    high = f.bars["high"].to_numpy(dtype=float)
    low = f.bars["low"].to_numpy(dtype=float)
    close = f.bars["close"].to_numpy(dtype=float)
    smt = f.inputs["smt_dir"].to_numpy(dtype=np.int64)
    name = f"sweep:{level}{'+smt' if with_smt else ''}"
    rows, seen = [], set()
    index_of = {int(t): i for i, t in enumerate(ts)}
    for side, d in (("high", -1), ("low", 1)):
        levels = source[side].to_numpy(dtype=float)
        other = source["low" if side == "high" else "high"].to_numpy(dtype=float)
        taken = source[f"{side}_taken_ts"].to_numpy(dtype=np.int64)
        for i in range(len(ts)):
            s = index_of.get(int(taken[i]), -1)
            if s != i or not _in(int(f.ny_min[i]), window) or (f.ny_day[i], d) in seen:
                continue
            lvl = levels[i]
            for j in range(s, min(s + RECLAIM_BARS, len(ts))):
                if f.ny_day[j] != f.ny_day[s]:
                    break
                back = close[j] < lvl if d < 0 else close[j] > lvl
                if not back:
                    continue
                lo_k = max(0, s - 2)
                if with_smt and not (smt[lo_k : j + 1] == d).any():
                    break
                seen.add((f.ny_day[i], d))
                extreme = high[s : j + 1].max() if d < 0 else low[s : j + 1].min()
                rows.append(_row(f, j, d, extreme, other[i], name, f"{side} {lvl:g}"))
                break
    return _frame(rows)


def csd_signals(f: Features, bands: Sequence[str], window: str) -> pd.DataFrame:
    """CSDs at the given PO3 bands (RH / RL / FCL2 / FCL1), all day or only in the killzones."""
    name = f"csd:{'+'.join(bands)}:{window}"
    rows = []
    if len(f.csd) == 0:
        return _frame(rows)
    index_of = {int(t): i for i, t in enumerate(f.bars["ts"].to_numpy(dtype=np.int64))}
    for e in f.csd.itertuples(index=False):
        i = index_of.get(int(e.ts))
        if i is None or e.band not in bands:
            continue
        if window == "kz" and not any(_in(int(f.ny_min[i]), kz) for kz in KILLZONES):
            continue
        d = -1 if e.side == "short" else 1
        rows.append(_row(f, i, d, e.tap, math.nan, name, f"{e.band} type {e.type}"))
    return _frame(rows)


def checklist_signals(
    f: Features, chart_1m: pd.DataFrame, cfg: SetupCfg, name: str
) -> pd.DataFrame:
    """The confirmed 90-minute setups as market signals: stop beyond the purge, target T1."""
    setups = find_setups(f.inputs, f.gaps, chart_1m, cfg).setups
    done = setups[setups["confirm_ts"] >= 0]
    index_of = {int(t): i for i, t in enumerate(f.bars["ts"].to_numpy(dtype=np.int64))}
    rows = []
    for s in done.itertuples(index=False):
        i = index_of.get(int(s.confirm_ts))
        if i is not None and not math.isnan(s.t1):
            rows.append(_row(f, i, int(s.dir), s.stop, s.t1, name, f"{s.label} {s.confirm}"))
    return _frame(rows)


def orb_signals(f: Features, stop: str) -> pd.DataFrame:
    """The first 5m close beyond the 09:30-10:00 NY range before 12:00; stop at the range's other
    side (stop="range") or its middle (stop="mid")."""
    high = f.bars["high"].to_numpy(dtype=float)
    low = f.bars["low"].to_numpy(dtype=float)
    close = f.bars["close"].to_numpy(dtype=float)
    rows = []
    for day in np.unique(f.ny_day):
        idx = np.flatnonzero(f.ny_day == day)
        opening = idx[(f.ny_min[idx] >= 570) & (f.ny_min[idx] < 600)]
        if len(opening) < 6:  # the whole range is needed
            continue
        top, bottom = high[opening].max(), low[opening].min()
        mid = (top + bottom) / 2
        for i in idx[(f.ny_min[idx] >= 600) & (f.ny_min[idx] < 720)]:
            d = 1 if close[i] > top else -1 if close[i] < bottom else 0
            if d:
                extreme = mid if stop == "mid" else (bottom if d > 0 else top)
                rows.append(_row(f, int(i), d, extreme, math.nan, f"orb:{stop}"))
                break
    return _frame(rows)


def midnight_signals(f: Features, after_sweep: bool) -> pd.DataFrame:
    """At the 09:25-09:30 NY bar's close: price above (below) the 00:00 NY open -> short (long)
    toward it, stop beyond the day's high (low) since midnight. after_sweep: only when London
    traded above Asia's high (below its low) that night, the manipulation on that side."""
    high = f.bars["high"].to_numpy(dtype=float)
    low = f.bars["low"].to_numpy(dtype=float)
    close = f.bars["close"].to_numpy(dtype=float)
    mo = f.inputs["midnight_open"].to_numpy(dtype=float)
    asia, london = f.sessions["Asia"], f.sessions["London"]
    name = f"midnight:{'after-sweep' if after_sweep else 'all'}"
    rows = []
    for day in np.unique(f.ny_day):
        idx = np.flatnonzero(f.ny_day == day)
        at = idx[f.ny_min[idx] == 565]
        if not len(at) or math.isnan(mo[at[0]]):
            continue
        i = int(at[0])
        since = idx[(idx <= i) & (f.ny_min[idx] >= 0)]
        d = -1 if close[i] > mo[i] else 1 if close[i] < mo[i] else 0
        if not d:
            continue
        if after_sweep:
            swept = (london["high"].iat[i] > asia["high"].iat[i]) if d < 0 else (
                london["low"].iat[i] < asia["low"].iat[i])  # fmt: skip
            if not swept:
                continue
        extreme = high[since].max() if d < 0 else low[since].min()
        rows.append(_row(f, i, d, extreme, mo[i], name))
    return _frame(rows)


SMT_STRATEGIES = (
    (("15m",), "any", "new"), (("30m",), "any", "new"), (("1h",), "any", "new"),
    (("15m", "1h"), "all", "new"), (("15m",), "any", "on_chart"), (("1h",), "any", "on_chart"),
)  # fmt: skip
SMT_CYCLES = frozenset({"30M", "90M", "AM/PM", "SESS", "D", "W"})


def smt_signal_sets(
    chart_1m: pd.DataFrame, corr_1m: Sequence[pd.DataFrame], kind: str, mintick: float,
    inverted: Sequence[bool] = (),
) -> dict[str, pd.DataFrame]:  # fmt: skip
    """The SMT strategies above as signal frames (their extreme is the SMT line's far end)."""
    tfs = sorted({tf for s in SMT_STRATEGIES for tf in s[0]}, key=ALL_TF_SECONDS.__getitem__)
    frames = tf_frames(chart_1m, corr_1m, tfs, SMT_CYCLES, kind, mintick, 0.0, inverted)
    out = {}
    for tf_set, rule, state in SMT_STRATEGIES:
        strategy = Strategy(tf_set, rule, 1, SmtCfg(cycles=SMT_CYCLES, state=state))
        sig = signals(strategy, frames).assign(target=math.nan)
        out[f"smt:{'+'.join(tf_set)}:{rule}:{state}"] = sig[SIGNAL_COLUMNS]
    return out


def all_signal_sets(
    f: Features, chart_1m: pd.DataFrame, corr_1m: Sequence[pd.DataFrame], kind: str,
    mintick: float, inverted: Sequence[bool] = (),
) -> dict[str, pd.DataFrame]:  # fmt: skip
    """Every family's variants, keyed by name (the pre-registered grid of the research run)."""
    out: dict[str, pd.DataFrame] = {}
    for level in ("london", "asia", "pd"):
        for with_smt in (False, True):
            out[f"sweep:{level}{'+smt' if with_smt else ''}"] = sweep_signals(f, level, with_smt)
    for bands in (("RH", "RL"), ("RH", "RL", "FCL2", "FCL1")):
        for window in ("all", "kz"):
            out[f"csd:{'+'.join(bands)}:{window}"] = csd_signals(f, bands, window)
    checklists = {
        "checklist:strict": SetupCfg(entry="market"),
        "checklist:no-filters": SetupCfg(entry="market", premium=False, order_flow=False),
        "checklist:no-smt": SetupCfg(entry="market", premium=False, order_flow=False,
                                     require_smt=False),
        "checklist:mss-only": SetupCfg(entry="market", premium=False, order_flow=False,
                                       confirm=("mss",)),
    }  # fmt: skip
    for name, cfg in checklists.items():
        out[name] = checklist_signals(f, chart_1m, cfg, name)
    for stop in ("range", "mid"):
        out[f"orb:{stop}"] = orb_signals(f, stop)
    for after_sweep in (False, True):
        out[f"midnight:{'after-sweep' if after_sweep else 'all'}"] = midnight_signals(
            f, after_sweep)  # fmt: skip
    out.update(smt_signal_sets(chart_1m, corr_1m, kind, mintick, inverted))
    return out


# The research run.
# Targets per family, fixed before the run: a multiple of the risk and the family's own level.
FAMILY_TARGETS = {
    "sweep": (("rr", 2.0), ("level", 0.0)),
    "csd": (("eq", 0.0), ("rr", 2.0)),
    "checklist": (("level", 0.0), ("rr", 2.0)),
    "orb": (("rr", 1.0), ("rr", 2.0)),
    "midnight": (("level", 0.0), ("rr", 2.0)),
    "smt": (("rr", 2.0), ("eq", 0.0)),
}
MAX_HOLD_S = 4 * 3600


def target_label(target: str, target_r: float) -> str:
    return f"{target_r:g}R" if target == "rr" else target


def candidate_trades(
    sets: dict[str, pd.DataFrame], candles_1m: pd.DataFrame, cost: float
) -> tuple[dict[str, pd.DataFrame], dict[str, TradeCfg]]:
    """Every signal set traded with each of its family's targets: {key: trades}, {key: cfg}."""
    trades, cfgs = {}, {}
    for name, sig in sets.items():
        for target, target_r in FAMILY_TARGETS[name.split(":")[0]]:
            cfg = TradeCfg(target=target, target_r=target_r or 2.0, max_hold_s=MAX_HOLD_S,
                           cost=cost)  # fmt: skip
            key = f"{name} -> {target_label(target, target_r)}"
            trades[key] = simulate(sig, candles_1m, cfg).trades
            cfgs[key] = cfg
    return trades, cfgs


def load_cached_1m(cache_dir: Path, source: str, symbol: str) -> pd.DataFrame:
    """Every cached day of one symbol (po3bt.cfd.data's layout), without touching a feed."""
    files = sorted((cache_dir / source / symbol).glob("*.parquet"))
    if not files:
        raise FileNotFoundError(f"no cached days under {cache_dir / source / symbol}")
    frame = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
    return frame.drop_duplicates("ts").sort_values("ts", ignore_index=True)
