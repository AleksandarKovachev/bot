"""The 90-minute PO3 setup: Purge -> SMT -> MSS / CSD -> draw on liquidity, as testable rules.

One setup per 90-minute TMU cycle and side; a short is described, a long mirrors it.
1. Time: only the cycles labelled LO M, LO D, AM M and AM D (TMU 90m); A cycles are skipped.
2. Purge: the first bar of the cycle above the previous cycle's high (TMU pch_taken_ts). Its
   close must be in premium, above the PO3 EQ and above the 00:00 NY open, and the order flow
   must be bearish: the last two completed 90m cycles made a lower high and a lower low. Then the
   setup is ARMED.
3. SMT: a new bearish SMT on the 30M or 90M cycle, from the purge bar on. Required.
4. Confirmation, from the SMT bar on (the same bar counts): a short CSD, or an MSS (a close below
   the last swing low confirmed before the purge bar). The cycle ending first drops the setup.
5. Entry: a limit at the CE of the newest bearish FVG formed from the purge bar to the
   confirmation bar (the displacement leg) and still open; without one, or with entry="market",
   at the open of the next 1m candle. The limit waits entry_window_s; T1 trading first is a miss.
6. Stop beyond the purge extreme (the highest high from the purge to the confirmation). T1 = the
   previous cycle's low; T2 = the nearest untaken session or previous-day low below T1. At T1,
   t1_share of the position exits and the rest's stop moves to the entry; with no T2 all of it
   exits at T1. A minute that reaches the stop and a target counts as the stop; a minute that
   opens beyond the stop exits at its open. R is measured on the planned risk (the limit or the
   market entry to the stop), so a better gapped fill adds R, not leverage.
7. Every purge is logged with its outcome (status / reason), the R of a trade, the cycle and the
   SMT cycles, so the setups can be counted and broken down. Trust it only after ~100 trades.
   A setup still waiting when the data ends is dropped with the reason data_end.
Each setup is scored on its own, so a short and a long, or setups of consecutive cycles, may
overlap in time.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

from po3bt.cfd.research import tf_frames
from po3bt.data.bars import ALL_TF_SECONDS
from po3bt.indicator.csd import find_csds
from po3bt.indicator.cycles import runs_on
from po3bt.indicator.fvg import fvg_frames
from po3bt.indicator.opens import true_opens
from po3bt.indicator.tmu import TmuConfig, tmu_frames
from po3bt.signals.smt_signal import SmtCfg, smt_signal_series

SETUP_LABELS = ("LO M", "LO D", "AM M", "AM D")
SMT_CYCLES = frozenset({"30M", "90M"})
CONFIRMS = ("csd", "mss")
ENTRIES = ("ce", "market")
MAX_ENTRY_GAP_S = 300
INPUT_COLUMNS = (
    "ts", "close_ts", "high", "low", "close", "label", "cycle_ts", "pch", "pcl", "pch_taken_ts",
    "pcl_taken_ts", "eq", "dr_low", "dr_range", "midnight_open", "flow", "smt_dir", "smt_cycles",
    "csd_long", "csd_short", "swing_high", "swing_low", "untaken_highs", "untaken_lows",
)  # fmt: skip
SETUP_COLUMNS = (
    "cycle_ts", "label", "dir", "purge_ts", "level", "status", "reason", "smt_ts", "smt_cycles",
    "confirm_ts", "confirm", "entry_kind", "start_ts", "entry", "stop", "t1", "t2", "risk",
    "exit_ts", "exit_reason", "r",
)  # fmt: skip


@dataclass(frozen=True)
class SetupCfg:
    labels: tuple[str, ...] = SETUP_LABELS
    premium: bool = True  # rule 2's premium / discount filter
    order_flow: bool = True  # rule 2's 90m order-flow filter
    require_smt: bool = True  # rule 3; False confirms without an SMT (to measure what it adds)
    confirm: tuple[str, ...] = CONFIRMS
    entry: str = "ce"  # ce: the FVG's CE when there is one, else market | market
    swing_n: int = 2  # bars on each side of an MSS swing
    stop_buffer: float = 0.0  # price units beyond the purge extreme
    t1_share: float = 0.5
    entry_window_s: int = 5400
    max_hold_s: int = 4 * 3600
    cost: float = 0.0  # round trip, price units
    max_cost_r: float = 0.25  # skip a trade whose cost is more than this share of its risk

    def __post_init__(self):
        if not self.confirm or set(self.confirm) - set(CONFIRMS):
            raise ValueError(f"confirm must be some of {list(CONFIRMS)}, got {self.confirm}")
        if self.entry not in ENTRIES:
            raise ValueError(f"unknown entry {self.entry!r}, expected one of {list(ENTRIES)}")
        if self.swing_n < 1:
            raise ValueError(f"swing_n must be at least 1, got {self.swing_n}")
        if not 0 < self.t1_share <= 1:
            raise ValueError(f"t1_share must be in (0, 1], got {self.t1_share}")
        if self.stop_buffer < 0 or self.cost < 0 or not self.max_cost_r > 0:
            raise ValueError("stop_buffer and cost must be >= 0, max_cost_r > 0")
        if self.entry_window_s < 60 or self.max_hold_s < 60:
            raise ValueError("entry_window_s and max_hold_s must be at least 60")


@dataclass(frozen=True)
class SetupResult:
    setups: pd.DataFrame  # one row per purge of an eligible cycle (SETUP_COLUMNS)
    funnel: dict[str, int]  # purges, armed, smt, confirmed, filled


def last_swings(high: np.ndarray, low: np.ndarray, n: int) -> tuple[np.ndarray, np.ndarray]:
    """Per bar: the last swing high and swing low confirmed by it (NaN: none yet). A swing low's
    low is below the n bars before it and not above the n bars after it, which confirm it."""
    swing_high = np.full(len(low), math.nan)
    swing_low = np.full(len(low), math.nan)
    last_high = last_low = math.nan
    for i in range(len(low)):
        j = i - n
        if j >= n:
            if low[j] < low[j - n : j].min() and low[j] <= low[j + 1 : i + 1].min():
                last_low = low[j]
            if high[j] > high[j - n : j].max() and high[j] >= high[j + 1 : i + 1].max():
                last_high = high[j]
        swing_high[i], swing_low[i] = last_high, last_low
    return swing_high, swing_low


def order_flow(cycle_ts: np.ndarray, pch: np.ndarray, pcl: np.ndarray) -> np.ndarray:
    """Per bar: +1 when the last two completed 90m cycles made a higher high and a higher low,
    -1 for a lower high and a lower low, else 0. A cycle completes when the next one starts."""
    out = np.zeros(len(cycle_ts), dtype=np.int64)
    done: list[tuple[float, float]] = []
    flow = 0
    for i in range(len(cycle_ts)):
        if i > 0 and cycle_ts[i] != cycle_ts[i - 1] and cycle_ts[i] >= 0:
            if not math.isnan(pch[i]):
                done.append((pch[i], pcl[i]))
            if len(done) >= 2:
                (h2, l2), (h1, l1) = done[-2], done[-1]
                flow = 1 if h1 > h2 and l1 > l2 else -1 if h1 < h2 and l1 < l2 else 0
        out[i] = flow
    return out


def _untaken(tmu, side: str) -> list[tuple[float, ...]]:
    # Per bar: the untaken session and previous-day highs (or lows).
    frames = [*tmu.sessions.values(), *[f for p, f in tmu.levels.items() if p == "D"]]
    columns = [(f[side].to_numpy(dtype=float), f[f"{side}_untaken"].to_numpy(dtype=bool))
               for f in frames]  # fmt: skip
    n = len(frames[0]) if frames else 0
    return [tuple(v[i] for v, ok in columns if ok[i] and not math.isnan(v[i])) for i in range(n)]


def build_inputs(
    chart_1m: pd.DataFrame,
    corr_1m: Sequence[pd.DataFrame],
    tf: str = "5m",
    kind: str = "metal",
    mintick: float = 0.01,
    tol_pct: float = 0.0,
    inverted: Sequence[bool] = (),
    swing_n: int = 2,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The per-bar inputs of find_setups (INPUT_COLUMNS) on tf bars, and the FVG gaps frame."""
    crypto = kind == "crypto"
    tf_secs = ALL_TF_SECONDS[tf]
    if not runs_on("90M", tf_secs):
        raise ValueError(f"the checklist needs the 90M SMT, which runs on charts up to 30m, "
                         f"not {tf}")  # fmt: skip
    frame = tf_frames(chart_1m, corr_1m, [tf], SMT_CYCLES, kind, mintick, tol_pct, inverted)[tf]
    bars = frame.bars
    sig = smt_signal_series(frame.smt, tf_secs, SmtCfg(cycles=SMT_CYCLES, state="new"))
    tmu = tmu_frames(bars, tf_secs, TmuConfig(sizes=("90m",), crypto=crypto))
    cycle = tmu.cycles["90m"]
    csd = find_csds(bars, tf_secs, mintick=mintick, kind=kind)
    long_ts = {e.ts for e in csd if e.side == "long"}
    short_ts = {e.ts for e in csd if e.side == "short"}
    high, low = bars["high"].to_numpy(dtype=float), bars["low"].to_numpy(dtype=float)
    swing_high, swing_low = last_swings(high, low, swing_n)
    cycle_ts = np.where(cycle["slot"].to_numpy() >= 0, cycle["start_ts"].to_numpy(), -1)
    pch, pcl = cycle["pch"].to_numpy(dtype=float), cycle["pcl"].to_numpy(dtype=float)
    ts = bars["ts"].to_numpy(dtype=np.int64)
    inputs = pd.DataFrame({
        "ts": ts, "close_ts": bars["close_ts"].to_numpy(dtype=np.int64), "high": high, "low": low,
        "close": bars["close"].to_numpy(dtype=float), "label": cycle["label"].to_numpy(),
        "cycle_ts": cycle_ts, "pch": pch, "pcl": pcl,
        "pch_taken_ts": cycle["pch_taken_ts"].to_numpy(),
        "pcl_taken_ts": cycle["pcl_taken_ts"].to_numpy(),
        "eq": frame.dr_low + frame.dr_range / 2, "dr_low": frame.dr_low,
        "dr_range": frame.dr_range,
        "midnight_open": true_opens(bars, crypto)["midnight_open"].to_numpy(dtype=float),
        "flow": order_flow(cycle_ts, pch, pcl), "smt_dir": sig["dir"].to_numpy(),
        "smt_cycles": sig["cycles"].to_numpy(), "csd_long": [t in long_ts for t in ts],
        "csd_short": [t in short_ts for t in ts], "swing_high": swing_high, "swing_low": swing_low,
        "untaken_highs": _untaken(tmu, "high"), "untaken_lows": _untaken(tmu, "low"),
    })  # fmt: skip
    gaps = fvg_frames(bars, tf_secs, mintick=mintick, kind=kind).gaps
    return inputs, gaps


@dataclass
class _Setup:
    row: dict
    direction: int
    extreme: float
    swing: float
    purge_ts: int


def _context_fails(cfg: SetupCfg, d: int, r) -> str | None:
    if cfg.premium:
        premium = r.close > r.eq and r.close > r.midnight_open
        discount = r.close < r.eq and r.close < r.midnight_open
        if not (premium if d < 0 else discount):
            return "premium" if d < 0 else "discount"
    if cfg.order_flow and r.flow != d:
        return "order_flow"
    return None


def _ce_entry(gaps: pd.DataFrame, d: int, lo_ts: int, hi_ts: int) -> float | None:
    # The CE of the newest FVG of the side formed in [lo_ts, hi_ts] and still open at hi_ts.
    if gaps is None or len(gaps) == 0:
        return None
    side = gaps[(gaps["kind"] == "fvg") & (gaps["direction"] == ("bear" if d < 0 else "bull"))
                & (gaps["formed_ts"] >= lo_ts) & (gaps["formed_ts"] <= hi_ts)]  # fmt: skip
    end = side["end_ts"]
    side = side[end.isna() | (end > hi_ts)]
    return None if len(side) == 0 else float(side.sort_values("formed_ts")["ce"].iloc[-1])


def manage_trade(
    d: int,
    start_ts: int,
    limit: float | None,
    stop: float,
    t1: float,
    t2: float,
    candles_1m: pd.DataFrame,
    cfg: SetupCfg,
) -> dict:
    """The fill and exits of one confirmed setup on 1m candles from start_ts (status, reason,
    entry_kind, start_ts, entry, risk, exit_ts, exit_reason, r)."""
    ts = candles_1m["ts"].to_numpy(dtype=np.int64)
    o, h, lo, c = (candles_1m[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    i = int(np.searchsorted(ts, start_ts))
    if i >= len(ts) or ts[i] - start_ts > MAX_ENTRY_GAP_S:
        return {"status": "missed", "reason": "no_candle"}

    def beyond(k: int, level: float, up: bool) -> bool:
        return h[k] >= level if up else lo[k] <= level

    kind = "market" if limit is None else "ce"
    if limit is None:
        f, entry = i, o[i]
    else:
        f = None
        k = i
        while k < len(ts) and ts[k] < start_ts + cfg.entry_window_s:
            if beyond(k, t1, d > 0):
                return {"status": "missed", "reason": "target_ran", "entry_kind": kind}
            if beyond(k, limit, d < 0):
                f, entry = k, (max(limit, o[k]) if d < 0 else min(limit, o[k]))
                break
            k += 1
        if f is None:
            return {"status": "missed", "reason": "no_fill", "entry_kind": kind}
    risk = d * ((entry if limit is None else limit) - stop)
    out = {"entry_kind": kind, "start_ts": int(ts[f]), "entry": entry, "risk": risk}
    if not risk > 0:
        return {**out, "status": "skipped", "reason": "bad_stop"}
    if cfg.cost > cfg.max_cost_r * risk:
        return {**out, "status": "skipped", "reason": "small_risk"}
    if not d * (t1 - entry) > 0:
        return {**out, "status": "skipped", "reason": "target_gone"}
    split = not math.isnan(t2) and cfg.t1_share < 1 and d * (t2 - t1) > 0
    share, first, stage_stop, target = 1.0, None, stop, t1
    end = int(np.searchsorted(ts, ts[f] + cfg.max_hold_s))
    k, reason, exit_price = f, None, math.nan
    while k < min(end, len(ts)):
        if beyond(k, stage_stop, d < 0):
            worse = entry if k == f else o[k]  # a later minute can open beyond the stop
            exit_price = max(stage_stop, worse) if d < 0 else min(stage_stop, worse)
            reason = "stop" if first is None else "be"
            break
        if beyond(k, target, d > 0):  # a limit's fill minute never reaches T1: that is a miss
            if first is None and split:
                first, share, stage_stop, target = t1, cfg.t1_share, entry, t2
                if not (beyond(k, t2, d > 0) and not beyond(k, entry, d < 0)):
                    k += 1
                    continue
            reason, exit_price = ("t1" if first is None else "t2"), target
            break
        k += 1
    if reason is None:
        k = min(end, len(ts)) - 1
        held = ts[k] + 60 >= ts[f] + cfg.max_hold_s
        reason, exit_price = ("time" if held else "end"), c[k]
    move = d * (exit_price - entry) if first is None else (
        share * d * (first - entry) + (1 - share) * d * (exit_price - entry))  # fmt: skip
    r = (move - cfg.cost) / risk
    return {**out, "status": "filled", "reason": "", "exit_ts": int(ts[k]) + 60,
            "exit_reason": reason, "r": r}  # fmt: skip


def find_setups(
    inputs: pd.DataFrame, gaps: pd.DataFrame | None, candles_1m: pd.DataFrame, cfg: SetupCfg
) -> SetupResult:
    """Run the checklist over the per-bar inputs (build_inputs) in time order."""
    rows: list[dict] = []
    open_: dict[int, _Setup] = {}
    done: set[tuple[int, int]] = set()
    current = -1
    before = (math.nan, math.nan)  # the swing high and low as of the previous bar

    def close_open(reason_by_stage) -> None:
        for s in open_.values():
            s.row.update(status="dropped", reason=reason_by_stage(s))
            rows.append(s.row)
        open_.clear()

    for r in inputs.itertuples(index=False):
        swings, before = before, (r.swing_high, r.swing_low)
        if r.cycle_ts != current:
            close_open(lambda s: "no_confirm" if s.row["smt_ts"] >= 0 else "no_smt")
            current = r.cycle_ts
        if r.cycle_ts < 0 or r.label not in cfg.labels:
            continue
        for d, taken, level in ((-1, r.pch_taken_ts, r.pch), (1, r.pcl_taken_ts, r.pcl)):
            if taken != r.ts or (r.cycle_ts, d) in done:
                continue
            done.add((r.cycle_ts, d))
            row = dict.fromkeys(SETUP_COLUMNS, math.nan) | {
                "cycle_ts": r.cycle_ts, "label": r.label, "dir": d, "purge_ts": r.ts,
                "level": level, "smt_ts": -1, "smt_cycles": "", "confirm_ts": -1, "confirm": "",
                "entry_kind": "", "start_ts": -1, "exit_ts": -1, "exit_reason": "",
            }  # fmt: skip
            failed = _context_fails(cfg, d, r)
            if failed:
                rows.append(row | {"status": "filtered", "reason": failed})
                continue
            swing = swings[1] if d < 0 else swings[0]
            open_[d] = _Setup(row, d, r.high if d < 0 else r.low, swing, r.ts)
        for d, s in list(open_.items()):
            s.extreme = max(s.extreme, r.high) if d < 0 else min(s.extreme, r.low)
            if s.row["smt_ts"] < 0 and r.smt_dir == d:
                s.row.update(smt_ts=r.ts, smt_cycles=r.smt_cycles)
            if cfg.require_smt and s.row["smt_ts"] < 0:
                continue
            csd = r.csd_short if d < 0 else r.csd_long
            mss = not math.isnan(s.swing) and (r.close < s.swing if d < 0 else r.close > s.swing)
            how = next((name for name, hit in (("csd", csd), ("mss", mss))
                        if hit and name in cfg.confirm), "")  # fmt: skip
            if not how:
                continue
            del open_[d]
            t1 = r.pcl if d < 0 else r.pch
            levels = r.untaken_lows if d < 0 else r.untaken_highs
            beyond_t1 = [x for x in levels if d * (x - t1) > 0]
            t2 = (max(beyond_t1) if d < 0 else min(beyond_t1)) if beyond_t1 else math.nan
            stop = s.extreme - d * cfg.stop_buffer
            s.row.update(confirm_ts=r.ts, confirm=how, stop=stop, t1=t1, t2=t2)
            if math.isnan(t1):
                rows.append(s.row | {"status": "dropped", "reason": "no_target"})
                continue
            limit = None if cfg.entry == "market" else _ce_entry(gaps, d, s.purge_ts, r.ts)
            trade = manage_trade(d, int(r.close_ts), limit, stop, t1, t2, candles_1m, cfg)
            rows.append(s.row | trade)
    close_open(lambda s: "data_end")
    setups = pd.DataFrame(rows, columns=list(SETUP_COLUMNS))
    status = setups["status"]
    funnel = {
        "purges": len(setups),
        "armed": int((status != "filtered").sum()),
        "smt": int((setups["smt_ts"] >= 0).sum()),
        "confirmed": int((setups["confirm_ts"] >= 0).sum()),
        "filled": int((status == "filled").sum()),
    }
    return SetupResult(setups, funnel)
