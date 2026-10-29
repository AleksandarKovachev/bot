from collections.abc import Sequence
from dataclasses import dataclass, field

import pandas as pd

from po3bt.data.bars import resample
from po3bt.data.polymarket import WINDOW_S
from po3bt.settings import BacktestSettings
from po3bt.signals.combine import combine_dirs
from po3bt.signals.intrabar import IntrabarSource, MidReactionIntrabar, SmtIntrabar, TfReading
from po3bt.sim.forming import MINUTE_SECS, MinuteArrays


@dataclass(frozen=True)
class IntrabarDecision:
    minute: int
    dir: int
    fired: list[str]
    readings: dict[str, TfReading]
    reason: str
    # first_confluence only: B's fired timeframes and readings, while fired and readings are A's
    b_fired: list[str] = field(default_factory=list)
    b_readings: dict[str, TfReading] = field(default_factory=dict)


def max_minute_for(s: BacktestSettings) -> int:
    """The last minute k of a window at which the intrabar mode may still bet.

    s.max_minute, or half the window when it is None (5m: 2, 15m: 7, 1h: 30) so the move has
    time to play out, and never more than window_minutes - 1, so a bet always leaves part of
    the window to run.
    """
    window_minutes = WINDOW_S[s.duration] // MINUTE_SECS
    wanted = window_minutes // 2 if s.max_minute is None else s.max_minute
    return min(wanted, window_minutes - 1)


def mid_reaction_sources(s: BacktestSettings, candles: pd.DataFrame) -> list[IntrabarSource]:
    """One signal A reader per timeframe of s.tfs, over the sorted 1m candles of the run.

    The readers keep state across calls, so a run builds them once and reads them at
    increasing decision times, window after window.
    """
    minutes = MinuteArrays.from_frame(candles)
    return [
        MidReactionIntrabar(tf, resample(candles, tf), minutes, s.mid, s.po3, s.dr_width)
        for tf in s.tfs
    ]


def smt_sources(
    s: BacktestSettings, candles: pd.DataFrame, correlates: Sequence[pd.DataFrame]
) -> list[IntrabarSource]:
    """One signal B reader per timeframe of s.smt_tfs, over the sorted 1m candles of the run.

    correlates are the correlates' sorted 1m candles in CORRELATES slot order. Like
    mid_reaction_sources, the readers keep state, so a run builds them once.
    """
    minutes = MinuteArrays.from_frame(candles)
    corr_minutes = [MinuteArrays.from_frame(frame) for frame in correlates]
    return [
        SmtIntrabar(
            tf,
            resample(candles, tf),
            [resample(frame, tf) for frame in correlates],
            minutes,
            corr_minutes,
            s.smt,
        )
        for tf in s.smt_tfs
    ]


def first_signal(
    sources: Sequence[IntrabarSource], t0: int, max_minute: int, rule: str, n: int
) -> IntrabarDecision:
    """The first minute k in 1..max_minute of the window opening at t0 whose signal fires.

    At minute k every source is read at t0 + 60k, on the bar forming then, and the
    directions are combined by combine_dirs with rule and n (a source without data is
    missing). The first minute that gives a signal decides, with the readings of that
    minute; later minutes are not read. Without a signal the decision is minute 0, dir 0,
    and the reason is "conflict" if any minute conflicted, else "no_data" if every minute
    had no data, else "none".
    """
    _check_max_minute(max_minute)
    reasons = []
    for minute in range(1, max_minute + 1):
        direction, fired, reason, readings = _combined(sources, t0 + MINUTE_SECS * minute, rule, n)
        if reason == "signal":
            return IntrabarDecision(minute, direction, fired, readings, reason)
        reasons.append(reason)
    return _without_signal(reasons)


def first_confluence(
    a_sources: Sequence[IntrabarSource],
    b_sources: Sequence[IntrabarSource],
    t0: int,
    max_minute: int,
    a_rule: str,
    a_n: int,
    b_rule: str,
    b_n: int,
) -> IntrabarDecision:
    """The first minute k in 1..max_minute of the window opening at t0 where A and B agree.

    At minute k, A's sources are combined as first_signal does with a_rule and a_n, and B's
    with b_rule and b_n. The minute is a signal when both fire the same way: the decision has
    A's fired timeframes and readings in fired and readings and B's in b_fired and b_readings.
    A and B must agree at the same minute, so unlike mode 1's confluence_k a B that fired at
    an earlier minute does not count.

    A minute where A does not fire has A's reason; one where A fires is a "conflict" when B
    fired the other way and "none" otherwise, as confluence_decide reads them. B is read only
    at the minutes A fires. Without a signal the decision is minute 0, dir 0, and the reason
    comes from the minutes' reasons as in first_signal.
    """
    _check_max_minute(max_minute)
    reasons = []
    for minute in range(1, max_minute + 1):
        decision_ts = t0 + MINUTE_SECS * minute
        a_dir, a_fired, reason, a_readings = _combined(a_sources, decision_ts, a_rule, a_n)
        if reason == "signal":
            b_dir, b_fired, _, b_readings = _combined(b_sources, decision_ts, b_rule, b_n)
            if b_dir == a_dir:
                return IntrabarDecision(
                    minute, a_dir, a_fired, a_readings, reason, b_fired, b_readings
                )
            reason = "conflict" if b_dir == -a_dir else "none"
        reasons.append(reason)
    return _without_signal(reasons)


def _check_max_minute(max_minute: int) -> None:
    if max_minute < 1:
        raise ValueError(f"max_minute must be at least 1, got {max_minute}")


def _combined(
    sources: Sequence[IntrabarSource], decision_ts: int, rule: str, n: int
) -> tuple[int, list[str], str, dict[str, TfReading]]:
    # combine_dirs on the sources read at decision_ts, and the readings of those with data
    readings = {source.tf: source.at(decision_ts) for source in sources}
    dirs = {tf: None if reading is None else reading.dir for tf, reading in readings.items()}
    direction, fired, reason = combine_dirs(dirs, rule, n)
    present = {tf: reading for tf, reading in readings.items() if reading is not None}
    return direction, fired, reason, present


def _without_signal(reasons: list[str]) -> IntrabarDecision:
    if "conflict" in reasons:
        return IntrabarDecision(0, 0, [], {}, "conflict")
    every_minute_no_data = all(reason == "no_data" for reason in reasons)
    return IntrabarDecision(0, 0, [], {}, "no_data" if every_minute_no_data else "none")
