"""Backtest PO3 and SMT signals on Polymarket Up/Down markets: settings left, results right."""

import math
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests
import streamlit as st
from pyarrow import ArrowInvalid

from po3bt import jobs, presets
from po3bt.data import sync as data_sync
from po3bt.data import sync_trades
from po3bt.data.bars import TF_SECONDS
from po3bt.data.binance import load_1m
from po3bt.data.coverage import coverage_by_month, range_share
from po3bt.data.polymarket import WINDOW_S
from po3bt.data.store import data_stamp, load_markets
from po3bt.indicator.cycles import CYCLES
from po3bt.indicator.po3 import DR_WIDTH
from po3bt.indicator.smt import CORRELATES
from po3bt.search.view import SAVE_LOCKED, finder_origin_note
from po3bt.settings import BacktestSettings, settings_from_dict
from po3bt.sim.backtest import SYMBOLS, WARMUP_BARS, run_backtest
from po3bt.stats import runlog
from po3bt.stats.diagnostics import accuracy, condition_table, horizon_table
from po3bt.stats.features import add_features
from po3bt.stats.health import LEVELS, Check, health_checks
from po3bt.stats.metrics import breakdown, split_summary
from po3bt.stats.proxy import proxy_disagreement
from po3bt.stats.run_report import default_reports_dir, write_run_report
from po3bt.ui_model import (
    A_SIGNALS,
    ASSETS,
    BASELINE_LABELS,
    BASELINE_FORM_KEYS,
    BASELINES_WITH_N,
    BREAKDOWN_TABS,
    CLOSE_RULE_OPTIONS,
    DIRECTION_OPTIONS,
    DURATIONS,
    FILL_LABELS,
    FORM_FROM_BASE,
    INDEPENDENT_HEADING,
    KIND_OPTIONS,
    MID_FORM_KEYS,
    MODE_LABELS,
    NO_BETS_NOTE,
    PO3_OPTIONS,
    RULE_LABELS,
    SESSION_OPTIONS,
    PREMIUM_MAX,
    PRICE_CAP_RANGE,
    SHARE_COLUMN,
    SIGNAL_LABELS,
    SMT_FORM_KEYS,
    SMT_STATE_LABELS,
    STAKE_MIN,
    TOUCH_OPTIONS,
    TREND_LABELS,
    TRIED_WARN_ABOVE,
    VOL_LABELS,
    WEEKDAY_NAMES,
    accuracy_tiles,
    available_tfs,
    breakdown_view,
    conditions_view,
    conflict_note,
    coverage,
    coverage_block_message,
    coverage_view,
    default_form,
    default_max_minute,
    describe_settings,
    drilldown_timeframes,
    empty_breakdown_note,
    equity_figure,
    fill_note,
    fmt_pct,
    form_from_settings,
    grid_at,
    horizon_view,
    in_sample_bets,
    independent_split,
    independent_tiles,
    job_fraction,
    job_line,
    ordered_jobs,
    ordered_trades,
    overlap_note,
    proxy_view,
    settings_from_form,
    shown_keys,
    skip_table,
    smt_cycles_note,
    smt_line_of,
    summary_note,
    summary_tiles,
    trade_figure,
    trade_labels,
    trades_csv,
    trades_view,
    utc_midnight,
    widget_bounds,
    window_minutes,
)

HOLDOUT_NOTE = (
    "Profitable only if win rate is above break-even in the HOLDOUT column; "
    "tune on in-sample only."
)
CONTEXT_S = 3600
HOLDOUT_PCT_OPTIONS = tuple(range(10, 51, 5))  # the Holdout slider
MAX_BANDS_DRAWN = 80
SAMPLES = ("In-sample", "Holdout", "All")
TILE_SAMPLES = (("In-sample", "in_sample"), ("Holdout", "holdout"))  # (title, split key)
BREAKDOWN_NOTE = (
    "With many groups some will show p < 0.05 by chance (about 1 in 20). "
    "Judge a group on the holdout only."
)
CONFLUENCE_INTRABAR_NOTE = (
    "In intrabar mode the mid reaction and the SMT must point the same way at the same minute."
)
# how each decision mode reads the bar of a timeframe
TF_READ = {
    "after_close": "at its last closed bar",
    "intrabar": "on its bar still forming at each minute",
}
CUSTOM = "Custom"
BASELINE_DECISION_NOTE = "A baseline is decided after close, when the window opens."

BREAKDOWN_FORMATS = {
    "win rate (%)": "%.1f",
    "break-even (%)": "%.1f",
    "p-value": "%.3f",
    "PnL": "$%.2f",
    "ROI (%)": "%.1f",
    "max DD": "$%.2f",
}
TRADE_FORMATS = {
    "Mid": "%.2f",
    "Entry": "%.3f",
    "Fee/share": "%.4f",
    "PnL": "$%.2f",
}
PROXY_FORMATS = {"Disagreement (%)": "%.1f"}
SKIP_FORMATS = {SHARE_COLUMN: "%.1f"}
COVERAGE_FORMATS = {"Share (%)": "%.1f"}
# what the features and the diagnostics may fail with: the network, a damaged candle file,
# a parquet that cannot be read, a table that cannot be built
ANALYSIS_ERRORS = (requests.RequestException, zipfile.BadZipFile, OSError, ArrowInvalid, ValueError)
IN_SAMPLE_LABEL = "In-sample (before the holdout)"
CONDITIONS_FORMATS = {
    "Hit rate (%)": "%.1f",
    "Excess (pp)": "%.2f",
    "p vs rest": "%.4f",
    "q": "%.4f",
}
HORIZON_FORMATS = {"Hit rate (%)": "%.1f"}
DIAGNOSTICS_NOTE = (
    "Diagnostics use the in-sample part of the run only (before the holdout). A hit rate above "
    "50% means the signal knows the direction; the excess over the market price is the edge "
    "before fees. A group that stands out (Benjamini-Hochberg q below 0.10, at least 100 bets) "
    "is worth a gate, not proof: add the gate, run again, and let the holdout judge the "
    "gated strategy."
)
HORIZON_NOTE = (
    "Hit rate of the bet's direction against the market k - 1 windows later (k = 1 is the "
    "bet's own window). A rate that stays above 50% at k = 2 or 3 means the signal reads a "
    "move that lasts."
)


# settings_hash and stamp only key the cache; _settings is not hashed.
@st.cache_data(show_spinner=False, max_entries=32)
def cached_run(settings_hash: str, cache_dir: str, stamp: tuple, _settings: BacktestSettings):
    return run_backtest(_settings, Path(cache_dir))


# The proxy table depends on the market and range only (stamp just keys the cache), so runs
# that differ in other settings share it.
@st.cache_data(show_spinner=False, max_entries=32)
def cached_proxy(
    asset: str, duration: str, start_ts: int, end_ts: int, cache_dir: str, stamp: tuple
) -> pd.DataFrame:
    return proxy_table(asset, duration, start_ts, end_ts, Path(cache_dir))


@st.cache_data(show_spinner=False, max_entries=64)
def trade_candles(cache_dir: str, symbol: str, t0: int, warmup_s: int) -> pd.DataFrame:
    return load_1m(symbol, t0 - warmup_s, t0 + CONTEXT_S + 1, Path(cache_dir))


def proxy_table(
    asset: str, duration: str, start_ts: int, end_ts: int, cache_dir: Path
) -> pd.DataFrame:
    markets = load_markets(cache_dir, asset, duration)
    in_range = markets[(markets["start_ts"] >= start_ts) & (markets["start_ts"] < end_ts)]
    candles = pd.DataFrame()
    if not in_range.empty:
        last_window_end = int(in_range["end_ts"].max())
        candles = load_1m(SYMBOLS[asset], start_ts, last_window_end, cache_dir)
    return proxy_disagreement(in_range, candles, duration)


def index_of(options, value) -> int:
    return list(options).index(value)


def reset_if_stale(key: str, fits: bool, fallback) -> None:
    """A widget with a key keeps its value when its options change; put it back to the default
    when the kept value no longer fits, as a widget without a key would be."""
    if key in st.session_state and not fits(st.session_state[key]):
        st.session_state[key] = fallback


def follow_bound(key: str, bound: int, default: int) -> None:
    """Put a number input back to its default when its bound changed.

    A widget without a key was a new widget whenever its bound or default moved. The value is
    assigned, not dropped: a dropped keyed widget would not make the browser take the new value.
    A value typed under the current bound is kept.
    """
    mark = f"_{key}_bound"
    if st.session_state.get(mark) != bound:
        if key in st.session_state:
            st.session_state[key] = default
        st.session_state[mark] = bound


def mode_controls(defaults: dict, signal: str, duration: str) -> dict:
    st.subheader("Decision")
    if signal == "baseline":  # no bar is read, so there is no minute to replay
        st.caption(BASELINE_DECISION_NOTE)
        return {"mode": "after_close", "max_minute": defaults["max_minute"]}
    mode = st.radio(
        "Decision mode",
        list(MODE_LABELS),
        index=index_of(MODE_LABELS, defaults["mode"]),
        format_func=MODE_LABELS.__getitem__,
        horizontal=True,
        key="mode",
        help=(
            "After close: decide when the window opens, from the bars closed by then. "
            "Intrabar: replay the window minute by minute and bet at the first minute "
            "the signal fires, on the bar still forming."
        ),
    )
    max_minute = defaults["max_minute"]
    if mode == "intrabar":
        last = window_minutes(duration) - 1
        follow_bound("max_minute", last, default_max_minute(duration))
        max_minute = st.number_input(
            "Last decision minute (N)",
            min_value=1,
            max_value=window_minutes(duration) - 1,
            value=default_max_minute(duration),
            key="max_minute",
            help="The latest minute of the window at which a bet may still be placed.",
        )
    return {"mode": mode, "max_minute": max_minute}


def signal_controls(defaults: dict) -> dict:
    st.subheader("Signal")
    signal = st.radio(
        "Signal",
        list(SIGNAL_LABELS),
        index=index_of(SIGNAL_LABELS, defaults["signal"]),
        format_func=SIGNAL_LABELS.__getitem__,
        key="signal",
        help=(
            "Mid reaction: a candle reacts at a PO3 band's mid line. "
            "SMT: the chart makes a new high or low that its correlated assets do not confirm. "
            "Confluence: both point the same way. "
            "Baseline: a naive rule (always Up, momentum, ...) that a real signal has to beat. "
            "Settings of a hidden section reset to their defaults when you switch signals."
        ),
    )
    return {"signal": signal}


def baseline_controls(defaults: dict, signal: str) -> dict:
    if signal != "baseline":
        return {key: defaults[key] for key in BASELINE_FORM_KEYS}

    kind = st.selectbox(
        "Baseline",
        list(BASELINE_LABELS),
        index=index_of(BASELINE_LABELS, defaults["baseline"]),
        format_func=BASELINE_LABELS.__getitem__,
        key="baseline",
        help=(
            "Always Up / Always Down: the same side every window. "
            "Momentum: follow the last n windows' move. Mean reversion: bet against it. "
            "Pre-start drift: follow where the last minute closed within its own range."
        ),
    )
    n = defaults["baseline_n"]
    if kind in BASELINES_WITH_N:
        n = st.number_input(
            "n (look-back, market windows)",
            min_value=1,
            value=defaults["baseline_n"],
            step=1,
            key="baseline_n",
            help="How many market windows back the move is measured from.",
        )
    return {"baseline": kind, "baseline_n": n}


def gate_controls(defaults: dict, signal: str) -> dict:
    st.subheader("Gates")
    form = {}
    form["trend_filter"] = st.selectbox(
        "Trend",
        list(TREND_LABELS),
        index=index_of(TREND_LABELS, defaults["trend_filter"]),
        format_func=TREND_LABELS.__getitem__,
        key="trend_filter",
        help=(
            "Keep only bets with / against the 1h trend (the last closed 1h bar against the "
            "one 12 bars earlier). A flat trend is never with or against."
        ),
    )
    form["vol_filter"] = st.selectbox(
        "Volatility",
        list(VOL_LABELS),
        index=index_of(VOL_LABELS, defaults["vol_filter"]),
        format_func=VOL_LABELS.__getitem__,
        key="vol_filter",
        help="Keep only bets whose ATR percentile (against the last 2016 bars) is in this third.",
    )
    form["min_strength"] = defaults["min_strength"]
    form["first_touch_only"] = defaults["first_touch_only"]
    if signal in A_SIGNALS:
        form["min_strength"] = st.number_input(
            "Min strength",
            min_value=0.0,
            value=defaults["min_strength"],
            step=0.05,
            format="%.2f",
            key="min_strength",
            help="Drop mid reactions weaker than this (A signals only). 0: no minimum.",
        )
        form["first_touch_only"] = st.checkbox(
            "First touch only",
            value=defaults["first_touch_only"],
            key="first_touch_only",
            help=(
                "Keep only the first signal on a level and side within 3 windows "
                "(A signals only)."
            ),
        )
    return form


def mid_controls(defaults: dict, signal: str, duration: str, mode: str) -> dict:
    if signal in ("smt", "baseline"):
        return {key: defaults[key] for key in MID_FORM_KEYS}
    form = {}

    st.subheader("Indicator timeframes")
    options = available_tfs(duration)
    reset_if_stale(
        "tfs",
        lambda chosen: all(tf in options for tf in chosen),
        [tf for tf in defaults["tfs"] if tf in options],
    )
    form["tfs"] = st.multiselect(
        "Timeframes",
        options,
        default=[tf for tf in defaults["tfs"] if tf in options],
        key="tfs",
        help=f"Only timeframes up to the market duration. Each is read {TF_READ[mode]}.",
    )
    form["rule"] = st.selectbox(
        "Rule",
        list(RULE_LABELS),
        index=index_of(RULE_LABELS, defaults["rule"]),
        format_func=RULE_LABELS.__getitem__,
        key="rule",
        help="How many of the selected timeframes must fire (and agree) to place a bet.",
    )
    form["rule_n"] = defaults["rule_n"]
    if form["rule"] == "atleast":
        most = max(len(form["tfs"]), 1)
        follow_bound("rule_n", most, min(2, most))
        form["rule_n"] = st.number_input(
            "N (timeframes that must fire)",
            min_value=1,
            max_value=most,
            value=min(2, most),
            key="rule_n",
        )

    st.subheader("Mid reaction")
    form["kinds"] = st.multiselect(
        "Band kinds", KIND_OPTIONS, default=defaults["kinds"], key="kinds"
    )
    form["touch"] = st.selectbox(
        "Touch",
        TOUCH_OPTIONS,
        index=index_of(TOUCH_OPTIONS, defaults["touch"]),
        key="touch",
        help=(
            "mid: the candle must cross the band's mid line. "
            "band: reaching its near edge is enough."
        ),
    )
    form["close_rule"] = st.selectbox(
        "Close rule",
        CLOSE_RULE_OPTIONS,
        index=index_of(CLOSE_RULE_OPTIONS, defaults["close_rule"]),
        key="close_rule",
        help=(
            "beyond_mid: closes back past the mid. outside_band: closes past the far edge. "
            "inside_band: closes inside the band. any: any close."
        ),
    )
    form["direction"] = st.selectbox(
        "Direction",
        DIRECTION_OPTIONS,
        index=index_of(DIRECTION_OPTIONS, defaults["direction"]),
        key="direction",
        help=(
            "reversal bets on the bounce (Up after a bounce from above). "
            "continuation bets against it."
        ),
    )

    st.subheader("PO3")
    form["po3"] = st.selectbox(
        "PO3 number",
        PO3_OPTIONS,
        index=index_of(PO3_OPTIONS, defaults["po3"]),
        key="po3",
        help="Auto sizes the grid from ATR and price exactly like the indicator.",
    )
    form["dr_width"] = st.selectbox(
        "DR width (Auto PO3 bias)",
        list(DR_WIDTH),
        index=index_of(DR_WIDTH, defaults["dr_width"]),
        key="dr_width",
        disabled=form["po3"] != "Auto",
        help="Only used when PO3 number is Auto.",
    )
    return form


def smt_controls(defaults: dict, signal: str, duration: str, asset: str, mode: str) -> dict:
    if signal in ("mid", "baseline"):
        return {key: defaults[key] for key in SMT_FORM_KEYS}
    form = {}
    correlates = CORRELATES[asset]

    with st.expander("SMT", expanded=True):
        options = available_tfs(duration)
        reset_if_stale(
            "smt_tfs",
            lambda chosen: all(tf in options for tf in chosen),
            [tf for tf in defaults["smt_tfs"] if tf in options],
        )
        form["smt_tfs"] = st.multiselect(
            "SMT timeframes",
            options,
            default=[tf for tf in defaults["smt_tfs"] if tf in options],
            key="smt_tfs",
            help=(
                "The timeframes the SMT is read on, apart from the Indicator timeframes. "
                f"Only timeframes up to the market duration, each {TF_READ[mode]}."
            ),
        )
        form["smt_rule"] = st.selectbox(
            "SMT rule",
            list(RULE_LABELS),
            index=index_of(RULE_LABELS, defaults["smt_rule"]),
            format_func=RULE_LABELS.__getitem__,
            key="smt_rule",
            help="How many of the selected SMT timeframes must fire (and agree) to place a bet.",
        )
        form["smt_rule_n"] = defaults["smt_rule_n"]
        if form["smt_rule"] == "atleast":
            most = max(len(form["smt_tfs"]), 1)
            follow_bound("smt_rule_n", most, min(2, most))
            form["smt_rule_n"] = st.number_input(
                "SMT N (timeframes that must fire)",
                min_value=1,
                max_value=most,
                value=min(2, most),
                key="smt_rule_n",
            )
        form["smt_cycles"] = st.multiselect(
            "SMT cycles",
            CYCLES,
            default=defaults["smt_cycles"],
            key="smt_cycles",
            help=(
                "The New York time windows whose previous high or low the chart is compared on. "
                "A cycle runs only on timeframes up to a limit: 3M 2 minutes, 10M 5, 30M 15, "
                "90M 30, AM/PM and SESS 60. D, W, M, Q and Y run on every timeframe. "
                "Month, Quarter and Year need a long warm-up (about 2x the cycle, plus a day) "
                f"of 1m data for {1 + len(correlates)} symbols; the first run downloads it."
            ),
        )
        note = smt_cycles_note(frozenset(form["smt_cycles"]), tuple(form["smt_tfs"]))
        if note:
            st.caption(note)
        form["smt_state"] = st.selectbox(
            "SMT state",
            list(SMT_STATE_LABELS),
            index=index_of(SMT_STATE_LABELS, defaults["smt_state"]),
            format_func=SMT_STATE_LABELS.__getitem__,
            key="smt_state",
            help=(
                "New: the SMT line was created on the bar read. "
                "Forming: one is forming in the current cycle window. "
                "Carried over: one from an earlier window, protected and still on the chart. "
                "Any SMT on chart: forming or carried over."
            ),
        )
        form["smt_min_corr"] = st.number_input(
            "Minimum correlates",
            min_value=1,
            max_value=len(correlates),
            value=defaults["smt_min_corr"],
            key="smt_min_corr",
            help=(
                "How many correlated assets must diverge from the chart. "
                f"{asset.upper()} is compared with "
                f"{', '.join(symbol.removesuffix('USDT') for symbol in correlates)}."
            ),
        )
        form["smt_tol_pct"] = st.number_input(
            "Tolerance (%)",
            min_value=0.0,
            value=defaults["smt_tol_pct"],
            step=0.05,
            format="%.2f",
            key="smt_tol_pct",
            help=(
                "A correlate counts as diverging only if it misses the previous high or low "
                "by more than this percent of its price. 0: any miss counts."
            ),
        )
    return form


def confluence_controls(defaults: dict, signal: str, mode: str) -> dict:
    if signal != "confluence":
        return {"confluence_k": defaults["confluence_k"]}

    st.subheader("Confluence")
    if mode == "intrabar":  # K is the after-close look-back
        st.caption(CONFLUENCE_INTRABAR_NOTE)
        return {"confluence_k": defaults["confluence_k"]}
    k = st.number_input(
        "Look-back K (windows)",
        min_value=0,
        value=defaults["confluence_k"],
        step=1,
        key="confluence_k",
        help=(
            "0: the SMT must point the same way when the window opens. "
            "Above 0: it may have formed up to K windows earlier."
        ),
    )
    return {"confluence_k": k}


def fill_controls(defaults: dict) -> dict:
    fill = st.selectbox(
        "Fill model",
        list(FILL_LABELS),
        index=index_of(FILL_LABELS, defaults["fill"]),
        format_func=FILL_LABELS.__getitem__,
        key="fill",
        help=(
            "How the bet is priced. Real trades needs the trades of the markets synced "
            "(Sync real trades for these bets, after a run)."
        ),
    )
    latency_s = st.number_input(
        "Latency (s)",
        min_value=0,
        value=defaults["latency_s"],
        step=1,
        key="latency_s",
        help="Seconds between the decision and the earliest fill.",
    )
    max_wait_s, fill_window_s = defaults["max_wait_s"], defaults["fill_window_s"]
    if fill == "next_quote":
        max_wait_s = st.number_input(
            "Max wait (s)",
            min_value=1,
            value=defaults["max_wait_s"],
            step=1,
            key="max_wait_s",
            help="How long after the latency a quote may still come; later, no bet.",
        )
    if fill == "trades":
        fill_window_s = st.number_input(
            "Fill window (s)",
            min_value=1,
            value=defaults["fill_window_s"],
            step=1,
            key="fill_window_s",
            help="How long after the latency the real buys are walked to fill the stake.",
        )
    return {
        "fill": fill,
        "latency_s": latency_s,
        "max_wait_s": max_wait_s,
        "fill_window_s": fill_window_s,
    }


def sidebar_form(defaults: dict) -> dict:
    form = {}
    st.header("Settings")

    st.subheader("Market")
    form["asset"] = st.selectbox(
        "Asset",
        ASSETS,
        index=index_of(ASSETS, defaults["asset"]),
        format_func=str.upper,
        key="asset",
    )
    form["duration"] = st.selectbox(
        "Duration", DURATIONS, index=index_of(DURATIONS, defaults["duration"]), key="duration"
    )
    form["start_date"] = st.date_input(
        "Start date (UTC)", value=defaults["start_date"], key="start_date"
    )
    form["end_date"] = st.date_input(
        "End date (UTC, exclusive)", value=defaults["end_date"], key="end_date"
    )

    form.update(signal_controls(defaults))
    form.update(mode_controls(defaults, form["signal"], form["duration"]))
    form.update(baseline_controls(defaults, form["signal"]))
    form.update(mid_controls(defaults, form["signal"], form["duration"], form["mode"]))
    form.update(
        smt_controls(defaults, form["signal"], form["duration"], form["asset"], form["mode"])
    )
    form.update(confluence_controls(defaults, form["signal"], form["mode"]))

    st.subheader("Bet")
    form["stake"] = st.number_input(
        "Stake ($)", min_value=STAKE_MIN, value=defaults["stake"], step=1.0, key="stake"
    )
    form["premium"] = st.number_input(
        "Entry premium",
        min_value=0.0,
        max_value=PREMIUM_MAX,
        value=defaults["premium"],
        step=0.005,
        format="%.3f",
        key="premium",
        help="Added to the fill price.",
    )
    form["price_cap"] = st.number_input(
        "Price cap",
        min_value=PRICE_CAP_RANGE[0],
        max_value=PRICE_CAP_RANGE[1],
        value=defaults["price_cap"],
        step=0.01,
        key="price_cap",
        help="Skip the bet when the entry price is above this.",
    )
    form.update(fill_controls(defaults))

    with st.expander("Filters (New York time)"):
        form["sessions"] = st.multiselect(
            "Sessions",
            SESSION_OPTIONS,
            default=defaults["sessions"],
            key="sessions",
            help="Empty means all.",
        )
        form["hours"] = st.multiselect(
            "Hours (NY)", range(24), default=defaults["hours"], key="hours", help="Empty means all."
        )
        form["weekdays"] = st.multiselect(
            "Weekdays (NY)",
            range(len(WEEKDAY_NAMES)),
            default=defaults["weekdays"],
            key="weekdays",
            format_func=WEEKDAY_NAMES.__getitem__,
            help="Empty means all.",
        )

    form.update(gate_controls(defaults, form["signal"]))

    st.subheader("Holdout")
    form["holdout_pct"] = st.slider(
        "Holdout (% of the range)",
        HOLDOUT_PCT_OPTIONS[0],
        HOLDOUT_PCT_OPTIONS[-1],
        defaults["holdout_pct"],
        step=5,
        key="holdout_pct",
        help="The last part of the range is shown separately. Tune on the rest only.",
    )
    return form


def apply_preset_to_sidebar(preset: presets.Preset) -> None:
    """Write the preset's values into the sidebar's widget keys, before the widgets are built.

    The keys of hidden widgets are dropped, so a section that appears later starts from its
    defaults, as it does when the signal is switched by hand.
    """
    base_form = current_base_form()
    try:
        form = form_from_settings(presets.apply_preset(preset, sidebar_base(base_form)), base_form)
    except ValueError as error:
        st.session_state["preset_error"] = f"Preset {preset.name!r} cannot be loaded: {error}"
        return
    write_form_to_sidebar(form, skip=FORM_FROM_BASE)


def current_base_form() -> dict:
    current = {key: st.session_state[key] for key in FORM_FROM_BASE if key in st.session_state}
    return {**default_form(today), **current}


def sidebar_base(base_form: dict) -> BacktestSettings:
    return BacktestSettings(
        asset=base_form["asset"],
        duration=base_form["duration"],
        start_ts=utc_midnight(base_form["start_date"]),
        end_ts=utc_midnight(base_form["end_date"]),
        holdout_frac=base_form["holdout_pct"] / 100,
    )


def write_form_to_sidebar(form: dict, skip: tuple = ()) -> None:
    shown = shown_keys(form)
    for key, bound in widget_bounds(form).items():
        st.session_state[f"_{key}_bound"] = bound  # the value is set under this bound
    for key, value in form.items():
        if key in skip:
            continue
        if key in shown or key in FORM_FROM_BASE:
            st.session_state[key] = value
        else:
            st.session_state.pop(key, None)


def apply_pending_settings() -> None:
    """Show settings handed over by another page (a finder strategy) in the sidebar.

    The market and range come along with them. Settings the sidebar cannot hold show an error
    and leave the sidebar as it was.
    """
    values = st.session_state.pop("pending_settings", None)
    origin = st.session_state.pop("pending_origin", None)
    if values is None:
        return
    st.session_state.pop("finder_origin", None)
    try:
        s = settings_from_dict(values)
        base_form = {
            **current_base_form(),
            "asset": s.asset,
            "duration": s.duration,
            "start_date": datetime.fromtimestamp(s.start_ts, timezone.utc).date(),
            "end_date": datetime.fromtimestamp(s.end_ts, timezone.utc).date(),
            "holdout_pct": round(s.holdout_frac * 100),
        }
        if base_form["holdout_pct"] not in HOLDOUT_PCT_OPTIONS or not math.isclose(
            s.holdout_frac * 100, base_form["holdout_pct"]
        ):
            raise ValueError(
                f"the holdout is {s.holdout_frac * 100:g}%, the sidebar holds "
                f"{HOLDOUT_PCT_OPTIONS[0]} to {HOLDOUT_PCT_OPTIONS[-1]}% in steps of 5"
            )
        form = form_from_settings(s, base_form)
        digest = settings_from_form(form).settings_hash()  # what the sidebar will hold
    except ValueError as error:
        st.session_state["pending_settings_error"] = (
            f"This strategy cannot be shown in the sidebar: {error}"
        )
        return
    write_form_to_sidebar(form)
    st.session_state["pending_preset"] = CUSTOM
    if origin is not None:  # kept while the sidebar holds exactly these settings
        st.session_state["finder_origin"] = {**origin, "hash": digest}


def forget_finder_origin_once_changed(settings: BacktestSettings | None) -> None:
    """Drop the finder origin for good as soon as the sidebar holds other settings."""
    origin = st.session_state.get("finder_origin")
    if origin is not None and (settings is None or settings.settings_hash() != origin["hash"]):
        st.session_state.pop("finder_origin")


def preset_picker(directory: Path) -> dict[str, presets.Preset]:
    """The Strategy selectbox; a preset is applied once, when the selection changes to it."""
    found, warnings = presets.list_presets(directory)
    by_name = {preset.name: preset for preset in found}
    pending = st.session_state.pop("pending_preset", None)
    if pending is not None:  # a save or delete chose it before this run
        st.session_state["preset"] = st.session_state["applied_preset"] = pending
    if st.session_state.get("preset", CUSTOM) not in (CUSTOM, *by_name):
        st.session_state["preset"] = st.session_state["applied_preset"] = CUSTOM  # file gone
    for warning in warnings:
        st.warning(warning)
    choice = st.selectbox("Strategy", [CUSTOM, *by_name], key="preset")
    if choice != st.session_state.get("applied_preset", CUSTOM):
        st.session_state["applied_preset"] = choice
        st.session_state.pop("preset_error", None)
        if choice != CUSTOM:
            apply_preset_to_sidebar(by_name[choice])
            st.rerun()
    if "preset_error" in st.session_state:
        st.error(st.session_state["preset_error"])
    return by_name


def preset_actions(
    directory: Path, by_name: dict[str, presets.Preset], settings: BacktestSettings | None
) -> None:
    origin = st.session_state.get("finder_origin")
    locked = origin is not None and not origin["revealed"]  # a finder pick before its reveal
    with st.expander("Save as preset…"):
        if locked:
            st.caption(SAVE_LOCKED)
        name = st.text_input("Preset name", key="preset_name")
        description = st.text_area("Description", key="preset_description")
        if st.button("Save", key="save_preset", disabled=locked):
            save_current_as_preset(directory, name.strip(), description.strip(), settings)
    chosen = by_name.get(st.session_state.get("preset", CUSTOM))
    if chosen is not None and chosen.source != "builtin" and st.button(
        "Delete preset", key="delete_preset"
    ):
        try:
            presets.delete_preset(directory, chosen.name)
        except (ValueError, OSError) as error:
            st.error(f"Could not delete {chosen.name!r}: {error}")
            return
        st.session_state["pending_preset"] = CUSTOM
        st.rerun()


def save_current_as_preset(
    directory: Path, name: str, description: str, settings: BacktestSettings | None
) -> None:
    if not name:
        st.error("Name the preset first.")
        return
    if settings is None:
        st.error("The sidebar cannot run yet, so it cannot be saved: fix the error above.")
        return
    try:
        presets.save_preset(
            directory, presets.preset_from_settings(name, description, "user", settings)
        )
    except (ValueError, OSError) as error:
        st.error(f"Could not save {name!r}: {error}")
        return
    st.session_state["pending_preset"] = name
    st.rerun()


def try_settings(form: dict) -> tuple[BacktestSettings | None, str | None]:
    try:
        return settings_from_form(form), None
    except ValueError as error:
        return None, str(error)


SYNC_WHILE_FINDER = sync_trades.FINDER_RUNNING


def run_sync(form: dict, cache_dir: Path) -> None:
    asset, duration = form["asset"], form["duration"]
    jobs_dir = jobs.default_jobs_dir()
    all_jobs = jobs.list_jobs(jobs_dir) if jobs_dir.exists() else []
    if jobs.running_holder(all_jobs, {jobs.market_lock("finder", asset, duration)}):
        st.warning(SYNC_WHILE_FINDER)
        return
    argv = [
        "-m", "po3bt.data.sync",
        "--asset", asset,
        "--duration", duration,
        "--start", form["start_date"].isoformat(),
        "--end", form["end_date"].isoformat(),
        "--cache-dir", str(cache_dir),
    ]  # fmt: skip
    try:
        jobs.start_job("sync", argv, jobs_dir, lock=jobs.market_lock("sync", asset, duration))
    except jobs.JobBusy:
        st.warning("A sync of this market is already running.")
        return
    st.info("Sync started in the background. Follow it under Jobs in the sidebar.")


def run_sync_trades(s: BacktestSettings, bets: pd.DataFrame, cache_dir: Path) -> None:
    slugs = sorted(set(bets["slug"]))
    try:
        sync_trades.launch_job(s.asset, s.duration, slugs, cache_dir, jobs.default_jobs_dir())
    except sync_trades.FinderRunning:
        st.warning(sync_trades.FINDER_RUNNING)
        return
    except jobs.JobBusy:
        st.warning("A trades sync of this market is already running.")
        return
    st.info("Trades sync started in the background. Follow it under Jobs in the sidebar.")


DATA_JOB_KINDS = ("sync", "trades")  # the jobs that change the stored data a run reads


def clear_after_finished_syncs(all_jobs: list[jobs.JobState]) -> bool:
    """Drop last_run once per finished sync or trades job; True when something was dropped."""
    # a failed or stopped job also clears last_run, because it changed the stored data partly
    handled = st.session_state.get("handled_jobs")
    if handled is None:  # first look: jobs that finished earlier changed nothing in this session
        handled = {job.id for job in all_jobs if job.state != jobs.RUNNING}
        st.session_state["handled_jobs"] = handled
    cleared = False
    for job in all_jobs:
        if job.kind in DATA_JOB_KINDS and job.state != jobs.RUNNING and job.id not in handled:
            handled.add(job.id)
            cleared = st.session_state.pop("last_run", None) is not None or cleared
    return cleared


@st.fragment(run_every=2)
def jobs_panel() -> None:
    jobs_dir = jobs.default_jobs_dir()
    all_jobs = jobs.list_jobs(jobs_dir) if jobs_dir.exists() else []
    if clear_after_finished_syncs(all_jobs):
        st.rerun()  # the results on the page predate the synced data
    if not all_jobs:
        st.caption("No jobs yet.")
    for job in ordered_jobs(all_jobs):
        st.caption(job_line(job))
        if job.state == jobs.RUNNING:
            st.progress(job_fraction(job))
            if st.button("Stop", key=f"stop_{job.id}"):
                jobs.stop_job(job, jobs_dir)  # the next poll shows it as stopped


# stamp only keys the caches. A failure to load the candles is not cached (an exception never is),
# so the features are asked for again on the next Run.
@st.cache_data(show_spinner=False, max_entries=32)
def cached_features(
    settings_hash: str, cache_dir: str, stamp: tuple, _settings: BacktestSettings, _bets
) -> pd.DataFrame:
    return add_features(_bets, _settings, Path(cache_dir))


@st.cache_data(show_spinner=False, max_entries=32)
def cached_tables(
    settings_hash: str, cache_dir: str, stamp: tuple, with_features: bool,
    _settings: BacktestSettings, _bets,
) -> dict:  # fmt: skip
    bets = in_sample_bets(_bets)  # the holdout never helps pick a group to gate
    markets = load_markets(Path(cache_dir), _settings.asset, _settings.duration)
    return {
        "accuracy": accuracy(bets),
        "conditions": condition_table(bets),
        "horizon": horizon_table(bets, markets, WINDOW_S[_settings.duration]),
    }


def analyse(settings: BacktestSettings, result, cache_dir: Path, stamp: tuple) -> dict:
    """The bets with their features, and the diagnostics tables of the in-sample bets.

    When the candles for the features cannot be loaded (offline, a damaged file) the run goes
    on with the bets as they are, and "problem" says why the volatility and trend conditions
    are missing. When the tables themselves fail they are None.
    """
    digest, folder = settings.settings_hash(), str(cache_dir)
    problems = []
    try:
        bets = cached_features(digest, folder, stamp, settings, result.bets)
    except ANALYSIS_ERRORS as error:
        bets = result.bets
        problems.append(f"{type(error).__name__}: {error}")
    try:
        tables = cached_tables(digest, folder, stamp, not problems, settings, bets)
    except ANALYSIS_ERRORS as error:
        problems.append(f"{type(error).__name__}: {error}")  # the features' reason stays
        tables = {"accuracy": None, "conditions": None, "horizon": None}
    return {"bets": bets, "problem": "; ".join(problems) or None, **tables}


def with_features_check(checks: list[Check], problem: str | None) -> list[Check]:
    if problem is None:
        return checks
    unavailable = Check("warning", "features_unavailable", f"Features unavailable: {problem}.")
    return sorted([*checks, unavailable], key=lambda check: LEVELS.index(check.level))


def execute_run(settings: BacktestSettings, cache_dir: Path, months: pd.DataFrame) -> dict | None:
    try:
        stamp = data_stamp(cache_dir, settings.asset, settings.duration)
        with st.spinner("Running the backtest..."):
            result = cached_run(settings.settings_hash(), str(cache_dir), stamp, settings)
            proxy = cached_proxy(
                settings.asset,
                settings.duration,
                settings.start_ts,
                settings.end_ts,
                str(cache_dir),
                stamp,
            )
            analysis = analyse(settings, result, cache_dir, stamp)
    except requests.RequestException as error:
        st.error(f"Could not load candles: {error}. Press Sync data or check the connection.")
        return None
    except (OSError, ValueError) as error:  # e.g. a cache file a sync is replacing right now
        st.error(f"Could not run the backtest: {type(error).__name__}: {error}. Press Run again.")
        return None
    split = split_summary(result.bets)
    conditions = analysis["conditions"]
    flagged = 0 if conditions is None else int(conditions["flagged"].sum())
    checks = with_features_check(
        health_checks(analysis["bets"], result.counts, settings, months, split, flagged),
        analysis["problem"],
    )
    try:
        report = write_run_report(
            default_reports_dir(), settings, result, split, checks,
            analysis["accuracy"], analysis["conditions"], analysis["horizon"], months,
        )  # fmt: skip
    except OSError as error:
        st.warning(f"Could not write the run report: {error}")
        report = None
    log = runlog.default_path()
    runlog.append(log, settings, split, report_path=None if report is None else str(report))
    tried = runlog.count_tried(
        log, settings.asset, settings.duration, settings.start_ts, settings.end_ts
    )
    return {
        "settings": settings, "result": result, "proxy": proxy, "split": split, "tried": tried,
        "analysis": analysis, "checks": checks, "report": report,
    }  # fmt: skip


def show_tiles(split: dict) -> None:
    for column, (title, key) in zip(st.columns(2), TILE_SAMPLES):
        with column:
            st.subheader(title)
            summary = split[key]
            slots = [*st.columns(4), *st.columns(4)]
            for slot, (label, value) in zip(slots, summary_tiles(summary)):
                slot.metric(f"{title} {label}", value)
            st.caption(summary_note(summary))
    st.caption(HOLDOUT_NOTE)


def show_fill_note(bets: pd.DataFrame, fill: str) -> None:
    note = fill_note(bets, fill)
    if note is None:
        return
    if fill == "last_quote":
        st.error(note)
    else:
        st.info(note)


def show_overlap(bets: pd.DataFrame, counts: dict[str, int]) -> None:
    note = overlap_note(counts["overlap"])
    if note:
        st.warning(note)
    independent = independent_split(bets, counts)
    if independent is None:
        return
    st.subheader(INDEPENDENT_HEADING)
    for column, (title, key) in zip(st.columns(2), TILE_SAMPLES):
        with column:
            for slot, (label, value) in zip(st.columns(4), independent_tiles(independent[key])):
                slot.metric(f"{title} {label} (independent)", value)


def show_tried(tried: int) -> None:
    text = f"configurations tried on overlapping data: {tried}"
    if tried > TRIED_WARN_ABOVE:
        st.error(
            f"{text}. With this many tries some will look good by chance: "
            "judge a setup by the holdout column only."
        )
    else:
        st.info(text)


def show_breakdowns(bets: pd.DataFrame) -> None:
    st.subheader("Breakdowns")
    st.caption(BREAKDOWN_NOTE)
    sample = st.radio("Sample", SAMPLES, horizontal=True, key="breakdown_sample")
    holdout = bets["holdout"].astype(bool)
    scoped = {"In-sample": bets[~holdout], "Holdout": bets[holdout], "All": bets}[sample]
    for tab, (by, label) in zip(st.tabs([label for _, label in BREAKDOWN_TABS]), BREAKDOWN_TABS):
        with tab:
            view = breakdown_view(breakdown(scoped, by), by)
            if view.empty:
                st.caption(empty_breakdown_note(scoped, by))
            else:
                st.dataframe(
                    view, hide_index=True, column_config=number_columns(view, BREAKDOWN_FORMATS)
                )


def number_columns(frame: pd.DataFrame, formats: dict[str, str]) -> dict:
    return {
        name: st.column_config.NumberColumn(format=pattern)
        for name, pattern in formats.items()
        if name in frame.columns
    }


def show_skips(counts: dict[str, int], signal: str) -> None:
    st.subheader("Skipped windows")
    share = coverage(counts)
    st.caption(
        f"Coverage: {counts['windows']:,} of the {counts['expected']:,} windows in the range are "
        f"stored ({fmt_pct(share)}). {counts['missing']:,} are missing and not counted below."
    )
    st.caption(
        f"{counts['signals']} of {counts['windows']} stored windows had a signal. "
        "Every stored window lands in exactly one row below."
    )
    table = skip_table(counts)
    st.dataframe(table, hide_index=True, column_config=number_columns(table, SKIP_FORMATS))
    note = conflict_note(counts, signal)
    if note:
        st.caption(note)
    if counts["windows"] == 0:
        st.caption("No markets are stored for this range. Press Sync data to download them.")


def show_coverage(months: pd.DataFrame) -> None:
    with st.expander("Data coverage"):
        view = coverage_view(months)
        st.dataframe(view, hide_index=True, column_config=number_columns(view, COVERAGE_FORMATS))


def show_proxy(proxy: pd.DataFrame) -> None:
    st.subheader("Binance proxy versus Polymarket")
    st.caption(
        "Bets are always scored on Polymarket's own resolution. This is how often Binance 1m "
        "candles would have picked the other side, per resolution regime."
    )
    if proxy.empty:
        st.caption("No complete resolved windows to compare.")
        return
    view = proxy_view(proxy)
    st.dataframe(view, hide_index=True, column_config=number_columns(view, PROXY_FORMATS))


def show_trades(ordered: pd.DataFrame, s: BacktestSettings) -> None:
    st.subheader("Trades")
    view = trades_view(ordered)
    st.dataframe(view, hide_index=True, column_config=number_columns(view, TRADE_FORMATS))
    start = datetime.fromtimestamp(s.start_ts, tz=timezone.utc).date()
    end = datetime.fromtimestamp(s.end_ts, tz=timezone.utc).date()
    st.download_button(
        "Download trades (CSV)",
        trades_csv(ordered),
        file_name=f"po3bt_trades_{s.asset}_{s.duration}_{start}_{end}.csv",
        mime="text/csv",
        on_click="ignore",
    )


def show_drilldown(ordered: pd.DataFrame, s: BacktestSettings, cache_dir: Path) -> None:
    st.subheader("Trade drill-down")
    labels = trade_labels(ordered)
    position = st.selectbox("Trade", range(len(ordered)), format_func=labels.__getitem__)
    bet = ordered.iloc[position]
    tfs, started_on = drilldown_timeframes(bet, s)
    tf = st.selectbox("Timeframe for the bands", tfs, index=tfs.index(started_on))

    t0 = int(bet["start_ts"])
    decision_ts = int(bet["decision_ts"])
    try:
        candles = trade_candles(
            str(cache_dir), SYMBOLS[s.asset], t0, WARMUP_BARS * TF_SECONDS[tf] + CONTEXT_S
        )
    except requests.RequestException as error:
        st.error(f"Could not load candles: {error}.")
        return
    view = candles[(candles["ts"] >= t0 - CONTEXT_S) & (candles["ts"] <= t0 + CONTEXT_S)]
    if view.empty:
        st.warning("No 1m candles are stored around this trade. Press Sync data.")
        return

    grid = grid_at(
        candles,
        tf,
        decision_ts,
        s,
        float(view["low"].min()),
        float(view["high"].max()),
        forming=int(bet["minute"]) > 0,
    )
    if grid is None:
        st.caption(f"Fewer than two closed {tf} bars before the decision, so there is no grid.")
    else:
        signal = datetime.fromtimestamp(grid.signal_ts, tz=timezone.utc)
        note = (
            f"{tf} grid in force at the decision: PO3 {grid.po3:g} (range {grid.dr_range:g}), "
            f"low edge {grid.dr_low:g}. Signal bar opened {signal:%H:%M} UTC."
        )
        if pd.notna(bet["kind"]):
            note += " The highlighted line is the level the backtest reacted to."
        st.caption(note)
        if len(grid.bands) > MAX_BANDS_DRAWN:
            st.caption(f"{len(grid.bands)} bands are in view: too many to draw, so none are shown.")
            grid = None
    st.plotly_chart(trade_figure(bet, view, grid, tf, s.duration), width="stretch")
    note = (
        "Blue candles closed up, orange closed down. The entry price is a Polymarket probability, "
        "so the marker sits at the Binance price known at the decision."
    )
    if smt_line_of(bet) is not None:
        note += " The violet line is the SMT the backtest reacted to, from the longest fired cycle."
    st.caption(note)


def show_health(checks: list) -> None:
    st.subheader("Health")
    if not checks:
        st.success("No problems found.")
    for check in checks:
        getattr(st, check.level)(check.message)


def show_report_link(report: Path | None) -> None:
    if report is None:
        return
    st.caption(f"Report: {report}")
    try:
        data = report.read_bytes()
    except OSError as error:
        st.caption(f"The report cannot be read: {error}")
        return
    st.download_button(
        "Download report", data, file_name=report.name, mime="text/markdown", on_click="ignore"
    )


def show_diagnostics(analysis: dict) -> None:
    st.caption(DIAGNOSTICS_NOTE)
    if analysis["problem"]:
        st.warning(
            "Some diagnostics are missing: the features could not be built or the tables "
            f"failed ({analysis['problem']}). Press Sync data or check the connection."
        )
    values = analysis["accuracy"]
    if values is None:
        return
    st.caption(IN_SAMPLE_LABEL)
    if values["n"] == 0:
        st.info(NO_BETS_NOTE)
        return
    st.subheader("Accuracy")
    for slot, (label, value) in zip(st.columns(5), accuracy_tiles(values)):
        slot.metric(f"Accuracy {label}", value)
    st.subheader("Conditions")
    conditions = conditions_view(analysis["conditions"])
    st.dataframe(
        conditions, hide_index=True, column_config=number_columns(conditions, CONDITIONS_FORMATS)
    )
    st.subheader("Horizon")
    st.caption(HORIZON_NOTE)
    horizon = horizon_view(analysis["horizon"])
    st.dataframe(horizon, hide_index=True, column_config=number_columns(horizon, HORIZON_FORMATS))


def show_results(run: dict, current: BacktestSettings | None, cache_dir: Path) -> None:
    s = run["settings"]
    show_health(run["checks"])
    codes = {check.code for check in run["checks"]}
    show_report_link(run["report"])
    st.caption(describe_settings(s))
    if current != s:
        st.caption("The sidebar differs from this run. Press Run to refresh.")
    results_tab, diagnostics_tab = st.tabs(["Results", "Diagnostics"])
    with results_tab:
        show_run_results(run, s, cache_dir, codes)
    with diagnostics_tab:
        show_diagnostics(run["analysis"])


def show_run_results(run: dict, s: BacktestSettings, cache_dir: Path, codes: set) -> None:
    result = run["result"]
    bets = result.bets
    origin = st.session_state.get("finder_origin")
    if origin is not None and origin["hash"] == s.settings_hash():
        st.warning(finder_origin_note(origin))
    if bets.empty:
        st.info("No bets in this range")
    else:
        show_tiles(run["split"])
        if not {"last_quote", "fill_delay"} & codes:  # Health already says so
            show_fill_note(bets, s.fill)
        show_overlap(bets, result.counts)
        if s.fill != "trades" and st.button("Sync real trades for these bets", key="sync_trades"):
            run_sync_trades(s, bets, cache_dir)
    show_tried(run["tried"])

    if not bets.empty:
        st.subheader("Equity curve")
        st.plotly_chart(equity_figure(bets, s), width="stretch")
        show_breakdowns(bets)
    show_skips(result.counts, s.signal)
    show_coverage(run["coverage"])
    show_proxy(run["proxy"])
    if not bets.empty:
        ordered = ordered_trades(bets)
        show_trades(ordered, s)
        show_drilldown(ordered, s, cache_dir)


st.title("PO3 Polymarket backtest")

cache_dir = data_sync.default_cache_dir()
today = datetime.now(timezone.utc).date()
strategies_dir = presets.default_dir()
with st.sidebar:
    apply_pending_settings()
    if "pending_settings_error" in st.session_state:
        st.error(st.session_state.pop("pending_settings_error"))
    by_name = preset_picker(strategies_dir)
    preset_slot = st.container()
    form = sidebar_form(default_form(today))
    settings, problem = try_settings(form)
    forget_finder_origin_once_changed(settings)
    if problem:
        st.error(problem)
    with preset_slot:
        preset_actions(strategies_dir, by_name, settings)
    st.caption(
        "Sync downloads the Polymarket markets of the range and the Binance 1m candles from "
        "about 7, 21 or 85 days before it (5m, 15m, 1h: the warm-up of the gates and the "
        "diagnostics) into the cache. A first sync of a long range can take tens of minutes."
    )
    sync_clicked = st.button(
        "Sync data", key="sync", disabled=form["end_date"] <= form["start_date"]
    )
    allow_partial = st.checkbox("Run anyway on partial data", key="allow_partial")
    run_clicked = st.button("Run", key="run", type="primary", disabled=settings is None)
    st.caption(f"Cache: {cache_dir.resolve()}")
    with st.expander("Jobs"):
        jobs_panel()

if sync_clicked:
    run_sync(form, cache_dir)
if run_clicked and settings is not None:
    months = coverage_by_month(
        cache_dir, settings.asset, settings.duration, settings.start_ts, settings.end_ts
    )
    block = coverage_block_message(range_share(months))
    if block and not allow_partial:
        st.session_state.pop("last_run", None)  # an old run must not stand under the error
        st.error(block)
    else:
        run = execute_run(settings, cache_dir, months)
        if run is not None:
            st.session_state["last_run"] = {**run, "coverage": months}

if "last_run" in st.session_state:
    show_results(st.session_state["last_run"], settings, cache_dir)
else:
    st.info("Set the range in the sidebar and press Run. Press Sync data first to download it.")
