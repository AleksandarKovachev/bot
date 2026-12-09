"""TMU time cycles: a port of the computations of "Time Cycles (TMU) — AMD" (Pine v6).

Every clock is New York time read from the bar's OPEN, so it follows DST (L352-359). Boxes, labels,
colours, opening lines, dividers, pane labels, the 369 marks and the status table only draw, so
they are not ported.

Cycles (L363-813) run from 02:30 to 16:00 NY only (L376-424). A bar's slot is the number of whole
cycle lengths since 02:30: 270 min (London, NY AM, NY PM; L400-410), 90 min (LO A ... PM D;
L366-382), 30 min, 10 min and 200 s (the 3:20 cycle; L412-424). The phase is slot % 3: A, M, D
(L426-449), so each cycle holds three of the next size down. A cycle starts on the first bar of a
new slot with that bar's high and low and widens them on its later bars; it starts at the bar's
open minus the time since the slot began (L479-526, L552-565). EQ is the running midpoint
(L582-583). When a new cycle starts, the previous one's final high and low become its PCH and PCL,
their midpoint its PEQ (L555-557, L596-605). Bars outside 02:30-16:00 change nothing, so a day's
first cycle reads the previous trading day's last one. The Pine projects PCH / PCL for the 90m
cycle only; here every size has them. A cycle TAKES (purges) its PCH on its first bar trading
above it, its PCL below it: the Pine only draws the two lines, so the take is this port's.

Sessions (L936-1164): Asia 19:00-02:30 (an input, L217-220; it crosses midnight), London
02:30-07:00, NY AM 07:00-11:30, NY PM 11:30-16:00 (L946-948: the three 270m cycles). A session
starts on its first bar and keeps the first bar that printed its high / low (strictly beyond,
L979-989). Its levels stand until the next session of its name starts (L962-973). Once it has
ended, the first bar above its high takes the high, the first below its low the low.

Previous day / week / month (L1165-1282): request.security(D | W | M, high[1], lookahead_on) is
the previous COMPLETED period's high and low on every bar of the current period. Periods follow
the symbol's daily bars as in po3bt.indicator.htf_levels: UTC days for crypto, else the trading
day that opens at 17:00 NY; a week is the Monday-based week of those days, a month their month.
The first bar of the current period above the previous high takes it (below the low: the low).

Higher-TF AMD (L815-890), on NY dates: Week Mon-Tue A, Wed M, Thu-Fri D, no phase on Saturday and
Sunday; Month days 1-7 A, 8-14 M, 15+ D; Quarter its months 1 / 2 / 3 A / M / D; Year Q1-Q4 A / M /
D / X. A phase starts on its first bar and keeps the running high and low (L829-858).

Macro time zones (L1585-1599): minute :45 of an hour to :15 of the next, only 02:30-16:00 NY.

TF gates: a feature runs only on the chart timeframes where the Pine computes it (L318-346, L707,
L767-769, L860-865, L1183-1185). See TmuConfig for the cycle and session gates; the levels need
the chart below a day / week / 30 days, the weekly AMD at most 1 h, monthly 1 D, quarterly 1 W,
yearly 30 days.

Deviations from the Pine, which runs on years of history and keys windows more loosely:
* A cycle or session that holds the data's first bar is partial unless that bar opens at its
  start, and the oldest D / W / M period is always partial (its start is not known from the bars
  alone). A partial window is never a PCH / PCL, a session level or a previous-period level.
* A cycle is one slot of one NY date and a session one start date's (Pine: the slot alone, and a
  run of in-session bars, which merge two days across a data gap); a weekly AMD phase belongs to
  a Monday-based week (Pine: year * 100 + weekofyear, which splits a Thu-Fri phase on Jan 1).
* Cycle starts count seconds (Pine counts whole minutes, L483, so only sub-minute charts differ).

The 90m, 30m and 10m windows are po3bt.indicator.cycles' 90M, 30M and 10M windows between 02:30 and
16:00; the 270m windows are its London SESS window and its two AM/PM windows. 3:20 has no match.
"""

import math
from dataclasses import dataclass, fields
from datetime import date, datetime

import numpy as np
import pandas as pd

from po3bt.timeutil import NY

CYCLE_SECONDS: dict[str, int] = {"270m": 16200, "90m": 5400, "30m": 1800, "10m": 600, "3:20": 200}
CYCLE_SIZES = tuple(CYCLE_SECONDS)
DEFAULT_SIZES = ("270m", "90m", "30m")  # show10 / show3 are off by default (L118, L129)
SESSIONS = ("Asia", "London", "NY AM", "NY PM")
LEVELS = ("D", "W", "M")
AMD_CYCLES = ("W", "M", "Q", "Y")

_NAN = math.nan
_WINDOW_START_S = 9000  # 02:30 NY
_WINDOW_END_S = 57600  # 16:00 NY
_SLOTS_PER_DAY_KEY = 1000  # above the 243 slots of the 3:20 cycle
_PHASES = "AMDX"
_LABELS: dict[str, tuple[str, ...]] = {
    "270m": ("London", "NY AM", "NY PM"),  # L451
    "90m": ("LO A", "LO M", "LO D", "AM A", "AM M", "AM D", "PM A", "PM M", "PM D"),  # L374
}
_FIXED_SESSIONS = {"London": (150, 420), "NY AM": (420, 690), "NY PM": (690, 960)}  # L946-948
# Levels: Pine runs one while chartTFMinutes < this (L1183-1185).
_LEVEL_BELOW_MIN = {"D": 1440, "W": 10080, "M": 43200}
# Higher-TF AMD: Pine runs one while timeframe.in_seconds() <= this (L862-865).
_AMD_MAX_TF_S = {"W": 3600, "M": 86400, "Q": 604800, "Y": 2592000}
_WEEK_PHASE = (0, 0, 1, 2, 2, -1, -1)  # by date.weekday(): Mon-Tue A, Wed M, Thu-Fri D (L868)
_CFD_DAY_SHIFT_S = 7 * 3600  # 17:00 NY + 7 h = 00:00 of the trading day's date (htf_levels)
_EPOCH_ORDINAL = date(1970, 1, 1).toordinal()


@dataclass(frozen=True)
class TmuConfig:
    sizes: tuple[str, ...] = DEFAULT_SIZES  # the cycles to run, from CYCLE_SIZES
    asia: tuple[int, int] = (19 * 60, 2 * 60 + 30)  # NY minutes of day, asiaStartH ... (L217-220)
    macro_zone: tuple[int, int] = (45, 15)  # minutes of the hour, mzStartM / mzEndM (L267-268)
    macro_zone_trading_hours: bool = True  # mzOnlyKills (L271)
    cycles_below_min: int = 60  # showCyclesBelowMin (L50, L319)
    sessions_below_min: int = 60  # hideSessionsAboveMin: sessions and macro zones (L57, L322)
    amd_tf_gate: bool = True  # useTFgate (L154)
    crypto: bool = False  # not a Pine input: D / W / M follow UTC days instead of 17:00 NY


@dataclass(frozen=True)
class Cycle:
    """One cycle size on one bar. Outside 02:30-16:00 NY: slot -1 and every value empty."""

    size: str
    slot: int
    phase: str  # A | M | D
    label: str  # Pine's box label: "LO A" (90m), "London" (270m), else the phase
    start_ts: int
    high: float  # running
    low: float
    eq: float
    pch: float  # the previous cycle's final high; NaN when there is none or it was partial
    pcl: float
    peq: float
    pch_taken_ts: int  # the first bar of this cycle above pch; -1: not yet
    pcl_taken_ts: int


@dataclass(frozen=True)
class SessionLevel:
    """The latest session of a name: the forming one while active, else the last one that ended."""

    name: str
    active: bool  # the bar is inside the session
    start_ts: int  # the session's first bar; -1 with the levels empty: none yet, or partial
    high: float
    high_ts: int  # the bar that printed the high
    low: float
    low_ts: int
    high_taken_ts: int  # the first bar after the session above its high; -1: not yet
    low_taken_ts: int
    high_untaken: bool  # the session has ended and its high still stands
    low_untaken: bool


@dataclass(frozen=True)
class PrevLevel:
    """The previous completed day / week / month, seen from a bar of the current one."""

    period: str  # D | W | M
    high: float  # NaN when there is none or it was partial
    high_ts: int
    low: float
    low_ts: int
    high_taken_ts: int  # the first bar of the current period above high; -1: not yet
    low_taken_ts: int
    high_untaken: bool
    low_untaken: bool


@dataclass(frozen=True)
class AmdPhase:
    cycle: str  # W | M | Q | Y
    phase: str  # A | M | D | X; "" with the values empty: no phase (a weekend for W)
    start_ts: int  # the phase's first bar
    high: float  # running
    low: float


@dataclass(frozen=True)
class TmuStep:
    ts: int
    cycles: dict[str, Cycle]  # only the sizes that run (TmuConfig.sizes and the TF gates)
    sessions: dict[str, SessionLevel]
    levels: dict[str, PrevLevel]
    amd: dict[str, AmdPhase]
    macro_zone: bool | None  # None: off on this timeframe


@dataclass(frozen=True)
class TmuFrames:
    """TmuEngine.step over every bar: row i of each frame is the step of bar i (the bars' index).
    The columns are the fields of Cycle, SessionLevel, PrevLevel and AmdPhase after the first."""

    cycles: dict[str, pd.DataFrame]
    sessions: dict[str, pd.DataFrame]
    levels: dict[str, pd.DataFrame]
    amd: dict[str, pd.DataFrame]
    macro_zone: pd.Series | None


def _columns(cls: type) -> list[str]:
    return [f.name for f in fields(cls)][1:]


def _pine_round(x: float) -> int:
    return math.floor(x + 0.5)


def _chart_minutes(tf_secs: int) -> int:
    return max(1, _pine_round(tf_secs / 60))  # chartTFMinutes (L318)


def _cycle_runs(size: str, tf_secs: int, below_min: int) -> bool:
    minutes = _chart_minutes(tf_secs)
    if minutes > below_min:  # showAnyCycles (L319)
        return False
    if size == "10m":
        return minutes <= 10  # L707
    if size == "3:20":
        return max(1, _pine_round(tf_secs)) <= 60  # L767-769
    return True


class _CycleTracker:
    __slots__ = ("high", "key", "labels", "low", "partial", "pch", "pch_taken", "pcl", "pcl_taken",
                 "seconds", "size", "slot", "start_ts")  # fmt: skip

    def __init__(self, size: str):
        self.size = size
        self.seconds = CYCLE_SECONDS[size]
        self.labels = _LABELS.get(size, ("A", "M", "D"))
        self.key = -1
        self.slot = -1
        self.partial = False
        self.start_ts = -1
        self.high = self.low = self.pch = self.pcl = _NAN
        self.pch_taken = self.pcl_taken = -1

    def update(self, day: int, sod: int, ts: int, high: float, low: float, first: bool) -> None:
        if not _WINDOW_START_S <= sod < _WINDOW_END_S:
            self.slot = -1
            return
        slot = (sod - _WINDOW_START_S) // self.seconds
        key = day * _SLOTS_PER_DAY_KEY + slot
        if key != self.key:
            if self.key >= 0:
                self.pch, self.pcl = (_NAN, _NAN) if self.partial else (self.high, self.low)
            slot_start = _WINDOW_START_S + slot * self.seconds
            self.key = key
            self.start_ts = ts - (sod - slot_start)
            self.partial = first and sod != slot_start
            self.high, self.low = high, low
            self.pch_taken = self.pcl_taken = -1
        else:
            self.high = max(self.high, high)
            self.low = min(self.low, low)
        self.slot = slot
        if self.pch_taken < 0 and high > self.pch:
            self.pch_taken = ts
        if self.pcl_taken < 0 and low < self.pcl:
            self.pcl_taken = ts

    def values(self) -> tuple:
        slot = self.slot
        if slot < 0:
            return (-1, "", "", -1, _NAN, _NAN, _NAN, _NAN, _NAN, _NAN, -1, -1)
        hi, lo, pch, pcl = self.high, self.low, self.pch, self.pcl
        label = self.labels[slot % len(self.labels)]
        return (slot, _PHASES[slot % 3], label, self.start_ts, hi, lo, (hi + lo) / 2,
                pch, pcl, (pch + pcl) / 2, self.pch_taken, self.pcl_taken)  # fmt: skip


class _SessionTracker:
    __slots__ = ("active", "end_s", "high", "high_taken", "high_ts", "key", "low", "low_taken",
                 "low_ts", "name", "partial", "start_s", "start_ts", "wraps")  # fmt: skip

    def __init__(self, name: str, start_min: int, end_min: int):
        self.name = name
        self.start_s, self.end_s = start_min * 60, end_min * 60
        self.wraps = start_min > end_min
        self.key = -1
        self.active = self.partial = False
        self.start_ts = self.high_ts = self.low_ts = self.high_taken = self.low_taken = -1
        self.high = self.low = _NAN

    def update(self, day: int, sod: int, ts: int, high: float, low: float, first: bool) -> None:
        if self.wraps:
            inside = sod >= self.start_s or sod < self.end_s  # inAsia (L900)
        else:
            inside = self.start_s <= sod < self.end_s
        self.active = inside
        if inside:
            key = day - 1 if self.wraps and sod < self.end_s else day
            if key != self.key:
                self.key, self.start_ts = key, ts
                self.partial = first and sod != self.start_s
                self.high, self.high_ts, self.low, self.low_ts = high, ts, low, ts
                self.high_taken = self.low_taken = -1
            else:
                if high > self.high:
                    self.high, self.high_ts = high, ts
                if low < self.low:
                    self.low, self.low_ts = low, ts
        elif self.key >= 0:
            if self.high_taken < 0 and high > self.high:
                self.high_taken = ts
            if self.low_taken < 0 and low < self.low:
                self.low_taken = ts

    def values(self) -> tuple:
        if self.key < 0 or self.partial:
            return (self.active, -1, _NAN, -1, _NAN, -1, -1, -1, False, False)
        ended = not self.active
        return (self.active, self.start_ts, self.high, self.high_ts, self.low, self.low_ts,
                self.high_taken, self.low_taken,
                ended and self.high_taken < 0, ended and self.low_taken < 0)  # fmt: skip


class _LevelTracker:
    __slots__ = ("cur", "high", "high_taken", "high_ts", "key", "low", "low_taken", "low_ts",
                 "oldest", "period")  # fmt: skip

    def __init__(self, period: str):
        self.period = period
        self.key = -1
        self.oldest = True
        self.cur: list = [_NAN, -1, _NAN, -1]  # the current period: high, high_ts, low, low_ts
        self.high = self.low = _NAN
        self.high_ts = self.low_ts = self.high_taken = self.low_taken = -1

    def update(self, key: int, ts: int, high: float, low: float) -> None:
        cur = self.cur
        if key != self.key:
            if self.key >= 0 and not self.oldest:
                self.high, self.high_ts, self.low, self.low_ts = cur
            self.oldest = self.key < 0
            self.key = key
            self.cur = [high, ts, low, ts]
            self.high_taken = self.low_taken = -1
        else:
            if high > cur[0]:
                cur[0], cur[1] = high, ts
            if low < cur[2]:
                cur[2], cur[3] = low, ts
        if self.high_taken < 0 and high > self.high:
            self.high_taken = ts
        if self.low_taken < 0 and low < self.low:
            self.low_taken = ts

    def values(self) -> tuple:
        listed = not math.isnan(self.high)
        return (self.high, self.high_ts, self.low, self.low_ts, self.high_taken, self.low_taken,
                listed and self.high_taken < 0, listed and self.low_taken < 0)  # fmt: skip


class _AmdTracker:
    __slots__ = ("cycle", "high", "idx", "key", "low", "start_ts")

    def __init__(self, cycle: str):
        self.cycle = cycle
        self.key: tuple = ()
        self.idx = -1
        self.start_ts = -1
        self.high = self.low = _NAN

    def update(self, local: datetime, ts: int, high: float, low: float) -> None:
        key, idx = _amd_phase(self.cycle, local)
        self.idx = idx
        if idx < 0:
            return
        if key != self.key:
            self.key, self.start_ts, self.high, self.low = key, ts, high, low
        else:
            self.high = max(self.high, high)
            self.low = min(self.low, low)

    def values(self) -> tuple:
        if self.idx < 0:
            return ("", -1, _NAN, _NAN)
        return (_PHASES[self.idx], self.start_ts, self.high, self.low)


def _amd_phase(cycle: str, local: datetime) -> tuple[tuple, int]:
    """The phase id and index (0-3 = A M D X, -1 = none) of a NY local time (L867-890)."""
    if cycle == "W":
        weekday = local.weekday()
        idx = _WEEK_PHASE[weekday]
        return (local.toordinal() - weekday, idx), idx
    if cycle == "M":
        idx = 0 if local.day <= 7 else 1 if local.day <= 14 else 2
        return (local.year, local.month, idx), idx
    quarter, month_in = divmod(local.month - 1, 3)
    if cycle == "Q":
        return (local.year, quarter, month_in), month_in
    return (local.year, quarter), quarter


def _period_date(ts: int, crypto: bool) -> date:
    if crypto:
        return date.fromordinal(_EPOCH_ORDINAL + ts // 86400)
    return datetime.fromtimestamp(ts + _CFD_DAY_SHIFT_S, tz=NY).date()


def _period_keys(ts: int, crypto: bool) -> dict[str, int]:
    day = _period_date(ts, crypto)
    ordinal = day.toordinal()
    return {"D": ordinal, "W": ordinal - day.weekday(), "M": day.year * 12 + day.month}


class TmuEngine:
    """The TMU state, advanced one closed bar at a time; bars must come in time order."""

    def __init__(self, tf_secs: int, config: TmuConfig = TmuConfig()):
        unknown = set(config.sizes) - set(CYCLE_SIZES)
        if unknown:
            raise ValueError(f"unknown cycle sizes {sorted(unknown)}, expected some of "
                             f"{list(CYCLE_SIZES)}")  # fmt: skip
        minutes = _chart_minutes(tf_secs)
        sessions_on = minutes <= config.sessions_below_min
        self._crypto = config.crypto
        self._first = True
        self._cycles = [_CycleTracker(size) for size in CYCLE_SIZES
                        if size in config.sizes
                        and _cycle_runs(size, tf_secs, config.cycles_below_min)]  # fmt: skip
        windows = {"Asia": config.asia, **_FIXED_SESSIONS}
        self._sessions = [_SessionTracker(n, *windows[n]) for n in SESSIONS] if sessions_on else []
        self._levels = [_LevelTracker(p) for p in LEVELS if minutes < _LEVEL_BELOW_MIN[p]]
        self._amd = [_AmdTracker(c) for c in AMD_CYCLES
                     if not config.amd_tf_gate or tf_secs <= _AMD_MAX_TF_S[c]]  # fmt: skip
        self._zone = config.macro_zone if sessions_on else None
        self._zone_trading_hours = config.macro_zone_trading_hours

    def step(self, ts: int, high: float, low: float) -> TmuStep:
        """Advance by the closed bar opening at ts; the step equals that bar's tmu_frames row."""
        zone = self._advance(ts, high, low)
        return TmuStep(
            ts,
            {t.size: Cycle(t.size, *t.values()) for t in self._cycles},
            {t.name: SessionLevel(t.name, *t.values()) for t in self._sessions},
            {t.period: PrevLevel(t.period, *t.values()) for t in self._levels},
            {t.cycle: AmdPhase(t.cycle, *t.values()) for t in self._amd},
            zone,
        )

    def _advance(self, ts: int, high: float, low: float) -> bool | None:
        local = datetime.fromtimestamp(ts, tz=NY)
        day = local.toordinal()
        sod = local.hour * 3600 + local.minute * 60 + local.second
        first, self._first = self._first, False
        for c in self._cycles:
            c.update(day, sod, ts, high, low, first)
        for s in self._sessions:
            s.update(day, sod, ts, high, low, first)
        if self._levels:
            keys = _period_keys(ts, self._crypto)
            for lv in self._levels:
                lv.update(keys[lv.period], ts, high, low)
        for a in self._amd:
            a.update(local, ts, high, low)
        if self._zone is None:
            return None
        return _in_macro_zone(local.minute, sod // 60, *self._zone, self._zone_trading_hours)


def _in_macro_zone(minute: int, mod: int, start: int, end: int, trading_hours: bool) -> bool:
    if start > end:
        inside = minute >= start or minute < end  # inMacroZone (L1592)
    else:
        inside = start <= minute < end
    return inside and (not trading_hours or 150 <= mod < 960)  # mzAllowed (L1595)


def tmu_frames(bars: pd.DataFrame, tf_secs: int, config: TmuConfig = TmuConfig()) -> TmuFrames:
    """The TMU values of every bar (ts, high, low; sorted by ts), each from bars <= it only."""
    engine = TmuEngine(tf_secs, config)
    trackers = (*engine._cycles, *engine._sessions, *engine._levels, *engine._amd)
    rows: dict[object, list[tuple]] = {tracker: [] for tracker in trackers}
    zone = []
    ts = bars["ts"].to_numpy(dtype=np.int64).tolist()
    highs = bars["high"].to_numpy(dtype=np.float64).tolist()
    lows = bars["low"].to_numpy(dtype=np.float64).tolist()
    for t, high, low in zip(ts, highs, lows):
        zone.append(engine._advance(t, high, low))
        for tracker, out in rows.items():
            out.append(tracker.values())

    def frame(tracker: object, cls: type) -> pd.DataFrame:
        return pd.DataFrame(rows[tracker], columns=_columns(cls), index=bars.index)

    macro = None
    if engine._zone is not None:
        macro = pd.Series(zone, index=bars.index, name="macro_zone", dtype=bool)
    return TmuFrames(
        {t.size: frame(t, Cycle) for t in engine._cycles},
        {t.name: frame(t, SessionLevel) for t in engine._sessions},
        {t.period: frame(t, PrevLevel) for t in engine._levels},
        {t.cycle: frame(t, AmdPhase) for t in engine._amd},
        macro,
    )
