"""What the Streamlit page works out without Streamlit: the form as settings, tables and charts."""

import math
from dataclasses import dataclass, fields, replace
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import plotly.graph_objects as go

from po3bt.data.bars import TF_SECONDS, resample
from po3bt.data.coverage import COVERAGE_MIN, COVERAGE_MIN_TEXT, NO_CLOSED_WINDOW, floor_pct
from po3bt.data.polymarket import WINDOW_S
from po3bt.indicator.cycles import CYCLES, runs_on
from po3bt.indicator.po3 import DR_WIDTH, Band, auto_mult, bands_in, dr_low_for, po3_series
from po3bt.indicator.smt import CORRELATES
from po3bt.jobs import RUNNING, JobState
from po3bt.settings import BacktestSettings
from po3bt.signals.mid_reaction import MidReactionCfg
from po3bt.signals.smt_signal import SmtCfg
from po3bt.sim.backtest import SYMBOLS
from po3bt.sim.forming import MINUTE_SECS
from po3bt.sim.intrabar import max_minute_for
from po3bt.stats.metrics import equity_curve, split_summary
from po3bt.timeutil import DEFAULT_SESSIONS

ASSETS = tuple(SYMBOLS)
DURATIONS = tuple(WINDOW_S)
RULE_LABELS = {"any": "any", "all": "all", "atleast": "at least N"}
MODE_LABELS = {"after_close": "After close", "intrabar": "Intrabar"}
SIGNAL_LABELS = {
    "mid": "Mid reaction",
    "smt": "SMT",
    "confluence": "Confluence",
    "baseline": "Baseline",
}
BASELINE_LABELS = {
    "up": "Always Up",
    "down": "Always Down",
    "momentum": "Momentum",
    "mean_reversion": "Mean reversion",
    "drift": "Pre-start drift",
}
BASELINES_WITH_N = ("momentum", "mean_reversion")  # the kinds that look back n windows
SMT_STATE_LABELS = {
    "new": "New (line created this step)",
    "forming": "Forming (current window)",
    "carried": "Carried over (protected, still on chart)",
    "on_chart": "Any SMT on chart (forming or carried)",
}
KIND_OPTIONS = ("RHRL", "FCL", "EQ")
TOUCH_OPTIONS = ("mid", "band")
CLOSE_RULE_OPTIONS = ("beyond_mid", "outside_band", "inside_band", "any")
DIRECTION_OPTIONS = ("reversal", "continuation")
PO3_OPTIONS = ("Auto", 3, 9, 27, 81, 243, 729, 2187, 6561, 19683, 59049, 177147, 531441)
SESSION_OPTIONS = (*DEFAULT_SESSIONS, "none")
WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

STAKE_MIN = 1.0
PREMIUM_MAX = 0.2
PRICE_CAP_RANGE = (0.5, 0.99)
FORM_FROM_BASE = ("asset", "duration", "start_date", "end_date", "holdout_pct")
MID_FORM_KEYS = (
    "tfs", "rule", "rule_n", "kinds", "touch", "close_rule", "direction", "po3", "dr_width"
)  # fmt: skip
BASELINE_FORM_KEYS = ("baseline", "baseline_n")
SMT_FORM_KEYS = (
    "smt_tfs", "smt_rule", "smt_rule_n", "smt_cycles", "smt_state", "smt_min_corr", "smt_tol_pct"
)  # fmt: skip
TREND_LABELS = {"off": "Off", "with": "With the 1h trend", "against": "Against the 1h trend"}
VOL_LABELS = {"off": "Off", "low": "Low", "mid": "Mid", "high": "High"}
GATE_KEYS = ("trend_filter", "vol_filter")  # gates every signal has
A_GATE_KEYS = ("min_strength", "first_touch_only")  # gates of the signals that read A
A_SIGNALS = ("mid", "confluence")
WIDGETS_OF = {
    "mid": ("kinds", "touch", "close_rule", "direction"),
    "smt": ("smt_cycles", "smt_state", "smt_min_corr", "smt_tol_pct"),
}  # settings fields that several widgets set; any other field is its own widget
ALWAYS_SHOWN_KEYS = (
    "signal", "stake", "premium", "price_cap", "sessions", "hours", "weekdays", *GATE_KEYS
)  # fmt: skip

DEFAULT_RANGE_DAYS = 7
TRIED_WARN_ABOVE = 20
# a fill this many seconds after the decision is late; the Health check fill_delay and the
# fill note warn when more than this share of the bets is
LATE_FILL_S = 60
LATE_FILL_WARN_ABOVE = 0.2
LAST_QUOTE_NOTE = (
    "These prices predate the decision. Since the TWAP rule (5m from 2026-08-14, "
    "15m from 2026-08-07) and in intrabar mode they are not tradable."
)
FILL_LABELS = {
    "next_quote": "Next quote after the decision",
    "trades": "Real trades (Data API)",
    "last_quote": "Last quote before the decision (optimistic, invalid for TWAP and intrabar)",
}
FILL_NAMES = {"next_quote": "next quote", "trades": "real trades", "last_quote": "last quote"}

BREAKDOWN_TABS = (
    ("tfs", "Timeframes"),
    ("kind", "Level kind"),
    ("session", "Session"),
    ("hour", "Hour (NY)"),
    ("weekday", "Weekday (NY)"),
    ("regime", "Regime"),
    ("fee_regime", "Fee regime"),
    ("entry_bucket", "Entry price"),
    ("signal", "Signal"),
    ("smt_cycle", "SMT cycle"),
    ("month", "Month"),
)
OUTCOME_LABELS = (
    ("unresolved", "Unresolved market"),
    ("fee_unknown", "Fee schedule unknown"),
    ("no_signal", "No signal"),
    ("conflict", "Signals disagree"),
    ("no_data", "No candle data"),
    ("filtered", "Filtered out"),
    ("gated", "Gated by a signal filter"),
    ("no_price", "No quote in time (max wait)"),
    ("no_fill", "Not enough real trades in the fill window"),
    ("no_trades", "Real trades not synced"),
    ("above_cap", "Entry above price cap"),
    ("bets", "Bet placed"),
)
SHARE_COLUMN = "Share of windows (%)"
NO_SMT_CYCLE = "none"
NO_LEVEL_NOTE = "These bets carry no PO3 level (SMT bets have none)."
NO_BETS_NOTE = "No bets in this sample."
CONFLICT_NOTES = {
    "smt": (
        "With several cycles, bull and bear SMTs often stand at once; pick fewer cycles "
        'or raise Minimum correlates if most windows are "Signals disagree".'
    ),
    "confluence": "Signals disagree here mostly means A and B pointed opposite ways.",
}
SMT_LINE_COLUMNS = ("smt_x1", "smt_y1", "smt_x2", "smt_y2")
INDEPENDENT_HEADING = "First bet per SMT line only (independent)"
INDEPENDENT_TILES = ("n", "win rate", "break-even", "p-value")

BLUE = "#2a78d6"
ORANGE = "#eb6834"
VIOLET = "#6250d6"
GRAY = "#8a8985"
INK = "#52514e"
BAND_DASH = {"RHRL": "solid", "FCL": "dash", "EQ": "dot"}


@dataclass(frozen=True)
class Grid:
    po3: float
    dr_range: float
    dr_low: float
    signal_ts: int
    signal_close_ts: int
    bands: tuple[Band, ...]


# --- the form as settings -----------------------------------------------------------------


def utc_midnight(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())


def default_form(today: date) -> dict:
    base = BacktestSettings(asset="btc", duration="5m", start_ts=0, end_ts=0)
    return {
        "asset": base.asset,
        "duration": base.duration,
        "start_date": today - timedelta(days=DEFAULT_RANGE_DAYS),
        "end_date": today,
        "tfs": list(base.tfs),
        "rule": base.rule,
        "rule_n": base.rule_n,
        "kinds": [kind for kind in KIND_OPTIONS if kind in base.mid.kinds],
        "touch": base.mid.touch,
        "close_rule": base.mid.close_rule,
        "direction": base.mid.direction,
        "po3": base.po3,
        "dr_width": base.dr_width,
        "stake": base.stake,
        "premium": base.premium,
        "price_cap": base.price_cap,
        "sessions": [],
        "hours": [],
        "weekdays": [],
        "holdout_pct": round(base.holdout_frac * 100),
        "mode": base.mode,
        "max_minute": None,
        "signal": base.signal,
        "smt_tfs": list(base.smt_tfs),
        "smt_rule": base.smt_rule,
        "smt_rule_n": base.smt_rule_n,
        "smt_cycles": [cycle for cycle in CYCLES if cycle in base.smt.cycles],
        "smt_state": base.smt.state,
        "smt_min_corr": base.smt.min_corr,
        "smt_tol_pct": base.smt.tol_pct,
        "confluence_k": base.confluence_k,
        "baseline": base.baseline,
        "baseline_n": base.baseline_n,
        "fill": base.fill,
        "latency_s": base.latency_s,
        "max_wait_s": base.max_wait_s,
        "fill_window_s": base.fill_window_s,
        "trend_filter": base.trend_filter,
        "vol_filter": base.vol_filter,
        "min_strength": base.min_strength,
        "first_touch_only": base.first_touch_only,
    }


def settings_from_form(form: dict) -> BacktestSettings:
    """Turn the sidebar values into settings, normalised so equal choices hash equally.

    Timeframes (A's and B's) are ordered by length without duplicates, rule_n and smt_rule_n
    only count for "atleast", dr_width only for an Auto PO3, max_minute only for the intrabar
    mode (None there means the duration's default), max_wait_s only for the next_quote fill,
    fill_window_s only for the trades fill, confluence_k only after close, min_strength and
    first_touch_only only for the signals that read A (mid and confluence), and a
    filter that is empty or lists every value is no filter. The baseline signal is decided
    after close only, and its kind and n are kept only for it (n only for the kinds that look
    back). Raises ValueError for a form that
    cannot run.
    """
    start_ts = utc_midnight(form["start_date"])
    end_ts = utc_midnight(form["end_date"])
    if end_ts <= start_ts:
        raise ValueError("The end date must be after the start date.")

    duration = form["duration"]
    tfs = _timeframes(form["tfs"], duration)
    smt_tfs = _timeframes(form["smt_tfs"], duration, "SMT timeframe")
    signal = form["signal"]
    cycles = frozenset(form["smt_cycles"])
    if signal in ("smt", "confluence") and not cycles:
        raise ValueError("Pick at least one SMT cycle.")

    po3 = _po3(form["po3"])
    baseline = signal == "baseline"
    mode = "after_close" if baseline else form["mode"]
    kind = form["baseline"] if baseline else BacktestSettings.baseline
    fill = form["fill"]
    reads_a = signal in A_SIGNALS
    return BacktestSettings(
        asset=form["asset"],
        duration=duration,
        start_ts=start_ts,
        end_ts=end_ts,
        tfs=tfs,
        rule=form["rule"],
        rule_n=_rule_n(form["rule"], form["rule_n"], tfs, "timeframe"),
        mid=MidReactionCfg(
            kinds=frozenset(form["kinds"]),
            touch=form["touch"],
            close_rule=form["close_rule"],
            direction=form["direction"],
        ),
        po3=po3,
        dr_width=form["dr_width"] if po3 == "Auto" else "Auto",
        stake=float(form["stake"]),
        premium=float(form["premium"]),
        price_cap=float(form["price_cap"]),
        sessions=_subset(form["sessions"], SESSION_OPTIONS),
        hours=_subset(form["hours"], range(24)),
        weekdays=_subset(form["weekdays"], range(len(WEEKDAY_NAMES))),
        holdout_frac=form["holdout_pct"] / 100,
        mode=mode,
        max_minute=_max_minute(form["max_minute"], duration) if mode == "intrabar" else None,
        signal=signal,
        smt=SmtCfg(
            cycles=cycles,
            state=form["smt_state"],
            min_corr=int(form["smt_min_corr"]),
            tol_pct=float(form["smt_tol_pct"]),
        ),
        smt_tfs=smt_tfs,
        smt_rule=form["smt_rule"],
        smt_rule_n=_rule_n(form["smt_rule"], form["smt_rule_n"], smt_tfs, "SMT timeframe"),
        confluence_k=int(form["confluence_k"]) if mode == "after_close" else 0,
        baseline=kind,
        baseline_n=int(form["baseline_n"]) if baseline and kind in BASELINES_WITH_N else 1,
        fill=fill,
        latency_s=int(form["latency_s"]),
        max_wait_s=int(form["max_wait_s"]) if fill == "next_quote" else BacktestSettings.max_wait_s,
        fill_window_s=(
            int(form["fill_window_s"]) if fill == "trades" else BacktestSettings.fill_window_s
        ),
        trend_filter=form["trend_filter"],
        vol_filter=form["vol_filter"],
        min_strength=float(form["min_strength"]) if reads_a else BacktestSettings.min_strength,
        first_touch_only=(
            bool(form["first_touch_only"]) if reads_a else BacktestSettings.first_touch_only
        ),
    )


def shown_keys(form: dict) -> set[str]:
    """The form keys whose widgets the sidebar renders for these values; the rest are hidden."""
    signal, mode = form["signal"], form["mode"]
    keys = set(ALWAYS_SHOWN_KEYS)
    keys.add("fill")
    keys.add("latency_s")
    if form["fill"] == "next_quote":
        keys.add("max_wait_s")
    if form["fill"] == "trades":
        keys.add("fill_window_s")
    if signal == "baseline":
        keys.add("baseline")
        if form["baseline"] in BASELINES_WITH_N:
            keys.add("baseline_n")
    else:
        keys.add("mode")
        if mode == "intrabar":
            keys.add("max_minute")
    if signal in ("mid", "confluence"):
        keys |= set(MID_FORM_KEYS) - {"rule_n"}
        keys |= set(A_GATE_KEYS)
        if form["rule"] == "atleast":
            keys.add("rule_n")
    if signal in ("smt", "confluence"):
        keys |= set(SMT_FORM_KEYS) - {"smt_rule_n"}
        if form["smt_rule"] == "atleast":
            keys.add("smt_rule_n")
    if signal == "confluence" and mode == "after_close":
        keys.add("confluence_k")
    return keys


def widget_bounds(form: dict) -> dict[str, int]:
    """The upper bound of each number input whose bound depends on other widgets."""
    return {
        "max_minute": window_minutes(form["duration"]) - 1,
        "rule_n": max(len(form["tfs"]), 1),
        "smt_rule_n": max(len(form["smt_tfs"]), 1),
    }


def form_from_settings(s: BacktestSettings, base_form: dict) -> dict:
    """The sidebar values that make settings_from_form return s again.

    asset, duration, start_date, end_date and holdout_pct are the range and the market, which
    a preset does not hold: they come from base_form. Raises ValueError for settings the form
    cannot hold: a value outside the widget's options or bounds, or one that settings_from_form
    would change (a non-default value of a section the signal hides, a filter that lists
    every value). An intrabar max_minute of None is the duration's default.
    """
    _check_options(s, base_form["asset"])
    defaults = default_form(date(2000, 1, 1))
    max_minute = s.max_minute
    if s.mode == "intrabar" and max_minute is None:
        max_minute = default_max_minute(base_form["duration"])
        s = replace(s, max_minute=max_minute)
    form = {
        **defaults,
        **{key: base_form[key] for key in FORM_FROM_BASE},
        "tfs": list(s.tfs),
        "rule": s.rule,
        "rule_n": s.rule_n,
        "kinds": [kind for kind in KIND_OPTIONS if kind in s.mid.kinds],
        "touch": s.mid.touch,
        "close_rule": s.mid.close_rule,
        "direction": s.mid.direction,
        "po3": next(option for option in PO3_OPTIONS if option == s.po3),
        "dr_width": s.dr_width,
        "stake": s.stake,
        "premium": s.premium,
        "price_cap": s.price_cap,
        "sessions": [name for name in SESSION_OPTIONS if name in (s.sessions or ())],
        "hours": sorted(s.hours or ()),
        "weekdays": sorted(s.weekdays or ()),
        "mode": s.mode,
        "max_minute": max_minute,
        "signal": s.signal,
        "smt_tfs": list(s.smt_tfs),
        "smt_rule": s.smt_rule,
        "smt_rule_n": s.smt_rule_n,
        "smt_cycles": [cycle for cycle in CYCLES if cycle in s.smt.cycles],
        "smt_state": s.smt.state,
        "smt_min_corr": s.smt.min_corr,
        "smt_tol_pct": s.smt.tol_pct,
        "confluence_k": s.confluence_k,
        "baseline": s.baseline,
        "baseline_n": s.baseline_n,
        "fill": s.fill,
        "latency_s": s.latency_s,
        "max_wait_s": s.max_wait_s,
        "fill_window_s": s.fill_window_s,
        "trend_filter": s.trend_filter,
        "vol_filter": s.vol_filter,
        "min_strength": s.min_strength,
        "first_touch_only": s.first_touch_only,
    }
    shown = shown_keys(form)
    for key in defaults:
        if key not in shown and key not in FORM_FROM_BASE:
            form[key] = defaults[key]  # a hidden widget reads as its default
    probe = settings_from_form(
        {**form, "start_date": date(2000, 1, 1), "end_date": date(2000, 1, 2)}
    )
    expected = replace(
        s,
        asset=probe.asset,
        duration=probe.duration,
        start_ts=probe.start_ts,
        end_ts=probe.end_ts,
        holdout_frac=probe.holdout_frac,
    )
    if probe != expected:
        changed = [
            name for name in vars(expected) if getattr(probe, name) != getattr(expected, name)
        ]
        raise ValueError(_unholdable_message(changed, shown))
    return form


def _unholdable_message(changed: list[str], shown: set[str]) -> str:
    message = f"the sidebar cannot hold these settings as they are, differing in: {changed}"
    hidden = [name for name in changed if not set(WIDGETS_OF.get(name, (name,))) <= shown]
    if hidden:
        message += f"; a section the signal hides always reads as its defaults: {hidden}"
    return message


def _check_options(s: BacktestSettings, asset: str) -> None:
    choices = {
        "rule": (s.rule, RULE_LABELS),
        "touch": (s.mid.touch, TOUCH_OPTIONS),
        "close_rule": (s.mid.close_rule, CLOSE_RULE_OPTIONS),
        "direction": (s.mid.direction, DIRECTION_OPTIONS),
        "po3": (s.po3, PO3_OPTIONS),
        "dr_width": (s.dr_width, DR_WIDTH),
        "signal": (s.signal, SIGNAL_LABELS),
        "mode": (s.mode, MODE_LABELS),
        "smt_rule": (s.smt_rule, RULE_LABELS),
        "smt_state": (s.smt.state, SMT_STATE_LABELS),
        "baseline": (s.baseline, BASELINE_LABELS),
        "fill": (s.fill, FILL_LABELS),
        "trend_filter": (s.trend_filter, TREND_LABELS),
        "vol_filter": (s.vol_filter, VOL_LABELS),
    }
    for name, (value, options) in choices.items():
        if value not in options:
            raise ValueError(f"{name} {value!r} is not one of {list(options)}")
    lists = {
        "kinds": (s.mid.kinds, KIND_OPTIONS),
        "smt_cycles": (s.smt.cycles, CYCLES),
        "sessions": (s.sessions or (), SESSION_OPTIONS),
        "hours": (s.hours or (), range(24)),
        "weekdays": (s.weekdays or (), range(len(WEEKDAY_NAMES))),
    }
    for name, (values, options) in lists.items():
        unknown = sorted(value for value in values if value not in options)
        if unknown:
            raise ValueError(f"{name} {unknown} are not among {list(options)}")
    bounds = (
        ("stake", s.stake, STAKE_MIN, None),
        ("premium", s.premium, 0.0, PREMIUM_MAX),
        ("price_cap", s.price_cap, *PRICE_CAP_RANGE),
        ("smt_min_corr", s.smt.min_corr, 1, len(CORRELATES[asset])),
        ("smt_tol_pct", s.smt.tol_pct, 0.0, None),
    )
    for name, value, low, high in bounds:
        if value < low or (high is not None and value > high):
            raise ValueError(f"{name} {value} is outside the sidebar's range")


def window_minutes(duration: str) -> int:
    return WINDOW_S[duration] // MINUTE_SECS


def default_max_minute(duration: str) -> int:
    return max_minute_for(BacktestSettings(asset="btc", duration=duration, start_ts=0, end_ts=0))


def available_tfs(duration: str) -> list[str]:
    return [tf for tf, secs in TF_SECONDS.items() if secs <= WINDOW_S[duration]]


def smt_cycles_note(cycles: frozenset[str], tfs: tuple[str, ...]) -> str | None:
    idle = [
        cycle
        for cycle in CYCLES
        if cycle in cycles and not any(runs_on(cycle, TF_SECONDS[tf]) for tf in tfs)
    ]
    if not idle:
        return None
    return f"Cycles that run on none of the selected timeframes and never fire: {', '.join(idle)}."


_DEFAULTS = {field.name: field.default for field in fields(BacktestSettings)}


def holdout_from(s: BacktestSettings) -> float:
    return s.start_ts + (1 - s.holdout_frac) * (s.end_ts - s.start_ts)


def describe_settings(s: BacktestSettings) -> str:
    decided = "after close"
    if s.mode == "intrabar":
        decided = f"intrabar, up to minute {max_minute_for(s)}"
    parts = [
        f"{s.asset.upper()} {s.duration}, {_utc_text(s.start_ts)} to {_utc_text(s.end_ts)} UTC",
        f"decided {decided}",
        f"signal: {SIGNAL_LABELS[s.signal]}",
        *(_mid_parts(s) if s.signal in ("mid", "confluence") else []),
        *(_smt_parts(s) if s.signal in ("smt", "confluence") else []),
        *([_baseline_part(s)] if s.signal == "baseline" else []),
        f"stake ${s.stake:g}, premium {s.premium:g}, price cap {s.price_cap:g}",
        f"holdout {s.holdout_frac * 100:g}%",
        _fill_part(s),
    ]
    filters = []
    if s.sessions is not None:
        filters.append("sessions " + ", ".join(sorted(s.sessions)))
    if s.hours is not None:
        filters.append("hours " + ", ".join(str(hour) for hour in sorted(s.hours)))
    if s.weekdays is not None:
        filters.append("weekdays " + ", ".join(WEEKDAY_NAMES[day] for day in sorted(s.weekdays)))
    if filters:
        parts.append("filters: " + ", ".join(filters))
    gates = _gate_parts(s)
    if gates:
        parts.append("gates: " + ", ".join(gates))
    return " | ".join(parts)


def _fill_part(s: BacktestSettings) -> str:
    text = f"fill: {FILL_NAMES[s.fill]}, latency {s.latency_s} s"
    if s.max_wait_s != _DEFAULTS["max_wait_s"]:
        text += f", max wait {s.max_wait_s} s"
    if s.fill_window_s != _DEFAULTS["fill_window_s"]:
        text += f", fill window {s.fill_window_s} s"
    return text


def _gate_parts(s: BacktestSettings) -> list[str]:
    gates = []
    if s.trend_filter != "off":
        gates.append(f"trend {s.trend_filter}")
    if s.vol_filter != "off":
        gates.append(f"volatility {s.vol_filter}")
    if s.min_strength > 0:
        gates.append(f"min strength {s.min_strength:g}")
    if s.first_touch_only:
        gates.append("first touch only")
    return gates


def _mid_parts(s: BacktestSettings) -> list[str]:
    rule = f"at least {s.rule_n}" if s.rule == "atleast" else s.rule
    kinds = "+".join(kind for kind in KIND_OPTIONS if kind in s.mid.kinds) or "no levels"
    po3 = f"PO3 {s.po3}" + (f" (DR width {s.dr_width})" if s.po3 == "Auto" else "")
    return [
        f"timeframes {'+'.join(s.tfs)} ({rule})",
        f"{s.mid.direction} on {s.mid.touch} touch, close {s.mid.close_rule}, levels {kinds}",
        po3,
    ]


def _baseline_part(s: BacktestSettings) -> str:
    text = f"Baseline: {BASELINE_LABELS[s.baseline]}"
    return f"{text} (n={s.baseline_n})" if s.baseline in BASELINES_WITH_N else text


def _smt_parts(s: BacktestSettings) -> list[str]:
    rule = f"at least {s.smt_rule_n}" if s.smt_rule == "atleast" else s.smt_rule
    cycles = "+".join(cycle for cycle in CYCLES if cycle in s.smt.cycles) or "no cycles"
    state = SMT_STATE_LABELS[s.smt.state]
    parts = [
        f"SMT timeframes {'+'.join(s.smt_tfs)} ({rule})",
        f"SMT cycles {cycles}, state {state[0].lower()}{state[1:]}, "
        f"min correlates {s.smt.min_corr}, tolerance {s.smt.tol_pct:g}%",
    ]
    if s.signal == "confluence" and s.mode == "intrabar":
        parts.append("A and B at the same minute")  # confluence_k is after close only
    elif s.signal == "confluence":
        k = s.confluence_k
        parts.append(f"SMT up to {k} windows earlier" if k else "SMT in the same window")
    return parts


def _timeframes(chosen: list[str], duration: str, name: str = "timeframe") -> tuple[str, ...]:
    if not chosen:
        raise ValueError(f"Pick at least one {name}.")
    for tf in chosen:
        if tf not in TF_SECONDS:
            raise ValueError(f"unsupported {name} {tf!r}, expected one of {list(TF_SECONDS)}")
        if TF_SECONDS[tf] > WINDOW_S[duration]:
            raise ValueError(
                f"{name[0].upper()}{name[1:]} {tf} is longer than the {duration} market window."
            )
    return tuple(sorted(set(chosen), key=TF_SECONDS.__getitem__))


def _rule_n(rule: str, n: int, tfs: tuple[str, ...], name: str) -> int:
    if rule != "atleast":
        return 1
    if n > len(tfs):
        raise ValueError(f"N cannot exceed the number of selected {name}s.")
    return int(n)


def _max_minute(chosen: int | None, duration: str) -> int:
    if chosen is None:
        return default_max_minute(duration)
    last = window_minutes(duration) - 1
    if not 1 <= chosen <= last:
        raise ValueError(
            f"The decision minute must be between 1 and {last} for a {duration} market."
        )
    return int(chosen)


def _po3(value: str | int | float) -> str | int | float:
    if value == "Auto":
        return "Auto"
    number = float(value)
    return int(number) if number.is_integer() else number


def _subset(chosen, universe) -> frozenset | None:
    members = frozenset(chosen)
    return None if not members or members == frozenset(universe) else members


def _utc_text(ts: int) -> str:
    moment = datetime.fromtimestamp(ts, tz=timezone.utc)
    return moment.strftime("%Y-%m-%d" if ts % 86400 == 0 else "%Y-%m-%d %H:%M")


# --- formatting and tables ----------------------------------------------------------------


def fmt_pct(fraction: float) -> str:
    return "n/a" if math.isnan(fraction) else f"{fraction * 100:.1f}%"


def fmt_money(amount: float) -> str:
    if math.isnan(amount):
        return "n/a"
    rounded = round(amount, 2) + 0.0
    return f"-${-rounded:,.2f}" if rounded < 0 else f"${rounded:,.2f}"


def fmt_p(p_value: float) -> str:
    if math.isnan(p_value):
        return "n/a"
    return "<0.001" if p_value < 0.001 else f"{p_value:.3f}"


def summary_tiles(summary: dict) -> list[tuple[str, str]]:
    return [
        ("n", str(summary["n"])),
        ("win rate", fmt_pct(summary["win_rate"])),
        ("break-even", fmt_pct(summary["break_even"])),
        ("p-value", fmt_p(summary["p_value"])),
        ("p (day bootstrap)", fmt_p(summary["p_boot"])),
        ("PnL", fmt_money(summary["pnl"])),
        ("ROI", fmt_pct(summary["roi"])),
        ("max DD", fmt_money(summary["max_drawdown"])),
    ]


def summary_note(summary: dict) -> str:
    n = summary["n"]
    if n == 0:
        return "No bets in this period."
    wins = summary["wins"]
    return (
        f"{wins} {'win' if wins == 1 else 'wins'} of {n} {'bet' if n == 1 else 'bets'}, "
        f"95% CI {fmt_pct(summary['ci_low'])} to {fmt_pct(summary['ci_high'])}, "
        f"longest losing streak {summary['longest_losing_streak']}, "
        f"average entry {summary['avg_entry']:.3f}"
    )


def fill_note(bets: pd.DataFrame, fill: str) -> str | None:
    if fill == "last_quote":
        return LAST_QUOTE_NOTE
    if bets.empty:
        return None
    share = float((bets["entry_delay_s"] > LATE_FILL_S).mean())
    if share > LATE_FILL_WARN_ABOVE:
        return (
            f"{fmt_pct(share)} of bets were filled more than {LATE_FILL_S} s after the "
            "decision; their prices include later moves (conservative)."
        )
    return None


def overlap_note(overlap: int) -> str | None:
    if overlap == 1:
        return (
            "1 bet comes from an SMT that already triggered a bet; "
            "it is not independent, so the p-value overstates certainty"
        )
    if overlap > 1:
        return (
            f"{overlap} bets come from an SMT that already triggered a bet; "
            "they are not independent, so the p-value overstates certainty"
        )
    return None


def independent_split(bets: pd.DataFrame, counts: dict[str, int]) -> dict[str, dict] | None:
    """split_summary of the first bet of every SMT line, None when no bet is an overlap.

    Those are the bets not flagged overlap, which are independent of each other. A bet's
    flag depends only on the bets before it, so keeping them adds no lookahead.
    """
    if counts["overlap"] == 0:
        return None
    return split_summary(bets[~bets["overlap"].astype(bool)])


def independent_tiles(summary: dict) -> list[tuple[str, str]]:
    return [tile for tile in summary_tiles(summary) if tile[0] in INDEPENDENT_TILES]


def conflict_note(counts: dict[str, int], signal: str) -> str | None:
    if counts["conflict"] > 0:
        return CONFLICT_NOTES.get(signal)
    return None


def empty_breakdown_note(sample: pd.DataFrame, by: str) -> str:
    if len(sample) and by in sample and sample[by].isna().all():
        return NO_LEVEL_NOTE  # groupby drops the null keys of bets that have no level
    return NO_BETS_NOTE


def coverage_block_message(share: float) -> str | None:
    if math.isnan(share):
        return NO_CLOSED_WINDOW
    if share >= COVERAGE_MIN:
        return None
    return (
        f"Only {floor_pct(share)} of the range's windows are synced "
        f"(minimum {COVERAGE_MIN_TEXT}). Press Sync data, or tick 'Run anyway on partial data'."
    )


def coverage_view(months: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Month": months["month"],
            "Expected": months["expected"],
            "Stored": months["stored"],
            "Share (%)": months["share"] * 100,
        }
    )


def coverage(counts: dict[str, int]) -> float:
    expected = counts["expected"]
    return counts["windows"] / expected if expected else math.nan


def skip_table(counts: dict[str, int]) -> pd.DataFrame:
    windows = counts["windows"]
    return pd.DataFrame(
        {
            "Outcome": [label for _, label in OUTCOME_LABELS],
            "Windows": [counts[key] for key, _ in OUTCOME_LABELS],
            SHARE_COLUMN: [
                counts[key] / windows * 100 if windows else math.nan for key, _ in OUTCOME_LABELS
            ],
        }
    )


def proxy_view(proxy: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Regime": proxy["regime"],
            "Resolved windows": proxy["n"],
            "Binance disagrees": proxy["disagree"],
            "Disagreement (%)": proxy["rate"] * 100,
        }
    )


def breakdown_view(table: pd.DataFrame, by: str) -> pd.DataFrame:
    label = dict(BREAKDOWN_TABS)[by]
    keys = table[by]
    if by == "weekday":
        keys = keys.map(lambda day: WEEKDAY_NAMES[int(day)])
    if by == "smt_cycle":
        keys = keys.map(lambda cycle: cycle or NO_SMT_CYCLE)
    return pd.DataFrame(
        {
            label: keys,
            "n": table["n"],
            "wins": table["wins"],
            "win rate (%)": table["win_rate"] * 100,
            "break-even (%)": table["break_even"] * 100,
            "p-value": table["p_value"],
            "PnL": table["pnl"],
            "ROI (%)": table["roi"] * 100,
            "max DD": table["max_drawdown"],
        }
    )


def in_sample_bets(bets: pd.DataFrame) -> pd.DataFrame:
    """The bets before the holdout; all of them when the frame has no holdout column."""
    if "holdout" not in bets:
        return bets
    return bets[~bets["holdout"].astype(bool)]


def accuracy_tiles(values: dict) -> list[tuple[str, str]]:
    """Label and text of the accuracy tiles: the hit rate against 0.5 and against the price."""
    low, high = values["excess_ci_low"], values["excess_ci_high"]
    return [
        ("n", str(values["n"])),
        ("hit rate", fmt_pct(values["hit_rate"])),
        ("p vs 0.5", fmt_p(values["p_vs_half"])),
        ("excess over price", _fmt_pp(values["excess"])),
        ("excess 95% CI", f"{_fmt_pp(low)} to {_fmt_pp(high)}"),
    ]


def _fmt_pp(fraction: float) -> str:
    return "n/a" if math.isnan(fraction) else f"{fraction * 100:+.1f} pp"


def conditions_view(table: pd.DataFrame) -> pd.DataFrame:
    """The condition table for display: groups as text, flagged rows first (then by q)."""
    ordered = table.assign(_rank=table["q"].fillna(float("inf"))).sort_values(
        ["flagged", "_rank"], ascending=[False, True], kind="stable"
    )
    return pd.DataFrame(
        {
            "Condition": ordered["condition"].astype(str),
            "Group": ordered["group"].map(str),
            "n": ordered["n"],
            "Hit rate (%)": ordered["hit_rate"] * 100,
            "Excess (pp)": ordered["excess"] * 100,
            "p vs rest": ordered["p_vs_rest"],
            "q": ordered["q"],
            "Stands out": ordered["flagged"].map({True: "yes", False: ""}),
        }
    ).reset_index(drop=True)


def horizon_view(table: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "k (1 = the bet's own window)": table["k"],
            "n": table["n"],
            "Hit rate (%)": table["hit_rate"] * 100,
        }
    )


def ordered_trades(bets: pd.DataFrame) -> pd.DataFrame:
    return bets.sort_values("start_ts", kind="stable").reset_index(drop=True)


def trade_labels(ordered: pd.DataFrame) -> list[str]:
    return [
        f"{_utc_text(row.start_ts)}Z | {_side(row.dir)} | {row.tfs} | "
        f"entry {row.entry:.3f} | {'Win' if row.won else 'Loss'}"
        for row in ordered.itertuples()
    ]


def trades_view(ordered: pd.DataFrame) -> pd.DataFrame:
    view = pd.DataFrame(
        {
            "Start (UTC)": _utc_times(ordered, "%Y-%m-%d %H:%M"),
            "Minute": ordered["minute"],
            "Side": ordered["dir"].map(_side),
            "Timeframes": ordered["tfs"],
            "Level": ordered["kind"],
            "Mid": ordered["mid"],
            "Entry": ordered["entry"],
            "Fill delay (s)": ordered["entry_delay_s"],
            "Fee/share": ordered["fee_ps"],
            "Result": ordered["won"].map({True: "Win", False: "Loss"}),
            "PnL": ordered["pnl"],
            "Session": ordered["session"],
            "Hour (NY)": ordered["hour"],
            "Weekday (NY)": ordered["weekday"].map(lambda day: WEEKDAY_NAMES[day]),
            "Regime": ordered["regime"],
            "Fee regime": ordered["fee_regime"],
            "Sample": ordered["holdout"].map({True: "Holdout", False: "In-sample"}),
            "Market": ordered["slug"],
        }
    )
    if (ordered["signal"] != "mid").any():
        after_mid = view.columns.get_loc("Mid") + 1
        view.insert(after_mid, "SMT cycles", ordered["cycles"])
        view.insert(after_mid + 1, "Overlap", ordered["overlap"].map({True: "yes", False: ""}))
    if set(ordered["signal"]) == {"smt"}:
        view = view.drop(columns=["Level", "Mid"])  # SMT bets carry no PO3 level
    return view


def trades_csv(ordered: pd.DataFrame) -> bytes:
    exported = ordered.copy()
    exported.insert(0, "start_utc", _utc_times(ordered, "%Y-%m-%dT%H:%M:%SZ"))
    return exported.to_csv(index=False).encode("utf-8")


def _side(direction: int) -> str:
    return "Up" if direction == 1 else "Down"


def _utc_times(bets: pd.DataFrame, pattern: str) -> pd.Series:
    return pd.to_datetime(bets["start_ts"], unit="s").dt.strftime(pattern)


# --- the grid in force at a trade ---------------------------------------------------------


def drilldown_timeframes(bet: pd.Series, s: BacktestSettings) -> tuple[list[str], str]:
    """The timeframes whose grid a trade can be drawn on, and the one to start with.

    The grid is A's (s.tfs) for the mid and confluence signals and B's (s.smt_tfs) for smt. It
    starts on the largest timeframe that fired on that side, read off the bet's tfs text, which
    is "1m+5m" or, for confluence, "A:1m+5m|B:5m" (the side before the bar is A's). A baseline
    bet (tfs "baseline:up") fired none, so it starts on the largest offered.
    """
    offered = s.smt_tfs if s.signal == "smt" else s.tfs
    fired = bet["tfs"].split("|")[0].removeprefix("A:").split("+")[-1]
    return list(offered), fired if fired in offered else offered[-1]  # a baseline bet fires none


def smt_line_of(bet: pd.Series) -> tuple[float, float, float, float] | None:
    x1, y1, x2, y2 = (float(bet[column]) for column in SMT_LINE_COLUMNS)
    if math.isnan(x1 + y1 + x2 + y2):
        return None
    return x1, y1, x2, y2


def grid_at(
    candles: pd.DataFrame,
    tf: str,
    decision_ts: int,
    s: BacktestSettings,
    view_low: float,
    view_high: float,
    forming: bool = False,
) -> Grid | None:
    """The PO3 grid the signal bar of a decision was judged on, as the backtest read it.

    The signal bar reacts to the grid of the bar before it (its PO3 and close), so this is the
    grid to draw under the decision. It is the bar that closed last at or before decision_ts,
    or with forming=True (an intrabar decision) the bar still forming then. candles are sorted
    1m candles that start early enough for the ATR to settle. Only the bands that touch
    [view_low, view_high] are returned. None when fewer than two such bars exist.
    """
    bars = resample(candles[candles["ts"] < decision_ts], tf)
    upto_signal = bars if forming else bars[bars["close_ts"] <= decision_ts]
    upto_signal = upto_signal.reset_index(drop=True)
    if len(upto_signal) < 2:
        return None

    po3 = float(po3_series(upto_signal, TF_SECONDS[tf], s.po3, s.dr_width).iloc[-2])
    previous_close = float(upto_signal["close"].iloc[-2])
    mult = auto_mult(previous_close)
    dr_range = po3 / mult
    dr_low = dr_low_for(previous_close, po3, mult)
    bands = tuple(
        band
        for band in bands_in(view_low, view_high, dr_low, dr_range)
        if band.hi >= view_low and band.lo <= view_high
    )
    signal = upto_signal.iloc[-1]
    return Grid(po3, dr_range, dr_low, int(signal["ts"]), int(signal["close_ts"]), bands)


# --- figures ------------------------------------------------------------------------------


def equity_figure(bets: pd.DataFrame, s: BacktestSettings) -> go.Figure:
    curve = equity_curve(bets)
    figure = go.Figure(
        go.Scatter(
            x=pd.to_datetime(curve.index, unit="s"),
            y=curve.to_numpy(),
            mode="lines",
            line={"color": BLUE, "width": 2, "shape": "hv"},
            hovertemplate="%{x|%Y-%m-%d %H:%M} UTC<br>%{y:$,.2f}<extra></extra>",
        )
    )
    figure.add_hline(y=0, line_width=1, line_color=GRAY, opacity=0.6)
    boundary = _utc(holdout_from(s))
    _vertical_line(figure, boundary, GRAY, "dash")
    figure.add_annotation(
        x=boundary, xref="x", y=1, yref="paper", text="Holdout starts",
        showarrow=False, xanchor="left", yanchor="bottom", font={"size": 11, "color": INK},
    )  # fmt: skip
    figure.update_layout(
        showlegend=False,
        height=320,
        margin={"l": 10, "r": 10, "t": 30, "b": 10},
        xaxis={"range": [_utc(s.start_ts), _utc(s.end_ts)]},
        yaxis={"title": "Cumulative PnL ($)", "zeroline": False},
    )
    return figure


def trade_figure(
    bet: pd.Series, candles: pd.DataFrame, grid: Grid | None, tf: str, duration: str
) -> go.Figure:
    """1m candles around one trade with the grid's bands and the decision and entry markers.

    The entry price is a Polymarket probability, so it is written next to a marker placed at
    the Binance price known at the decision rather than plotted on the price axis. A bet decided
    inside its window (minute above 0) also gets a line at the window start. A bet with an SMT
    behind it gets the SMT line, drawn from smt_x1..smt_y2 and clipped to the candles' span.
    """
    t0 = int(bet["start_ts"])
    decision_ts = int(bet["decision_ts"])
    minute = int(bet["minute"])
    decision = _utc(decision_ts)
    figure = go.Figure(
        go.Candlestick(
            x=pd.to_datetime(candles["ts"], unit="s"),
            open=candles["open"],
            high=candles["high"],
            low=candles["low"],
            close=candles["close"],
            increasing={"line": {"color": BLUE, "width": 1}},
            decreasing={"line": {"color": ORANGE, "width": 1}},
            name="Binance 1m",
            showlegend=False,
        )
    )
    low, high = float(candles["low"].min()), float(candles["high"].max())
    pad = (high - low) * 0.08 or abs(high) * 0.001

    if grid is not None:
        for band in grid.bands:
            _band(figure, band, highlighted=_is_touched(bet, band))
        figure.add_shape(
            type="rect", xref="x", yref="paper", x0=_utc(grid.signal_ts),
            x1=_utc(grid.signal_close_ts), y0=0, y1=1, fillcolor=VIOLET, opacity=0.1,
            line_width=0, layer="below",
        )  # fmt: skip
        figure.add_annotation(
            x=_utc(grid.signal_ts), xref="x", y=0, yref="paper", text=f"{tf} signal bar",
            showarrow=False, xanchor="left", yanchor="bottom", font={"size": 11, "color": INK},
        )  # fmt: skip

    xaxis = {"rangeslider": {"visible": False}}
    smt_line = smt_line_of(bet)
    if smt_line is not None:
        _smt_line(figure, smt_line, bet["cycles"].split("+")[-1])
        # a line from days back would otherwise stretch the axis and squash the candles
        xaxis["range"] = [_utc(candles["ts"].min()), _utc(candles["ts"].max())]

    if minute > 0:
        _vertical_line(figure, _utc(t0), GRAY, "dot")
        figure.add_annotation(
            x=_utc(t0), xref="x", y=0, yref="paper", text="window start", showarrow=False,
            xanchor="right", yanchor="bottom", font={"size": 11, "color": INK},
        )  # fmt: skip
    _vertical_line(figure, decision, INK, "dash")
    figure.add_annotation(
        x=decision, xref="x", y=1, yref="paper",
        text=f"decision, minute {minute}" if minute > 0 else "decision", showarrow=False,
        xanchor="right", yanchor="bottom", font={"size": 11, "color": INK},
    )  # fmt: skip
    window_end = _utc(t0 + WINDOW_S[duration])
    _vertical_line(figure, window_end, GRAY, "dot")
    figure.add_annotation(
        x=window_end, xref="x", y=1, yref="paper", text="window end", showarrow=False,
        xanchor="left", yanchor="bottom", font={"size": 11, "color": INK},
    )  # fmt: skip

    side = _side(int(bet["dir"]))
    won = bool(bet["won"])
    figure.add_trace(
        go.Scatter(
            x=[decision],
            y=[_price_at(candles, decision_ts)],
            mode="markers+text",
            text=[f"{side} @ {bet['entry']:.3f}"],
            textposition="middle right",
            marker={
                "symbol": "triangle-up" if side == "Up" else "triangle-down",
                "size": 13,
                "color": BLUE if side == "Up" else ORANGE,
                "line": {"color": "white", "width": 2},
            },
            hovertemplate=(
                f"{side} at {bet['entry']:.3f}, fee {bet['fee_ps']:.4f} per share<br>"
                f"{'Win' if won else 'Loss'}, PnL {fmt_money(float(bet['pnl']))}<extra></extra>"
            ),
            showlegend=False,
        )
    )
    figure.update_layout(
        height=520,
        margin={"l": 10, "r": 90, "t": 30, "b": 10},
        xaxis=xaxis,
        yaxis={"title": "Price (USDT)", "range": [low - pad, high + pad]},
    )
    return figure


def _utc(ts: float) -> pd.Timestamp:
    return pd.Timestamp(ts, unit="s")


def _vertical_line(figure: go.Figure, at: pd.Timestamp, color: str, dash: str) -> None:
    figure.add_shape(
        type="line", xref="x", yref="paper", x0=at, x1=at, y0=0, y1=1,
        line={"color": color, "width": 1, "dash": dash},
    )  # fmt: skip


def _smt_line(figure: go.Figure, line: tuple[float, float, float, float], cycle: str) -> None:
    x1, y1, x2, y2 = line
    figure.add_shape(
        type="line", xref="x", yref="y", x0=_utc(x1), y0=y1, x1=_utc(x2), y1=y2,
        line={"color": VIOLET, "width": 2},
    )  # fmt: skip
    figure.add_annotation(
        x=_utc(x2), xref="x", y=y2, yref="y", text=f"SMT {cycle}", showarrow=False,
        xanchor="left", yanchor="bottom", font={"size": 11, "color": VIOLET},
    )  # fmt: skip


def _band(figure: go.Figure, band: Band, highlighted: bool) -> None:
    figure.add_shape(
        type="rect", xref="x domain", yref="y", x0=0, x1=1, y0=band.lo, y1=band.hi,
        fillcolor=GRAY, opacity=0.18, line_width=0, layer="below",
    )  # fmt: skip
    figure.add_shape(
        type="line", xref="x domain", yref="y", x0=0, x1=1, y0=band.mid, y1=band.mid,
        line={
            "color": VIOLET if highlighted else GRAY,
            "width": 2 if highlighted else 1,
            "dash": BAND_DASH[band.kind],
        },
    )  # fmt: skip
    figure.add_annotation(
        x=1, xref="x domain", y=band.mid, yref="y", text=f"{band.kind} {band.mid:g}",
        showarrow=False, xanchor="left", font={"size": 10, "color": INK},
    )  # fmt: skip


def _is_touched(bet: pd.Series, band: Band) -> bool:
    return bet["kind"] == band.kind and math.isclose(bet["mid"], band.mid, rel_tol=0, abs_tol=1e-9)


def _price_at(candles: pd.DataFrame, decision_ts: int) -> float:
    before = candles[candles["ts"] < decision_ts]
    return float(before["close"].iloc[-1]) if len(before) else float(candles["open"].iloc[0])


def ordered_jobs(jobs: list[JobState]) -> list[JobState]:
    """Running jobs first; each group keeps its order (list_jobs gives newest first)."""
    return sorted(jobs, key=lambda job: job.state != RUNNING)


def job_fraction(job: JobState) -> float:
    if job.total <= 0:
        return 0.0
    return min(max(job.done / job.total, 0.0), 1.0)


def job_line(job: JobState) -> str:
    parts = [f"{job.kind or 'job'} {job.id}", job.state]
    if job.message:
        parts.append(job.message)
    if job.error:
        parts.append(job.error)
    return " - ".join(parts)
