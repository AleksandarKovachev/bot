"""CSD (change in state of delivery): a port of ICT PO3 Streamlined v28.1 (Pine v6), sections
CSD STRUCTURAL ZONES (L1277-1300), ADJACENT DR ZONES (L1302-1351), CSD DETECTOR (L1354-1543)
and GOLDBACH (L1545-1548, levels computed in DRAWING L2559-2572).

Zones. A bar's dealing range is the PO3 partition holding its close (L1265-1275, the po3.py
math). RH and RL are bands of half-width DR/9 around dr_high and dr_low; FCL2 and FCL1 are bands
of half-width DR/27 around the upper and the lower third (L1278-1287). The adjacent zones repeat
the same lines one range above and one below (L1303-1323).

Detector. Four independent detectors (L1534-1537): a short at RH, a long at RL and, only when the
FCL scan is on, a short at FCL2 and a long at FCL1. Each band has a top, a mid (the level), a bot
and t1, the Type-1 close target: csd2_lo for RH, csd1_hi for RL, dr_eq for both FCL bands. On
closed bars only, a short works like this (the long mirrors it, highs <-> lows, up <-> down):
* It arms when the high crosses into the band from below: high >= bot and the previous high < bot
  (L1408). A bar already in the band never arms, so bar 0 cannot. The band is the arm bar's own,
  so a bar crossing RH and closing above it is tested against the next range's RH. The band and
  the partition are frozen on the arm bar and everything after is measured against them
  (L1389-1411).
* The tap is the highest high since arming (L1421); the first bar with the tap above top is the
  pierce (L1444).
* Before classifying it gives up when the close's partition is 2 or more away from the arm-time
  one, or when the bar is more than t3_window bars after the pierce (L1452-1455).
* Only a down candle (close < open) confirms (L1467). The depth of the tap picks the type
  (L1473-1479): Type 3 = tap > top, the previous close >= mid and bot < close < mid (a return
  through the mid); Type 2 = tap >= mid and close < bot (past the whole band); Type 1 = tap < mid
  and close < t1 (past the FCL fractal). Any confirmation disarms.
* Unconfirmed, it stays armed ("While valid") or, in "Custom bars" mode, gives up after the bar
  that is window_n bars past the arm bar (L1491).
* The delivery leg is the high / low of the bars that brought the close back (L1414-1440, L1488):
  it starts on the arm bar, a deeper tap ends it and the next bar that is not deeper starts a new
  one; a confirming bar that is itself the deeper tap is a one-bar leg.
The CSD Long / Short alerts fire on a bar with any long / short confirmation (L1542, L2620).

Not ported: the drawing (boxes, tags, max marks, colours) and the per-type display toggles, which
only hide marks (L1502; alerts and disarming ignore them). The metals futures reference is not
ported (one feed per run, as in po3.py), so the detection candle is the chart candle (L1294-1297).
"""

import math
from collections.abc import Sequence
from dataclasses import astuple, dataclass, fields

import pandas as pd

from po3bt.indicator.po3 import KINDS, Po3Tracker, auto_mult, po3_series

BANDS = ("RH", "RL", "FCL2", "FCL1")  # the f_csd call order, L1534-1537
SHORT_BANDS = frozenset({"RH", "FCL2"})
WINDOWS = ("While valid", "Custom bars")  # i_csd_win_mode, L969
_WINDOW_LIMITS = (1, 50)  # minval / maxval of i_csd_win_n and i_csd_t3win, L970-972
# (name, upper %, lower %) of the DR measured from the top, L2559-2570, then ERD L2571-2572.
GOLDBACH = (("RB", 0.03, 0.97), ("OB", 0.11, 0.89), ("FVG", 0.17, 0.83),
            ("LV", 0.29, 0.71), ("BR", 0.41, 0.59), ("MB", 0.47, 0.53))  # fmt: skip
ERD = 0.111


@dataclass(frozen=True)
class CsdZones:
    """The dealing range of one bar and its structural zones (L1265-1287)."""

    partition: int
    dr_low: float
    dr_high: float
    dr_range: float
    dr_eq: float
    fcl_1: float
    fcl_2: float
    sub_step: float  # DR / 9, the half-width of RH and RL
    micro_step: float  # DR / 27, the half-width of FCL2 and FCL1
    rh_hi: float
    rh_lo: float
    rl_hi: float
    rl_lo: float
    csd2_hi: float
    csd2_lo: float
    csd1_hi: float
    csd1_lo: float

    def levels(self, band: str) -> tuple[float, float, float, float]:
        """(top, mid, bot, t1) of a detector band: the f_csd arguments of L1534-1537."""
        if band == "RH":
            return self.rh_hi, self.dr_high, self.rh_lo, self.csd2_lo
        if band == "RL":
            return self.rl_hi, self.dr_low, self.rl_lo, self.csd1_hi
        if band == "FCL2":
            return self.csd2_hi, self.fcl_2, self.csd2_lo, self.dr_eq
        if band == "FCL1":
            return self.csd1_hi, self.fcl_1, self.csd1_lo, self.dr_eq
        raise ValueError(f"unknown band {band!r}, expected one of {list(BANDS)}")


@dataclass(frozen=True)
class AdjacentZones:
    """The lines of the range above (hi_*) and below (lo_*) the dealing range (L1303-1323)."""

    hi_rh: float
    hi_f2: float
    hi_f1: float
    hi_eq: float
    hi_rh_hi: float
    hi_rh_lo: float
    hi_f2_hi: float
    hi_f2_lo: float
    hi_f1_hi: float
    hi_f1_lo: float
    lo_rl: float
    lo_f1: float
    lo_f2: float
    lo_eq: float
    lo_rl_hi: float
    lo_rl_lo: float
    lo_f1_hi: float
    lo_f1_lo: float
    lo_f2_hi: float
    lo_f2_lo: float


@dataclass(frozen=True)
class CsdSettings:
    """The CSD Detector inputs and their Pine defaults (L963-972)."""

    short: bool = True  # i_csd_short: the RH (and FCL2) shorts
    long: bool = True  # i_csd_long: the RL (and FCL1) longs
    fcl: bool = False  # i_csd_fcl: also scan the FCL bands
    window: str = "While valid"  # i_csd_win_mode
    window_n: int = 5  # i_csd_win_n, used only by "Custom bars"
    t3_window: int = 5  # i_csd_t3win: bars after the pierce

    def __post_init__(self) -> None:
        if self.window not in WINDOWS:
            raise ValueError(f"unknown window {self.window!r}, expected one of {list(WINDOWS)}")
        lo, hi = _WINDOW_LIMITS
        for name in ("window_n", "t3_window"):
            if not lo <= getattr(self, name) <= hi:
                raise ValueError(f"{name} must be in [{lo}, {hi}], got {getattr(self, name)!r}")


@dataclass(frozen=True)
class CsdEvent:
    ts: int  # the bar whose body close confirmed
    band: str  # RH | RL | FCL2 | FCL1
    side: str  # short | long
    type: int  # 1 | 2 | 3
    close: float  # the confirming close
    through: float  # the level it closed through: Type 1 t1, Type 2 bot (short) / top, Type 3 mid
    top: float  # top, mid, bot, t1: the band frozen on the arm bar (a_top, a_mid, a_bot, a_t1)
    mid: float
    bot: float
    t1: float
    partition: int  # the partition of the arm bar (a_part)
    tap: float  # the deepest tap: the highest high of a short, the lowest low of a long
    tap_ts: int  # the bar of the tap (tapbar)
    arm_ts: int  # the bar that crossed into the band
    pierce_ts: int | None  # the first bar with the tap beyond the outer edge (t3pb)
    leg_ts: int  # the first bar of the delivery leg and the leg's high / low (dl_*)
    leg_hi: float
    leg_lo: float


EVENT_COLUMNS = tuple(f.name for f in fields(CsdEvent))
_EVENT_DTYPES = {name: "float64" for name in EVENT_COLUMNS} | {
    "ts": "int64", "band": "object", "side": "object", "type": "int64", "partition": "int64",
    "tap_ts": "int64", "arm_ts": "int64", "pierce_ts": "Int64", "leg_ts": "int64",
}  # fmt: skip


def zones_for(close: float, po3: float, mult: float, dr_shift: int = 0) -> CsdZones:
    """The zones of the bar closing at close (L1266-1287); dr_low equals po3.dr_low_for."""
    partition = math.floor(close * mult / po3) + dr_shift
    dr_low_raw = partition * po3
    dr_low = dr_low_raw / mult
    dr_high = (dr_low_raw + po3) / mult
    dr_range = dr_high - dr_low
    step3 = dr_range / 3.0
    fcl_1 = dr_low + step3
    fcl_2 = dr_high - step3
    sub_step = step3 / 3.0
    micro_step = sub_step / 3.0
    return CsdZones(
        partition, dr_low, dr_high, dr_range, (dr_high + dr_low) / 2.0, fcl_1, fcl_2,
        sub_step, micro_step, dr_high + sub_step, dr_high - sub_step, dr_low + sub_step,
        dr_low - sub_step, fcl_2 + micro_step, fcl_2 - micro_step, fcl_1 + micro_step,
        fcl_1 - micro_step,
    )  # fmt: skip


def adjacent_zones(z: CsdZones) -> AdjacentZones:
    """L1303-1323."""
    step3 = z.dr_range / 3.0
    hi_rh = z.dr_high + z.dr_range
    hi_f2 = hi_rh - step3
    hi_f1 = z.dr_high + step3
    lo_rl = z.dr_low - z.dr_range
    lo_f1 = lo_rl + step3
    lo_f2 = z.dr_low - step3
    sub, micro = z.sub_step, z.micro_step
    return AdjacentZones(
        hi_rh, hi_f2, hi_f1, z.dr_high + z.dr_range / 2.0, hi_rh + sub, hi_rh - sub,
        hi_f2 + micro, hi_f2 - micro, hi_f1 + micro, hi_f1 - micro,
        lo_rl, lo_f1, lo_f2, z.dr_low - z.dr_range / 2.0, lo_rl + sub, lo_rl - sub,
        lo_f1 + micro, lo_f1 - micro, lo_f2 + micro, lo_f2 - micro,
    )  # fmt: skip


def gap_dim(g_lo: float, g_hi: float, z: CsdZones) -> int:
    """Pine f_gap_dim (L1343-1351), the FVG transparency offset: 0 when the RH / RL / FCL bands
    and the EQ band (dr_eq +- DR/27) cover at least 75% of the gap, 8 when they cover some of it,
    15 when none (or the gap has no height)."""
    bands = ((z.rh_lo, z.rh_hi), (z.rl_lo, z.rl_hi), (z.csd2_lo, z.csd2_hi),
             (z.csd1_lo, z.csd1_hi), (z.dr_eq - z.micro_step, z.dr_eq + z.micro_step))  # fmt: skip
    height = g_hi - g_lo
    covered = sum(max(0.0, min(g_hi, hi) - max(g_lo, lo)) for lo, hi in bands)
    ratio = covered / height if height > 0 else 0.0
    return 0 if ratio >= 0.75 else 8 if ratio > 0.0 else 15


def goldbach_levels(z: CsdZones) -> dict[str, tuple[float, float]]:
    """The mirrored Goldbach pairs (upper, lower) of the dealing range (L2559-2572)."""
    out = {name: (z.dr_high - up * z.dr_range, z.dr_high - down * z.dr_range)
           for name, up, down in GOLDBACH}  # fmt: skip
    out["ERD"] = (z.dr_high + ERD * z.dr_range, z.dr_low - ERD * z.dr_range)
    return out


class _Detector:
    """One f_csd call site (L1372-1493); its var state lives across bars."""

    def __init__(self, band: str, settings: CsdSettings):
        self.band = band
        self.short = band in SHORT_BANDS
        self._custom = settings.window == "Custom bars"
        self._window_n = settings.window_n
        self._t3_window = settings.t3_window
        self._armed = False
        self._levels = (math.nan, math.nan, math.nan, math.nan)
        self._partition = 0
        self._arm_ts = 0
        self._tap = math.nan
        self._tap_ts = 0
        self._since = 0
        self._pierce_i: int | None = None
        self._pierce_ts: int | None = None
        self._leg_on = False
        self._leg_ts = 0
        self._leg_hi = math.nan
        self._leg_lo = math.nan

    def step(
        self,
        i: int,
        ts: int,
        bar: tuple[float, float, float, float],
        prev: tuple[float, float, float] | None,
        levels: tuple[float, float, float, float],
        partition: int,
    ) -> CsdEvent | None:
        op, hi, lo, cl = bar
        if not self._armed and prev is not None:
            self._try_arm(ts, hi, lo, prev, levels, partition)
        if not self._armed or prev is None:
            return None
        self._track(ts, hi, lo)
        self._since += 1
        top, _, bot, _ = self._levels
        if self._pierce_i is None and (self._tap > top if self.short else self._tap < bot):
            self._pierce_i, self._pierce_ts = i, ts
        far = abs(partition - self._partition) >= 2
        stale = self._pierce_i is not None and i - self._pierce_i > self._t3_window
        if far or stale:
            self._armed = False
            return None
        found = self._classify(op, cl, prev[2])
        if found is None:
            if self._custom and self._since > self._window_n:
                self._armed = False
            return None
        if not self._leg_on:
            self._leg_ts, self._leg_hi, self._leg_lo = ts, hi, lo
        self._armed = False
        kind, through = found
        return CsdEvent(
            ts, self.band, "short" if self.short else "long", kind, cl, through, *self._levels,
            self._partition, self._tap, self._tap_ts, self._arm_ts, self._pierce_ts,
            self._leg_ts, self._leg_hi, self._leg_lo,
        )  # fmt: skip

    def _try_arm(
        self,
        ts: int,
        hi: float,
        lo: float,
        prev: tuple[float, float, float],
        levels: tuple[float, float, float, float],
        partition: int,
    ) -> None:
        top, _, bot, _ = levels
        fresh = (hi >= bot and prev[0] < bot) if self.short else (lo <= top and prev[1] > top)
        if not fresh:
            return
        self._armed = True
        self._levels, self._partition, self._arm_ts = levels, partition, ts
        self._tap, self._tap_ts = (hi if self.short else lo), ts
        self._since = 0
        self._pierce_i = self._pierce_ts = None
        self._leg_on = False

    def _track(self, ts: int, hi: float, lo: float) -> None:
        if (hi > self._tap) if self.short else (lo < self._tap):
            self._tap, self._tap_ts = (hi if self.short else lo), ts
            self._leg_on = False
        elif self._leg_on:
            self._leg_hi = max(self._leg_hi, hi)
            self._leg_lo = min(self._leg_lo, lo)
        else:
            self._leg_on = True
            self._leg_ts, self._leg_hi, self._leg_lo = ts, hi, lo

    def _classify(self, op: float, cl: float, prev_close: float) -> tuple[int, float] | None:
        top, mid, bot, t1 = self._levels
        tap = self._tap
        if self.short:
            if not cl < op:
                return None
            if tap > top and bot < cl < mid and prev_close >= mid:
                return 3, mid
            if tap >= mid and cl < bot:
                return 2, bot
            if tap < mid and cl < t1:
                return 1, t1
            return None
        if not cl > op:
            return None
        if tap < bot and mid < cl < top and prev_close <= mid:
            return 3, mid
        if tap <= mid and cl > top:
            return 2, top
        if tap > mid and cl > t1:
            return 1, t1
        return None


class CsdEngine:
    """The enabled detectors (L1534-1537) over closed bars, given each bar's PO3 size (from
    po3_series or Po3Tracker). zones holds the last bar's zones."""

    def __init__(
        self, settings: CsdSettings = CsdSettings(), kind: str = "crypto", dr_shift: int = 0
    ):
        if kind not in KINDS:
            raise ValueError(f"unknown kind {kind!r}, expected one of {list(KINDS)}")
        enabled = {
            "RH": settings.short,
            "RL": settings.long,
            "FCL2": settings.fcl and settings.short,
            "FCL1": settings.fcl and settings.long,
        }
        self._detectors = [_Detector(band, settings) for band in BANDS if enabled[band]]
        self._kind = kind
        self._dr_shift = dr_shift
        self._prev: tuple[float, float, float] | None = None
        self._i = 0
        self.zones: CsdZones | None = None

    def step(
        self, ts: int, open_: float, high: float, low: float, close: float, po3: float
    ) -> list[CsdEvent]:
        """The CSDs confirmed by this closed bar, in BANDS order."""
        zones = zones_for(close, po3, auto_mult(close, self._kind), self._dr_shift)
        bar = (open_, high, low, close)
        events = []
        for detector in self._detectors:
            event = detector.step(self._i, ts, bar, self._prev, zones.levels(detector.band),
                                  zones.partition)  # fmt: skip
            if event is not None:
                events.append(event)
        self._prev = (high, low, close)
        self._i += 1
        self.zones = zones
        return events


class CsdTracker:
    """CsdEngine fed by Po3Tracker, one closed bar at a time, for live data: update() returns
    what find_csds returns for the same bar of the same history."""

    def __init__(
        self,
        tf_secs: int,
        po3: str | int = "Auto",
        dr_width: str = "Auto",
        mintick: float = 0.01,
        kind: str = "crypto",
        dr_shift: int = 0,
        settings: CsdSettings = CsdSettings(),
    ):
        self._po3 = Po3Tracker(tf_secs, po3, dr_width, mintick, kind)
        self.engine = CsdEngine(settings, kind, dr_shift)

    def update(
        self, ts: int, open_: float, high: float, low: float, close: float
    ) -> list[CsdEvent]:
        po3 = self._po3.update(high, low, close)
        return self.engine.step(ts, open_, high, low, close, po3)


def _columns(bars: pd.DataFrame) -> tuple[list[int], list[list[float]]]:
    ohlc = [bars[name].to_numpy(dtype=float).tolist() for name in ("open", "high", "low", "close")]
    return [int(t) for t in bars["ts"].tolist()], ohlc


def find_csds(
    bars: pd.DataFrame,
    tf_secs: int,
    po3: str | int = "Auto",
    dr_width: str = "Auto",
    mintick: float = 0.01,
    kind: str = "crypto",
    dr_shift: int = 0,
    settings: CsdSettings = CsdSettings(),
) -> list[CsdEvent]:
    """Every CSD of the bars (ts, open, high, low, close; sorted, all closed), oldest first."""
    po3_values = po3_series(bars, tf_secs, po3, dr_width, mintick, kind).tolist()
    engine = CsdEngine(settings, kind, dr_shift)
    ts, (op, hi, lo, cl) = _columns(bars)
    events = []
    for row in zip(ts, op, hi, lo, cl, po3_values):
        events.extend(engine.step(*row))
    return events


def events_frame(events: Sequence[CsdEvent]) -> pd.DataFrame:
    """One row per event, the CsdEvent fields as columns (pierce_ts is a nullable Int64)."""
    frame = pd.DataFrame([astuple(e) for e in events], columns=list(EVENT_COLUMNS))
    return frame.astype(_EVENT_DTYPES)


def alert_flags(bars: pd.DataFrame, events: Sequence[CsdEvent]) -> pd.DataFrame:
    """Per bar: csd_long / csd_short = Pine csd_any_long / csd_any_short (L1542-1543), the
    "CSD Long" / "CSD Short" alerts (L2620-2621). Indexed like bars."""
    long_ts = {e.ts for e in events if e.side == "long"}
    short_ts = {e.ts for e in events if e.side == "short"}
    ts = bars["ts"]
    return pd.DataFrame({"ts": ts, "csd_long": ts.isin(long_ts), "csd_short": ts.isin(short_ts)})


def zones_frame(
    bars: pd.DataFrame,
    tf_secs: int,
    po3: str | int = "Auto",
    dr_width: str = "Auto",
    mintick: float = 0.01,
    kind: str = "crypto",
    dr_shift: int = 0,
) -> pd.DataFrame:
    """Per bar: ts, po3, mult, the CsdZones fields, dr_changed (the partition differs from the
    previous bar's, L1331-1333: the "New Dealing Range" alert) and in_premium (close > dr_eq,
    L1325). Indexed like bars."""
    po3_values = po3_series(bars, tf_secs, po3, dr_width, mintick, kind).tolist()
    ts, (_, _, _, close) = _columns(bars)
    rows = []
    prev_partition: int | None = None
    for t, c, p in zip(ts, close, po3_values):
        mult = auto_mult(c, kind)
        z = zones_for(c, p, mult, dr_shift)
        changed = prev_partition is not None and z.partition != prev_partition
        prev_partition = z.partition
        rows.append((t, p, mult, *astuple(z), changed, c > z.dr_eq))
    names = ["ts", "po3", "mult", *(f.name for f in fields(CsdZones)), "dr_changed", "in_premium"]
    return pd.DataFrame(rows, columns=names, index=bars.index)
