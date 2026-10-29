import json
import os
import re
import shutil
import zipfile
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
import requests
import streamlit as st
from fixtures.synthetic_cache import (
    LOSS_OFFSET,
    SMT_LINE,
    MONTH_START_TS,
    START_TS,
    WIN_OFFSET,
    build_synthetic_cache,
    one_minute_path,
    synthetic_market,
)
from streamlit.testing.v1 import AppTest

from po3bt.data.bars import TF_SECONDS
from po3bt.data.binance import load_1m
from po3bt.data.polymarket import slug_for
from po3bt.data.store import (
    load_markets,
    load_prices,
    markets_frame,
    prices_frame,
    save_markets,
    save_prices,
)
from po3bt.jobs import JobBusy, JobState
from po3bt.presets import (
    STRATEGIES_ENV,
    apply_preset,
    list_presets,
    preset_from_settings,
    save_preset,
)
from po3bt.settings import BacktestSettings
from po3bt.signals.mid_reaction import MidReactionCfg
from po3bt.signals.smt_signal import SmtCfg
from po3bt.sim.backtest import run_backtest
from po3bt.stats import diagnostics, features, health, run_report, runlog
from po3bt.stats.metrics import split_summary
from po3bt.stats.proxy import proxy_disagreement
from po3bt.ui_model import (
    default_form,
    default_max_minute,
    FORM_FROM_BASE,
    form_from_settings,
    FILL_LABELS,
    settings_from_form,
    shown_keys,
    utc_midnight,
)

APP = str(Path(__file__).resolve().parent.parent / "app" / "streamlit_app.py")
BUILTIN_DIR = Path(APP).parent.parent / "strategies"
TODAY = date(2026, 10, 21)
FIXTURE_DAY = date(2025, 1, 3)
HOLDOUT_NOTE = (
    "Profitable only if win rate is above break-even in the HOLDOUT column; "
    "tune on in-sample only."
)
MINUTE_LABEL = "Last decision minute (N)"
OVERLAP_NOTES = {
    1: (
        "1 bet comes from an SMT that already triggered a bet; it is not independent, "
        "so the p-value overstates certainty"
    ),
    2: (
        "2 bets come from an SMT that already triggered a bet; they are not independent, "
        "so the p-value overstates certainty"
    ),
}
INDEPENDENT_HEADING = "First bet per SMT line only (independent)"
CONFLICT_NOTE = (
    "With several cycles, bull and bear SMTs often stand at once; pick fewer cycles "
    'or raise Minimum correlates if most windows are "Signals disagree".'
)
CONFLUENCE_CONFLICT_NOTE = "Signals disagree here mostly means A and B pointed opposite ways."
NO_LEVEL_NOTE = "These bets carry no PO3 level (SMT bets have none)."
CONFLUENCE_INTRABAR_NOTE = (
    "In intrabar mode the mid reaction and the SMT must point the same way at the same minute."
)
DEFAULT_SMT_CYCLES = ["3M", "10M", "30M", "90M", "AM/PM", "SESS", "D", "W"]


def utc_ts(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())


# --- settings_from_form -------------------------------------------------------------------


def test_settings_from_form_default_form_equals_backtest_defaults():
    form = default_form(TODAY)

    settings = settings_from_form(form)

    assert settings == BacktestSettings(
        asset="btc",
        duration="5m",
        start_ts=utc_ts(date(2026, 10, 14)),
        end_ts=utc_ts(date(2026, 10, 21)),
    )


def test_default_form_is_mid_signal():
    form = default_form(TODAY)

    assert form["signal"] == "mid"
    assert form["smt_tfs"] == ["5m"]
    assert (form["smt_rule"], form["smt_rule_n"]) == ("any", 1)
    assert form["smt_cycles"] == DEFAULT_SMT_CYCLES
    assert (form["smt_state"], form["smt_min_corr"], form["smt_tol_pct"]) == ("forming", 1, 0.0)
    assert form["confluence_k"] == 0


def test_settings_from_form_maps_every_field():
    form = {
        **default_form(TODAY),
        "asset": "eth",
        "duration": "15m",
        "start_date": date(2026, 9, 1),
        "end_date": date(2026, 9, 15),
        "tfs": ["15m", "3m"],
        "rule": "atleast",
        "rule_n": 2,
        "kinds": ["EQ", "FCL"],
        "touch": "band",
        "close_rule": "outside_band",
        "direction": "continuation",
        "po3": 243,
        "dr_width": "Wider (×3)",
        "stake": 25.0,
        "premium": 0.02,
        "price_cap": 0.9,
        "sessions": ["NY", "London"],
        "hours": [9, 10],
        "weekdays": [0, 4],
        "holdout_pct": 40,
        "mode": "intrabar",
        "max_minute": 5,
    }

    settings = settings_from_form(form)

    assert settings == BacktestSettings(
        asset="eth",
        duration="15m",
        start_ts=utc_ts(date(2026, 9, 1)),
        end_ts=utc_ts(date(2026, 9, 15)),
        tfs=("3m", "15m"),
        rule="atleast",
        rule_n=2,
        mid=MidReactionCfg(
            kinds=frozenset({"EQ", "FCL"}),
            touch="band",
            close_rule="outside_band",
            direction="continuation",
        ),
        po3=243,
        dr_width="Auto",
        stake=25.0,
        premium=0.02,
        price_cap=0.9,
        sessions=frozenset({"NY", "London"}),
        hours=frozenset({9, 10}),
        weekdays=frozenset({0, 4}),
        holdout_frac=0.4,
        mode="intrabar",
        max_minute=5,
    )


def test_settings_from_form_keeps_dr_width_when_po3_is_auto():
    form = {**default_form(TODAY), "po3": "Auto", "dr_width": "Widest (×9)"}

    settings = settings_from_form(form)

    assert settings.po3 == "Auto"
    assert settings.dr_width == "Widest (×9)"


def test_settings_from_form_drops_rule_n_unless_rule_is_atleast():
    form = {**default_form(TODAY), "tfs": ["1m", "5m"], "rule": "all", "rule_n": 2}

    settings = settings_from_form(form)

    assert settings.rule == "all"
    assert settings.rule_n == 1


def test_settings_from_form_orders_and_dedupes_timeframes():
    a = settings_from_form({**default_form(TODAY), "tfs": ["5m", "1m", "5m"]})
    b = settings_from_form({**default_form(TODAY), "tfs": ["1m", "5m"]})

    assert a.tfs == ("1m", "5m")
    assert a.settings_hash() == b.settings_hash()


def test_settings_from_form_reads_numeric_po3_text():
    settings = settings_from_form({**default_form(TODAY), "po3": "81"})

    assert settings.po3 == 81
    assert isinstance(settings.po3, int)


def test_settings_from_form_treats_empty_or_complete_filters_as_no_filter():
    form = {
        **default_form(TODAY),
        "sessions": ["Asia", "London", "NY", "none"],
        "hours": list(range(24)),
        "weekdays": [],
    }

    settings = settings_from_form(form)

    assert settings.sessions is None
    assert settings.hours is None
    assert settings.weekdays is None


def test_settings_from_form_maps_mode():
    after_close = settings_from_form({**default_form(TODAY), "max_minute": 3})
    ignored = settings_from_form({**default_form(TODAY), "mode": "after_close", "max_minute": 1})
    intrabar = settings_from_form({**default_form(TODAY), "mode": "intrabar", "max_minute": 3})

    assert (after_close.mode, after_close.max_minute) == ("after_close", None)
    assert (intrabar.mode, intrabar.max_minute) == ("intrabar", 3)
    assert after_close.settings_hash() == ignored.settings_hash() != intrabar.settings_hash()


def test_settings_from_form_maps_smt_fields():
    form = {
        **default_form(TODAY),
        "signal": "confluence",
        "smt_tfs": ["5m", "1m", "5m"],
        "smt_rule": "atleast",
        "smt_rule_n": 2,
        "smt_cycles": ["W", "30M"],
        "smt_state": "on_chart",
        "smt_min_corr": 2,
        "smt_tol_pct": 0.25,
        "confluence_k": 3,
    }

    settings = settings_from_form(form)

    assert settings == BacktestSettings(
        asset="btc",
        duration="5m",
        start_ts=utc_ts(date(2026, 10, 14)),
        end_ts=utc_ts(date(2026, 10, 21)),
        signal="confluence",
        smt=SmtCfg(cycles=frozenset({"30M", "W"}), state="on_chart", min_corr=2, tol_pct=0.25),
        smt_tfs=("1m", "5m"),
        smt_rule="atleast",
        smt_rule_n=2,
        confluence_k=3,
    )


@pytest.mark.parametrize(
    "kind, n, kept_n",
    [("momentum", 2, 2), ("mean_reversion", 3, 3), ("up", 2, 1), ("down", 2, 1), ("drift", 2, 1)],
)
def test_settings_from_form_maps_the_baseline_and_keeps_n_only_where_it_counts(kind, n, kept_n):
    form = {**default_form(TODAY), "signal": "baseline", "baseline": kind, "baseline_n": n}

    settings = settings_from_form(form)

    assert (settings.signal, settings.baseline, settings.baseline_n) == ("baseline", kind, kept_n)


@pytest.mark.parametrize(
    "kind, n",
    [("up", 1), ("down", 1), ("momentum", 3), ("mean_reversion", 2), ("drift", 1)],
)
def test_form_from_settings_round_trips_every_baseline_kind(kind, n):
    base_form = default_form(TODAY)
    original = settings_from_form(
        {**base_form, "signal": "baseline", "baseline": kind, "baseline_n": n}
    )

    form = form_from_settings(original, base_form)

    assert (form["signal"], form["baseline"], form["baseline_n"]) == ("baseline", kind, n)
    assert settings_from_form(form) == original


@pytest.mark.parametrize(
    "fill, kept",
    [
        ("next_quote", {"max_wait_s": 30, "fill_window_s": 10}),
        ("trades", {"max_wait_s": 90, "fill_window_s": 15}),
        ("last_quote", {"max_wait_s": 90, "fill_window_s": 10}),
    ],
)
def test_form_from_settings_round_trips_every_fill(fill, kept):
    base_form = default_form(TODAY)
    original = settings_from_form(
        {**base_form, "fill": fill, "latency_s": 4, "max_wait_s": 30, "fill_window_s": 15}
    )

    form = form_from_settings(original, base_form)

    assert (form["fill"], form["latency_s"]) == (fill, 4)
    assert (original.max_wait_s, original.fill_window_s) == tuple(kept.values())
    assert settings_from_form(form) == original


def test_form_from_settings_holds_a_strategy_finder_row_with_real_trades():
    base_form = default_form(TODAY)
    row = replace(
        settings_from_form(base_form), fill="trades", latency_s=5, fill_window_s=20
    )

    form = form_from_settings(row, base_form)

    assert (form["fill"], form["latency_s"], form["fill_window_s"]) == ("trades", 5, 20)
    assert settings_from_form(form) == row


def test_default_form_has_every_gate_off():
    form = default_form(TODAY)

    assert (form["trend_filter"], form["vol_filter"]) == ("off", "off")
    assert (form["min_strength"], form["first_touch_only"]) == (0.0, False)


def test_settings_from_form_maps_the_gates_of_a_mid_signal():
    form = {
        **default_form(TODAY), "trend_filter": "against", "vol_filter": "mid",
        "min_strength": 0.5, "first_touch_only": True,
    }  # fmt: skip

    settings = settings_from_form(form)

    assert (settings.trend_filter, settings.vol_filter) == ("against", "mid")
    assert (settings.min_strength, settings.first_touch_only) == (0.5, True)


@pytest.mark.parametrize("signal", ["smt", "baseline"])
def test_settings_from_form_ignores_the_a_gates_of_a_signal_that_does_not_read_a(signal):
    form = {
        **default_form(TODAY), "signal": signal, "trend_filter": "with", "vol_filter": "high",
        "min_strength": 0.5, "first_touch_only": True,
    }  # fmt: skip

    settings = settings_from_form(form)

    assert (settings.trend_filter, settings.vol_filter) == ("with", "high")
    assert (settings.min_strength, settings.first_touch_only) == (0.0, False)


def test_form_from_settings_holds_a_strategy_finder_row_with_sampled_gates():
    base_form = default_form(TODAY)
    row = replace(
        settings_from_form(base_form),
        trend_filter="with", vol_filter="high", min_strength=0.25, first_touch_only=True,
    )  # fmt: skip

    form = form_from_settings(row, base_form)

    assert (form["trend_filter"], form["vol_filter"]) == ("with", "high")
    assert (form["min_strength"], form["first_touch_only"]) == (0.25, True)
    assert settings_from_form(form) == row


@pytest.mark.parametrize("signal", ["smt", "baseline"])
def test_form_from_settings_holds_the_gates_every_signal_has(signal):
    base_form = default_form(TODAY)
    row = replace(
        settings_from_form({**base_form, "signal": signal}),
        trend_filter="against", vol_filter="low",
    )

    form = form_from_settings(row, base_form)

    assert settings_from_form(form) == row


def test_shown_keys_offer_the_a_gates_only_to_the_signals_that_read_a():
    for signal, shown in (("mid", True), ("confluence", True), ("smt", False), ("baseline", False)):
        keys = shown_keys({**default_form(TODAY), "signal": signal})

        assert ({"min_strength", "first_touch_only"} <= keys) is shown
        assert {"trend_filter", "vol_filter"} <= keys


BUILTIN_PRESETS = list_presets(BUILTIN_DIR)[0]


@pytest.mark.parametrize("preset", BUILTIN_PRESETS, ids=lambda p: p.name)
def test_form_from_settings_round_trips_every_builtin_preset(preset):
    form = {**default_form(TODAY), "asset": "eth", "duration": "15m", "holdout_pct": 40}
    base = settings_from_form(form)
    wanted = apply_preset(preset, base)

    again = form_from_settings(wanted, form)

    assert settings_from_form(again) == wanted
    assert {key: again[key] for key in ("asset", "duration", "holdout_pct")} == {
        "asset": "eth", "duration": "15m", "holdout_pct": 40
    }  # fmt: skip


def test_builtin_presets_are_all_there():
    assert len(BUILTIN_PRESETS) == 8


def test_form_from_settings_takes_the_range_and_market_from_the_base_form():
    base_form = {
        **default_form(TODAY), "asset": "sol", "start_date": date(2026, 1, 1),
        "end_date": date(2026, 2, 1), "holdout_pct": 20,
    }  # fmt: skip
    wanted = BacktestSettings(asset="btc", duration="5m", start_ts=5, end_ts=9, holdout_frac=0.5)

    form = form_from_settings(wanted, base_form)

    assert form["asset"] == "sol"
    assert (form["start_date"], form["end_date"]) == (date(2026, 1, 1), date(2026, 2, 1))
    assert form["holdout_pct"] == 20


def test_form_from_settings_holds_filters_and_intrabar_settings():
    wanted = BacktestSettings(
        asset="btc", duration="15m", start_ts=0, end_ts=1, mode="intrabar", max_minute=7,
        sessions=frozenset({"NY"}), hours=frozenset({9, 3}), weekdays=frozenset({4, 0}),
        mid=MidReactionCfg(kinds=frozenset({"EQ"})), po3=243, tfs=("3m", "15m"),
        rule="atleast", rule_n=2,
    )  # fmt: skip

    form = form_from_settings(wanted, {**default_form(TODAY), "duration": "15m"})

    assert (form["sessions"], form["hours"], form["weekdays"]) == (["NY"], [3, 9], [0, 4])
    assert (form["mode"], form["max_minute"], form["po3"], form["kinds"]) == (
        "intrabar", 7, 243, ["EQ"]
    )  # fmt: skip
    assert settings_from_form(form) == replace(
        wanted, start_ts=settings_from_form(form).start_ts, end_ts=settings_from_form(form).end_ts
    )


def differing(name: str) -> str:
    """The error names this field exactly: "tfs" must not match "smt_tfs"."""
    return rf"differing in: \[(?:'\w+', )*'{name}'(?:, '\w+')*\]"


def hidden_section(name: str) -> str:
    return differing(name) + rf".*hides always reads as its defaults: .*'{name}'"


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"po3": 100}, "po3 100 is not one of"),
        ({"rule": "most"}, "rule 'most' is not one of"),
        ({"sessions": frozenset({"Mars"})}, r"sessions \['Mars'\] are not among"),
        ({"hours": frozenset({24})}, r"hours \[24\] are not among"),
        ({"stake": 0.5}, "stake 0.5 is outside"),
        ({"price_cap": 1.0}, "price_cap 1.0 is outside"),
        ({"smt": SmtCfg(min_corr=4)}, "smt_min_corr 4 is outside"),
        ({"tfs": ("1h",)}, "longer than the 5m market window"),
        # the A gates read A: a signal that does not read it hides them
        ({"signal": "smt", "min_strength": 0.5}, hidden_section("min_strength")),
        ({"signal": "baseline", "first_touch_only": True}, hidden_section("first_touch_only")),
        ({"max_minute": 3}, differing("max_minute")),
        ({"dr_width": "Wider (×3)", "po3": 81}, differing("dr_width")),
        ({"sessions": frozenset({"Asia", "London", "NY", "none"})}, differing("sessions")),
        # a section the signal hides reads as its defaults
        ({"smt": SmtCfg(min_corr=2)}, hidden_section("smt")),
        ({"confluence_k": 2}, hidden_section("confluence_k")),
        ({"signal": "smt", "tfs": ("1m", "5m")}, hidden_section("tfs")),
        ({"signal": "smt", "mid": MidReactionCfg(touch="band")}, hidden_section("mid")),
        ({"signal": "smt", "po3": 81}, hidden_section("po3")),
        ({"signal": "baseline", "baseline": "up", "baseline_n": 3}, hidden_section("baseline_n")),
        ({"baseline": "up"}, hidden_section("baseline")),
        ({"rule_n": 2}, hidden_section("rule_n")),
    ],
    ids=lambda value: value if isinstance(value, str) and len(value) < 30 else None,
)
def test_form_from_settings_refuses_what_the_sidebar_cannot_hold(changes, message):
    wanted = replace(BacktestSettings(asset="btc", duration="5m", start_ts=0, end_ts=1), **changes)

    with pytest.raises(ValueError, match=message):
        form_from_settings(wanted, default_form(TODAY))


def test_form_from_settings_reads_an_intrabar_max_minute_of_none_as_the_durations_default():
    wanted = BacktestSettings(
        asset="btc", duration="15m", start_ts=0, end_ts=1, mode="intrabar", max_minute=None
    )

    form = form_from_settings(wanted, {**default_form(TODAY), "duration": "15m"})

    assert form["max_minute"] == default_max_minute("15m")
    assert settings_from_form(form).max_minute == default_max_minute("15m")


def test_default_form_starts_on_the_momentum_baseline_of_one_window():
    assert default_form(TODAY)["baseline"] == "momentum"
    assert default_form(TODAY)["baseline_n"] == 1


def test_settings_from_form_decides_a_baseline_after_close_whatever_the_mode_says():
    form = {**default_form(TODAY), "signal": "baseline", "mode": "intrabar", "max_minute": 3}

    settings = settings_from_form(form)

    assert (settings.mode, settings.max_minute) == ("after_close", None)


def test_settings_from_form_ignores_the_baseline_choice_of_other_signals():
    mid = settings_from_form(default_form(TODAY))
    other = settings_from_form({**default_form(TODAY), "baseline": "drift", "baseline_n": 4})

    assert other == mid
    assert other.settings_hash() == mid.settings_hash()


def test_settings_from_form_needs_no_smt_cycle_for_a_baseline():
    settings = settings_from_form({**default_form(TODAY), "signal": "baseline", "smt_cycles": []})

    assert settings.signal == "baseline"


@pytest.mark.parametrize("signal", ["smt", "confluence"])
def test_settings_from_form_maps_intrabar_mode_for_every_signal(signal):
    form = {**default_form(TODAY), "mode": "intrabar", "max_minute": 3, "signal": signal}

    settings = settings_from_form(form)

    assert (settings.mode, settings.max_minute, settings.signal) == ("intrabar", 3, signal)


def test_settings_from_form_drops_confluence_k_in_intrabar_mode():
    form = {**default_form(TODAY), "mode": "intrabar", "signal": "confluence"}

    with_k = settings_from_form({**form, "confluence_k": 3})
    without = settings_from_form(form)
    after_close = settings_from_form({**form, "mode": "after_close", "confluence_k": 3})

    assert with_k.confluence_k == 0
    assert with_k.settings_hash() == without.settings_hash()
    assert after_close.confluence_k == 3


def test_settings_from_form_drops_smt_rule_n_unless_the_smt_rule_is_atleast():
    form = {**default_form(TODAY), "smt_tfs": ["1m", "5m"], "smt_rule": "all", "smt_rule_n": 2}

    settings = settings_from_form(form)

    assert settings.smt_rule == "all"
    assert settings.smt_rule_n == 1


def test_settings_from_form_hashes_equal_smt_choices_equally():
    a = settings_from_form(
        {**default_form(TODAY), "smt_tfs": ["5m", "1m"], "smt_cycles": ["W", "30M"]}
    )
    b = settings_from_form(
        {**default_form(TODAY), "smt_tfs": ["1m", "5m", "1m"], "smt_cycles": ["30M", "W"]}
    )

    assert a.settings_hash() == b.settings_hash()


@pytest.mark.parametrize("duration, minute", [("5m", 2), ("15m", 7), ("1h", 30)])
def test_settings_from_form_defaults_the_minute_to_half_the_window(duration, minute):
    form = {**default_form(TODAY), "mode": "intrabar", "duration": duration, "tfs": ["1m"]}

    settings = settings_from_form(form)

    assert settings.max_minute == minute


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"end_date": date(2026, 10, 14)}, "end date"),
        ({"end_date": date(2026, 10, 1)}, "end date"),
        ({"tfs": []}, "at least one timeframe"),
        ({"tfs": ["15m"]}, "longer than"),
        ({"tfs": ["2m"]}, "unsupported timeframe"),
        ({"rule": "atleast", "rule_n": 2}, "cannot exceed"),
        ({"mode": "sideways"}, "unknown mode"),
        ({"mode": "intrabar", "max_minute": 0}, "between 1 and 4"),
        ({"mode": "intrabar", "max_minute": 5}, "between 1 and 4"),
        ({"signal": "sideways"}, "unknown signal"),
        ({"smt_tfs": []}, "at least one SMT timeframe"),
        ({"smt_tfs": ["15m"]}, "SMT timeframe 15m is longer than"),
        ({"smt_tfs": ["2m"]}, "unsupported SMT timeframe"),
        ({"smt_rule": "atleast", "smt_rule_n": 2}, "cannot exceed the number of selected SMT"),
        ({"signal": "smt", "smt_cycles": []}, "at least one SMT cycle"),
        ({"signal": "confluence", "smt_cycles": []}, "at least one SMT cycle"),
        ({"smt_cycles": ["Z9"]}, "unknown cycles"),
        ({"smt_state": "stale"}, "unknown state"),
        ({"smt_min_corr": 0}, "min_corr"),
        ({"smt_tol_pct": -0.1}, "tol_pct"),
        ({"confluence_k": -1}, "confluence_k"),
        ({"signal": "baseline", "baseline": "sideways"}, "unknown baseline"),
        ({"signal": "baseline", "baseline_n": 0}, "baseline_n"),
    ],
)
def test_settings_from_form_rejects_unusable_forms(changes, message):
    form = {**default_form(TODAY), **changes}

    with pytest.raises(ValueError, match=message):
        settings_from_form(form)


# --- the app -------------------------------------------------------------------------------


def run_log(cache_dir: Path) -> Path:
    return cache_dir / "run-log" / "runs.jsonl"


def open_app(monkeypatch, cache_dir: Path, **session) -> AppTest:
    """The app on a cache dir, with its jobs and presets below it, never the developer's own.

    session presets widget values before the first run.
    """
    monkeypatch.setenv("PO3BT_CACHE", str(cache_dir))
    monkeypatch.setenv("PO3BT_RUNLOG", str(run_log(cache_dir)))
    monkeypatch.setenv("PO3BT_JOBS", str(cache_dir / "jobs"))
    monkeypatch.setenv("PO3BT_REPORTS", str(cache_dir / "reports"))
    strategies = cache_dir / "strategies"
    if not strategies.exists():
        shutil.copytree(BUILTIN_DIR, strategies)
    monkeypatch.setenv(STRATEGIES_ENV, str(strategies))
    at = AppTest.from_file(APP, default_timeout=120)
    for key, value in session.items():
        at.session_state[key] = value
    return at.run()


def widget(elements, label: str):
    matches = [element for element in elements if element.label == label]
    assert len(matches) == 1, f"{label!r}: {[element.label for element in elements]}"
    return matches[0]


def texts(elements) -> list[str]:
    return [element.value for element in elements]


def run_button(at: AppTest):
    at.sidebar.checkbox(key="allow_partial").set_value(True)
    return at.sidebar.button(key="run")


def strict_run_button(at: AppTest):
    return at.sidebar.button(key="run")


def fixture_form(cache_dir: Path, correlates: bool = False, **changes) -> BacktestSettings:
    """The synthetic cache's settings widened to the whole fixture day, as the sidebar sets them.

    The app prices by the form's default fill, next_quote.
    """
    fixture = build_synthetic_cache(cache_dir, correlates=correlates)
    return replace(
        fixture,
        start_ts=utc_ts(FIXTURE_DAY),
        end_ts=utc_ts(FIXTURE_DAY + timedelta(days=1)),
        **{"fill": "next_quote", **changes},
    )


def set_fixture_range(at: AppTest, holdout_pct: int = 30) -> AppTest:
    widget(at.sidebar.date_input, "Start date (UTC)").set_value(FIXTURE_DAY)
    widget(at.sidebar.date_input, "End date (UTC, exclusive)").set_value(
        FIXTURE_DAY + timedelta(days=1)
    )
    widget(at.sidebar.selectbox, "PO3 number").select(81)
    widget(at.sidebar.slider, "Holdout (% of the range)").set_value(holdout_pct)
    return at


def metrics(at: AppTest) -> dict[str, str]:
    return {metric.label: metric.value for metric in at.metric}


# the 4-of-12 synthetic cache: the page's banner and the Health panel's coverage error
COVERAGE_ERROR = re.compile(r"Only [\d.]+% of the range's windows are synced \(minimum 95%\)\.")


def real_errors(at: AppTest) -> list[str]:
    # the errors of the page, without the Health coverage error of the 4-of-12 synthetic cache
    return [text for text in texts(at.error) if not COVERAGE_ERROR.fullmatch(text)]


def main_notes(at: AppTest) -> list[str]:
    # the warnings and subheaders of the main area, top to bottom
    return [node.value for node in at.main if node.type in ("warning", "subheader")]


def test_app_start_asks_for_a_run_and_has_no_exception(monkeypatch, tmp_path):
    page_titles = []
    set_page_config = st.set_page_config

    def spy(*args, **kwargs):
        page_titles.append(kwargs.get("page_title"))
        return set_page_config(*args, **kwargs)

    monkeypatch.setattr(st, "set_page_config", spy)

    at = open_app(monkeypatch, tmp_path)

    assert not at.exception
    assert not at.metric
    assert run_button(at).disabled is False
    assert [title.value for title in at.title] == ["PO3 Polymarket backtest"]
    assert page_titles == ["PO3 Polymarket backtest"]


def test_app_run_on_synthetic_cache_shows_split_metrics_of_the_engine(monkeypatch, tmp_path):
    settings = fixture_form(tmp_path, holdout_frac=0.5)
    expected = split_summary(run_backtest(settings, tmp_path).bets)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at, holdout_pct=50)

    run_button(at).click().run()

    assert not at.exception
    shown = metrics(at)
    assert "Holdout win rate" in shown
    assert shown["Holdout n"] == str(expected["holdout"]["n"]) == "3"
    assert shown["Holdout win rate"] == "33.3%"  # next_quote: WIN wins, NO_PRICE and LOSS lose
    assert shown["Holdout break-even"] == f"{expected['holdout']['break_even'] * 100:.1f}%"
    pnl = expected["holdout"]["pnl"]
    assert shown["Holdout PnL"] == (f"${pnl:,.2f}" if pnl >= 0 else f"-${-pnl:,.2f}")
    assert shown["In-sample n"] == "0"
    assert shown["In-sample win rate"] == "n/a"
    assert shown["In-sample p-value"] == "n/a"


@pytest.fixture(autouse=True)
def features_find_their_warm_up_in_the_fixture(monkeypatch):
    """The features read candles from before the first bet, which the synthetic cache lacks and
    the network would have to give: ask for the fixture's own range only."""
    real = features.load_1m
    monkeypatch.setattr(
        "po3bt.stats.features.load_1m",
        lambda symbol, start, end, cache: real(symbol, max(start, MONTH_START_TS), end, cache),
    )


def run_fixture(monkeypatch, tmp_path) -> AppTest:
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    run_button(at).click().run()
    return at


def test_app_run_shows_the_health_panel_first_with_the_coverage_error(monkeypatch, tmp_path):
    at = run_fixture(monkeypatch, tmp_path)

    assert not at.exception
    assert [subheader.value for subheader in at.subheader][0] == "Health"
    first_error = texts(at.error)[0]
    assert first_error.startswith("Only ") and "minimum 95%" in first_error


def test_app_run_on_a_range_with_no_closed_window_says_so_instead_of_asking_for_a_sync(
    monkeypatch, tmp_path
):
    at = open_app(monkeypatch, tmp_path)
    tomorrow = datetime.now(timezone.utc).date() + timedelta(days=1)
    widget(at.sidebar.date_input, "End date (UTC, exclusive)").set_value(
        tomorrow + timedelta(days=1)
    )
    widget(at.sidebar.date_input, "Start date (UTC)").set_value(tomorrow)
    at.run()

    at.sidebar.button(key="run").click().run()

    assert not at.exception
    assert texts(at.error) == ["No window of this range has closed yet."]


def test_app_run_has_a_diagnostics_tab_with_the_accuracy_conditions_and_horizon(
    monkeypatch, tmp_path
):
    at = run_fixture(monkeypatch, tmp_path)

    assert not at.exception
    assert {"Results", "Diagnostics"} <= {tab.label for tab in at.tabs}
    assert {"Accuracy", "Conditions", "Horizon"} <= {s.value for s in at.subheader}
    assert any(label.startswith("Accuracy hit rate") for label in metrics(at))
    frames = [element.value for element in at.dataframe]
    conditions = next(frame for frame in frames if "Stands out" in frame.columns)
    assert conditions["Group"].map(type).eq(str).all()
    horizon = next(frame for frame in frames if "Hit rate (%)" in frame.columns
                   and "Stands out" not in frame.columns)
    assert list(horizon.columns) == ["k (1 = the bet's own window)", "n", "Hit rate (%)"]
    assert "In-sample (before the holdout)" in texts(at.caption)


def test_app_run_without_the_candles_for_the_features_still_shows_the_run(monkeypatch, tmp_path):
    def offline(*args, **kwargs):
        raise requests.exceptions.ConnectionError("offline (test)")

    monkeypatch.setattr("po3bt.stats.features.load_1m", offline)

    at = run_fixture(monkeypatch, tmp_path)

    assert not at.exception
    assert "Could not load candles" not in " ".join(texts(at.error))
    assert metrics(at)["In-sample n"] == "3"
    assert any("Some diagnostics are missing" in text and "offline (test)" in text
               for text in texts(at.warning))
    assert len(list((tmp_path / "reports").glob("*.md"))) == 1


def test_app_run_diagnostics_use_the_in_sample_bets_only(monkeypatch, tmp_path):
    seen = []
    real = diagnostics.condition_table

    def spy(bets):
        seen.append(bets)
        return real(bets)

    monkeypatch.setattr(diagnostics, "condition_table", spy)

    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at, holdout_pct=20)
    widget(at.sidebar.date_input, "Start date (UTC)").set_value(FIXTURE_DAY - timedelta(days=1))
    widget(at.sidebar.date_input, "End date (UTC, exclusive)").set_value(
        FIXTURE_DAY + timedelta(days=1)
    )
    at.run()

    run_button(at).click().run()

    assert not at.exception
    run = at.session_state["last_run"]
    assert run["result"].bets["holdout"].all()  # the three bets all fall in the holdout
    (bets,) = seen
    assert bets.empty  # so the diagnostics saw none of them
    assert run["analysis"]["accuracy"]["n"] == 0


def test_app_run_a_features_failure_is_noted_in_health_and_the_report(monkeypatch, tmp_path):
    def damaged(*args, **kwargs):
        raise zipfile.BadZipFile("bad candle zip")

    monkeypatch.setattr("po3bt.stats.features.load_1m", damaged)

    at = run_fixture(monkeypatch, tmp_path)

    assert not at.exception
    assert any(text.startswith("Features unavailable: BadZipFile") for text in texts(at.warning))
    (report,) = (tmp_path / "reports").glob("*.md")
    assert "Features unavailable: BadZipFile" in report.read_text(encoding="utf-8")


def test_app_run_keeps_both_reasons_when_the_features_and_the_tables_fail(monkeypatch, tmp_path):
    def damaged(*args, **kwargs):
        raise zipfile.BadZipFile("bad candle zip")

    def broken(bets):
        raise ValueError("cannot build the table")

    monkeypatch.setattr("po3bt.stats.features.load_1m", damaged)
    monkeypatch.setattr(diagnostics, "condition_table", broken)

    at = run_fixture(monkeypatch, tmp_path)

    assert not at.exception
    assert at.session_state["last_run"]["analysis"]["problem"] == (
        "BadZipFile: bad candle zip; ValueError: cannot build the table"
    )
    assert (
        "Features unavailable: BadZipFile: bad candle zip; ValueError: cannot build the table."
        in texts(at.warning)
    )


@pytest.mark.parametrize("fill_delay", [True, False])
def test_app_late_fill_note_is_left_to_health_when_it_flags_the_fill_delay(
    monkeypatch, tmp_path, fill_delay
):
    note = "60.0% of bets were filled more than 60 s after the decision (test note)."
    monkeypatch.setattr("po3bt.ui_model.fill_note", lambda bets, fill: note)
    real_checks = health.health_checks

    def with_fill_delay(*args, **kwargs):
        checks = real_checks(*args, **kwargs)
        flagged = health.Check("warning", "fill_delay", "late fills (test check)")
        return [*checks, flagged] if fill_delay else checks

    monkeypatch.setattr("po3bt.stats.health.health_checks", with_fill_delay)

    at = run_fixture(monkeypatch, tmp_path)

    assert not at.exception
    assert ("late fills (test check)" in texts(at.warning)) is fill_delay
    assert (note in texts(at.info)) is not fill_delay


def test_app_run_a_failing_diagnostics_table_does_not_stop_the_run(monkeypatch, tmp_path):
    def broken(bets):
        raise ValueError("cannot build the table")

    monkeypatch.setattr(diagnostics, "condition_table", broken)

    at = run_fixture(monkeypatch, tmp_path)

    assert not at.exception
    assert metrics(at)["In-sample n"] == "3"
    assert any("cannot build the table" in text for text in texts(at.warning))
    assert len(list((tmp_path / "reports").glob("*.md"))) == 1


def test_app_run_report_write_failure_warns_and_keeps_the_run(monkeypatch, tmp_path):
    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(run_report, "write_run_report", broken)

    at = run_fixture(monkeypatch, tmp_path)

    assert not at.exception
    assert any("Could not write the run report: disk full" in t for t in texts(at.warning))
    assert metrics(at)["In-sample n"] == "3"
    assert not [b for b in at.get("download_button") if b.proto.label == "Download report"]
    (entry,) = [json.loads(line) for line in run_log(tmp_path).read_text().splitlines()]
    assert "report" not in entry


def test_app_run_unreadable_report_shows_no_download(monkeypatch, tmp_path):
    at = run_fixture(monkeypatch, tmp_path)
    (report,) = (tmp_path / "reports").glob("*.md")
    report.unlink()

    at.run()

    assert not at.exception
    assert any(text.startswith("The report cannot be read") for text in texts(at.caption))
    assert not [b for b in at.get("download_button") if b.proto.label == "Download report"]


def test_app_rerunning_the_page_after_a_run_writes_no_new_report(monkeypatch, tmp_path):
    at = run_fixture(monkeypatch, tmp_path)

    at.run()
    at.radio(key="breakdown_sample").set_value("All")
    at.run()

    assert len(list((tmp_path / "reports").glob("*.md"))) == 1
    assert len(run_log(tmp_path).read_text().splitlines()) == 1


def test_app_run_writes_a_report_and_logs_its_path(monkeypatch, tmp_path):
    at = run_fixture(monkeypatch, tmp_path)

    (report,) = (tmp_path / "reports").glob("*.md")
    assert not at.exception
    assert os.environ["PO3BT_REPORTS"] == str(tmp_path / "reports")
    assert report.read_text(encoding="utf-8").startswith("# Backtest run ")
    assert any(f"Report: {report}" in text for text in texts(at.caption))
    assert [button.proto.label for button in at.get("download_button")] == [
        "Download report", "Download trades (CSV)"
    ]
    (entry,) = [json.loads(line) for line in run_log(tmp_path).read_text().splitlines()]
    assert entry["report"] == str(report)


def test_app_run_pipeline_runs_features_then_diagnostics_then_health_then_report(
    monkeypatch, tmp_path
):
    calls = []

    def spy(module, name):
        real = getattr(module, name)

        def wrapper(*args, **kwargs):
            calls.append(name)
            return real(*args, **kwargs)

        monkeypatch.setattr(module, name, wrapper)

    spy(features, "add_features")
    spy(diagnostics, "condition_table")
    spy(health, "health_checks")
    spy(run_report, "write_run_report")

    at = run_fixture(monkeypatch, tmp_path)

    assert not at.exception
    assert calls == ["add_features", "condition_table", "health_checks", "write_run_report"]


def test_app_run_puts_the_bets_in_the_in_sample_column_by_default(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()

    assert not at.exception
    shown = metrics(at)
    assert shown["In-sample n"] == "3"
    assert shown["In-sample win rate"] == "33.3%"
    assert shown["Holdout n"] == "0"
    assert shown["Holdout win rate"] == "n/a"


def test_app_run_shows_the_fixed_holdout_caption_under_the_tiles(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()

    assert HOLDOUT_NOTE in texts(at.caption)


def test_app_run_with_a_range_without_markets_says_no_bets(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)

    run_button(at).click().run()

    assert not at.exception
    assert "No bets in this range" in texts(at.info)
    assert not at.metric


def test_app_run_without_any_synced_data_says_no_bets(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)

    run_button(at).click().run()

    assert not at.exception
    assert "No bets in this range" in texts(at.info)


def test_app_run_counts_the_configurations_tried_and_logs_every_run(monkeypatch, tmp_path):
    settings = fixture_form(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()
    run_button(at).click().run()

    assert not at.exception
    assert "configurations tried on overlapping data: 1" in texts(at.info)
    assert not real_errors(at)
    log = run_log(tmp_path).read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["hash"] for line in log] == [settings.settings_hash()] * 2
    assert not (tmp_path / "runs").exists()  # the run log is no longer kept in the cache


@pytest.mark.parametrize("earlier, red", [(19, False), (20, True), (40, True)])
def test_app_run_shows_a_red_banner_only_after_more_than_twenty_configurations(
    monkeypatch, tmp_path, earlier, red
):
    settings = fixture_form(tmp_path)
    for stake in range(11, 11 + earlier):
        runlog.append(run_log(tmp_path), replace(settings, stake=float(stake)), {})
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()

    assert not at.exception
    banner = f"configurations tried on overlapping data: {earlier + 1}"
    assert any(banner in text for text in texts(at.error)) is red
    assert any(banner in text for text in texts(at.info)) is not red


def test_app_reruns_the_backtest_only_when_the_settings_change(monkeypatch, tmp_path):
    calls = []

    def counting_run_backtest(settings, cache_dir):
        calls.append(settings.settings_hash())
        return run_backtest(settings, cache_dir)

    monkeypatch.setattr("po3bt.sim.backtest.run_backtest", counting_run_backtest)
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()
    run_button(at).click().run()
    assert len(calls) == 1

    widget(at.sidebar.number_input, "Stake ($)").set_value(20.0)
    at.run()
    run_button(at).click().run()

    assert not at.exception
    assert len(calls) == 2
    assert len(set(calls)) == 2


def use_daily_candles_for_today(cache_dir: Path, monkeypatch, today: datetime) -> list:
    """Make the synthetic month the current one: candles in daily files, the network down.

    load_1m reads daily files for the current UTC month and asks Binance for today's partial
    day, so a range ending at today's midnight must never need that request. Returns the list
    that records every attempted network call.
    """
    monthly = one_minute_path(cache_dir)
    candles = pd.read_parquet(monthly)
    monthly.unlink()
    daily = cache_dir / "binance" / "BTCUSDT" / "daily"
    daily.mkdir(parents=True)
    for day in range(1, today.day):
        first = utc_ts(date(today.year, today.month, day))
        in_day = candles[(candles["ts"] >= first) & (candles["ts"] < first + 86400)]
        in_day.to_parquet(daily / f"{today.year}-{today.month:02d}-{day:02d}.parquet", index=False)

    network_calls = []

    def offline(*args, **kwargs):
        network_calls.append((args, kwargs))
        raise requests.exceptions.ConnectionError("offline (test)")

    monkeypatch.setattr("po3bt.data.binance._utc_now", lambda: today)
    monkeypatch.setattr(requests, "get", offline)
    return network_calls


def test_app_run_on_a_range_ending_at_todays_midnight_needs_no_network(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    today = datetime(2025, 1, 4, 10, 0, tzinfo=timezone.utc)
    network_calls = use_daily_candles_for_today(tmp_path, monkeypatch, today)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()

    assert not at.exception
    assert real_errors(at) == []
    assert metrics(at)["In-sample n"] == "3"
    assert "Holdout win rate" in metrics(at)
    assert len(at.get("plotly_chart")) == 2
    assert network_calls == []
    log = run_log(tmp_path).read_text(encoding="utf-8").splitlines()
    assert len(log) == 1


def test_app_loads_candles_for_the_proxy_only_up_to_the_last_window_and_once_per_range(
    monkeypatch, tmp_path
):
    build_synthetic_cache(tmp_path)
    proxy_runs = []
    loads = []

    def counting_proxy(markets, df_1m, duration):
        proxy_runs.append(len(markets))
        return proxy_disagreement(markets, df_1m, duration)

    def recording_load(symbol, start_ts, end_ts, cache_dir):
        loads.append((start_ts, end_ts))
        return load_1m(symbol, start_ts, end_ts, cache_dir)

    monkeypatch.setattr("po3bt.stats.proxy.proxy_disagreement", counting_proxy)
    monkeypatch.setattr("po3bt.data.binance.load_1m", recording_load)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    range_start = utc_ts(FIXTURE_DAY)

    run_button(at).click().run()
    widget(at.sidebar.number_input, "Stake ($)").set_value(20.0)
    at.run()
    run_button(at).click().run()

    assert not at.exception
    assert proxy_runs == [4]
    assert [end for start, end in loads if start == range_start] == [START_TS + LOSS_OFFSET + 300]

    widget(at.sidebar.date_input, "End date (UTC, exclusive)").set_value(date(2025, 1, 5))
    at.run()
    run_button(at).click().run()

    assert not at.exception
    assert proxy_runs == [4, 4]


def test_app_keeps_the_last_results_and_flags_a_changed_sidebar(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    run_button(at).click().run()
    assert not any("sidebar differs" in text for text in texts(at.caption))

    widget(at.sidebar.number_input, "Stake ($)").set_value(20.0)
    at.run()

    assert metrics(at)["In-sample n"] == "3"
    assert any("sidebar differs" in text for text in texts(at.caption))


def test_app_at_least_rule_asks_for_n_up_to_the_selected_timeframes(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    assert not [n for n in at.sidebar.number_input if n.label.startswith("N ")]

    widget(at.sidebar.multiselect, "Timeframes").set_value(["1m", "3m", "5m"])
    widget(at.sidebar.selectbox, "Rule").select("atleast")
    at.run()

    n = widget(at.sidebar.number_input, "N (timeframes that must fire)")
    assert (n.min, n.max, n.value) == (1, 3, 2)
    assert not at.exception


def test_app_run_counts_configurations_on_overlapping_ranges_but_not_disjoint_ones(
    monkeypatch, tmp_path
):
    settings = fixture_form(tmp_path)
    next_day = (settings.end_ts, settings.end_ts + 86400)
    for stake in range(11, 40):
        disjoint = replace(settings, stake=float(stake), start_ts=next_day[0], end_ts=next_day[1])
        runlog.append(run_log(tmp_path), disjoint, {})
    for stake in range(40, 43):
        overlapping = replace(settings, stake=float(stake), end_ts=next_day[1], holdout_frac=0.5)
        runlog.append(run_log(tmp_path), overlapping, {})
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()

    assert "configurations tried on overlapping data: 4" in texts(at.info)
    assert not real_errors(at)


def test_app_run_keeps_counting_after_the_range_moves_by_a_day(monkeypatch, tmp_path):
    settings = fixture_form(tmp_path)
    for stake in range(11, 36):
        day_earlier = replace(
            settings,
            stake=float(stake),
            start_ts=settings.start_ts - 86400,
            end_ts=settings.end_ts - 86400 + 3600,
        )
        runlog.append(run_log(tmp_path), day_earlier, {})
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()

    assert any("configurations tried on overlapping data: 26" in text for text in texts(at.error))


def test_app_run_lists_the_skips_and_the_proxy_disagreement(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()

    assert not at.exception
    tables = [frame.value for frame in at.dataframe]
    outcomes = next(t for t in tables if "Outcome" in t.columns).set_index("Outcome")["Windows"]
    assert outcomes["Bet placed"] == 3  # next_quote prices NO_PRICE on its point after the open
    assert outcomes["Unresolved market"] == 1
    assert outcomes["No quote in time (max wait)"] == 0
    assert outcomes.sum() == 4
    assert outcomes["Fee schedule unknown"] == 0
    proxy = next(t for t in tables if "Resolved windows" in t.columns).set_index("Regime")
    assert proxy.loc["single-price", "Resolved windows"] == 3
    assert proxy.loc["single-price", "Binance disagrees"] == 1


def test_app_run_shows_the_coverage_of_the_range_and_warns_when_it_is_low(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()

    assert not at.exception
    captions = texts(at.caption)
    assert any("4 of the 288 windows in the range are stored (1.4%)" in t for t in captions)
    assert any("284 are missing" in text for text in captions)
    assert any("Every stored window lands in exactly one row" in text for text in captions)
    assert any(COVERAGE_ERROR.fullmatch(text) for text in texts(at.error))
    assert not any(text.startswith("Partial data") for text in texts(at.error))


def test_app_blocks_a_run_on_partial_data_unless_allowed(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    strict_run_button(at).click().run()

    assert not at.exception
    assert any("Only 1.3% of the range's windows are synced" in t for t in texts(at.error))
    assert not at.metric
    assert not [e for e in at.main if e.type == "expander"]
    assert "last_run" not in at.session_state
    assert not run_log(tmp_path).exists()


def test_app_runs_a_fully_stored_range_without_the_partial_data_box(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    day_start = utc_ts(FIXTURE_DAY)
    stored = load_markets(tmp_path, "btc", "5m")
    others = [
        synthetic_market(t0, outcome=-1)
        for t0 in range(day_start, day_start + 86400, 300)
        if t0 not in set(stored["start_ts"])
    ]
    save_markets(
        tmp_path, "btc", "5m", pd.concat([stored, markets_frame(others)], ignore_index=True)
    )
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    assert at.sidebar.checkbox(key="allow_partial").value is False

    strict_run_button(at).click().run()

    assert not at.exception
    assert not at.error
    assert at.metric
    assert "last_run" in at.session_state
    assert len(run_log(tmp_path).read_text().splitlines()) == 1


def test_app_run_anyway_on_partial_data_shows_the_results_and_the_banner(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()

    assert not at.exception
    assert at.metric
    assert any("Only 1.3% of the range's windows" in text for text in texts(at.error))
    assert not any(text.startswith("Partial data") for text in texts(at.error))
    expanders = [e for e in at.main if e.type == "expander"]
    assert [e.label for e in expanders] == ["Data coverage"]
    months = expanders[0].dataframe[0].value
    assert (months["Expected"].sum(), months["Stored"].sum()) == (288, 4)


def test_app_run_offers_one_breakdown_tab_per_dimension(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()

    labels = [tab.label for tab in at.tabs if tab.label not in ("Results", "Diagnostics")]
    assert labels == [
        "Timeframes", "Level kind", "Session", "Hour (NY)", "Weekday (NY)",
        "Regime", "Fee regime", "Entry price", "Signal", "SMT cycle", "Month",
    ]  # fmt: skip
    assert any("about 1 in 20" in text for text in texts(at.caption))


def test_app_run_draws_the_equity_curve_and_the_trade_drilldown(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()

    assert not at.exception
    assert len(at.get("plotly_chart")) == 2
    assert any("PO3 81" in text for text in texts(at.caption))
    assert len(widget(at.selectbox, "Trade").options) == 3
    assert [button.label for button in at.get("download_button")] == [
        "Download report", "Download trades (CSV)"
    ]


def test_app_drilldown_follows_the_chosen_trade_and_timeframe(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    widget(at.sidebar.multiselect, "Timeframes").set_value(["1m", "5m"])
    run_button(at).click().run()

    widget(at.selectbox, "Trade").select_index(1)
    at.run()
    widget(at.selectbox, "Timeframe for the bands").select("1m")
    at.run()

    assert not at.exception
    assert len(at.get("plotly_chart")) == 2
    assert any("1m grid" in text for text in texts(at.caption))


def test_app_timeframes_are_limited_to_the_market_duration(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    assert widget(at.sidebar.multiselect, "Timeframes").options == ["1m", "3m", "5m"]

    widget(at.sidebar.selectbox, "Duration").select("15m")
    at.run()
    assert widget(at.sidebar.multiselect, "Timeframes").options == ["1m", "3m", "5m", "15m"]

    widget(at.sidebar.selectbox, "Duration").select("1h")
    at.run()
    assert widget(at.sidebar.multiselect, "Timeframes").options == list(TF_SECONDS)
    assert not at.exception


def run_intrabar_fixture(monkeypatch, tmp_path) -> AppTest:
    build_synthetic_cache(tmp_path, intrabar=True)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    widget(at.sidebar.radio, "Decision mode").set_value("intrabar")
    at.run()
    run_button(at).click().run()
    return at


def trades_table(at: AppTest) -> pd.DataFrame:
    return next(frame.value for frame in at.dataframe if "Fill delay (s)" in frame.value.columns)


def test_app_decision_mode_radio_shows_the_minute_input_only_for_intrabar(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    mode = widget(at.sidebar.radio, "Decision mode")
    assert mode.options == ["After close", "Intrabar"]
    assert mode.value == "after_close"
    assert not [n for n in at.sidebar.number_input if n.label == MINUTE_LABEL]

    mode.set_value("intrabar")
    at.run()
    minute = widget(at.sidebar.number_input, MINUTE_LABEL)
    assert (minute.min, minute.max, minute.value) == (1, 4, 2)

    widget(at.sidebar.radio, "Decision mode").set_value("after_close")
    at.run()
    assert not [n for n in at.sidebar.number_input if n.label == MINUTE_LABEL]
    assert not at.exception


@pytest.mark.parametrize(
    "duration, last, default", [("5m", 4, 2), ("15m", 14, 7), ("1h", 59, 30)]
)
def test_app_minute_input_is_bounded_by_the_window_and_defaults_to_half_of_it(
    monkeypatch, tmp_path, duration, last, default
):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.selectbox, "Duration").select(duration)
    widget(at.sidebar.radio, "Decision mode").set_value("intrabar")

    at.run()

    minute = widget(at.sidebar.number_input, MINUTE_LABEL)
    assert (minute.min, minute.max, minute.value) == (1, last, default)
    assert not at.exception


def test_app_trades_table_shows_minute_and_fill_delay_after_close(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()

    assert not at.exception
    table = trades_table(at)
    assert table["Minute"].tolist() == [0, 0, 0]
    assert table["Fill delay (s)"].tolist() == [30, 10, 20]  # next_quote: after the decision
    assert table["Entry"].tolist() == pytest.approx([0.91, 0.51, 0.91])
    assert "SMT cycles" not in table.columns
    assert "Overlap" not in table.columns
    assert not texts(at.info) or not any("filled more than 60 s" in text for text in texts(at.info))


def test_app_intrabar_run_bets_at_the_decision_minute_on_the_next_quote_after_it(
    monkeypatch, tmp_path
):
    at = run_intrabar_fixture(monkeypatch, tmp_path)

    assert not at.exception
    assert metrics(at)["In-sample n"] == "3"
    table = trades_table(at)
    assert table["Minute"].tolist() == [2, 2, 2]
    assert table["Fill delay (s)"].tolist() == [30, 10, 10]
    assert table["Entry"].tolist() == pytest.approx([0.91, 0.51, 0.91])
    assert any("intrabar" in text for text in texts(at.caption))


def test_app_intrabar_drilldown_draws_a_vertical_line_at_the_decision_minute(
    monkeypatch, tmp_path
):
    at = run_intrabar_fixture(monkeypatch, tmp_path)

    assert not at.exception
    figure = json.loads(at.get("plotly_chart")[1].proto.spec)
    lines = [
        pd.Timestamp(shape["x0"])
        for shape in figure["layout"]["shapes"]
        if shape["type"] == "line" and shape["x0"] == shape["x1"]
    ]
    assert pd.Timestamp(START_TS + WIN_OFFSET + 120, unit="s") in lines
    assert any("Signal bar opened 14:45 UTC" in text for text in texts(at.caption))


# --- signals B (SMT) and C (confluence) -----------------------------------------------------

SMT_WIDGETS = {
    "multiselect": ["SMT timeframes", "SMT cycles"],
    "selectbox": ["SMT rule", "SMT state"],
    "number_input": ["Minimum correlates", "Tolerance (%)"],
}
MID_WIDGETS = {
    "multiselect": ["Timeframes", "Band kinds"],
    "selectbox": ["Rule", "Touch", "Close rule", "Direction", "PO3 number"],
}
K_LABEL = "Look-back K (windows)"
BASELINE_N_LABEL = "n (look-back, market windows)"


def labels(elements) -> list[str]:
    return [element.label for element in elements]


def shows(at: AppTest, widgets: dict[str, list[str]]) -> bool:
    return all(
        set(names) <= set(labels(getattr(at.sidebar, kind))) for kind, names in widgets.items()
    )


def choose_signal(at: AppTest, signal: str, cycles=("30M",)) -> AppTest:
    # the cycles are picked once the signal's SMT section is there: the fixture builds one SMT
    widget(at.sidebar.radio, "Signal").set_value(signal)
    at.run()
    widget(at.sidebar.multiselect, "SMT cycles").set_value(list(cycles))
    at.run()
    return at


def run_smt_fixture(monkeypatch, tmp_path, signal: str = "smt") -> AppTest:
    build_synthetic_cache(tmp_path, correlates=True)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    choose_signal(at, signal)
    run_button(at).click().run()
    return at


def add_windows_that_repeat_the_smt(cache_dir: Path, count: int) -> None:
    """Flat candles and quoted markets for the count windows after the LOSS one.

    The bear SMT of the LOSS window keeps forming until 15:30Z, so these windows bet on the
    same SMT line again. Each is quoted at an even price 30 s before and 30 s after its open,
    so it is priced under the last and the next quote alike.
    """
    t0s = [START_TS + LOSS_OFFSET + 300 * i for i in range(1, count + 1)]
    for path in sorted((cache_dir / "binance").glob("*/*.parquet")):
        frame = pd.read_parquet(path)
        flat = pd.DataFrame({"ts": range(int(frame["ts"].iloc[-1]) + 60, t0s[-1], 60)})
        for column in ("open", "high", "low", "close"):
            flat[column] = frame["close"].iloc[-1]
        flat["volume"] = 1.0
        pd.concat([frame, flat], ignore_index=True).to_parquet(path, index=False)

    markets = markets_frame([synthetic_market(t0, outcome=0) for t0 in t0s])
    stored_markets = load_markets(cache_dir, "btc", "5m")
    save_markets(cache_dir, "btc", "5m", pd.concat([stored_markets, markets], ignore_index=True))
    quotes = prices_frame(
        [(slug_for("btc", "5m", t0), t0 + delta, 0.5) for t0 in t0s for delta in (-30, 30)]
    )
    stored_prices = load_prices(cache_dir, "btc", "5m")
    save_prices(cache_dir, "btc", "5m", pd.concat([stored_prices, quotes], ignore_index=True))


def skip_outcomes(at: AppTest) -> pd.Series:
    tables = [frame.value for frame in at.dataframe]
    return next(t for t in tables if "Outcome" in t.columns).set_index("Outcome")["Windows"]


def smt_lines(at: AppTest) -> list[tuple]:
    # (x1, y1, x2, y2) of every line the drill-down figure draws on the price axes
    figure = json.loads(at.get("plotly_chart")[1].proto.spec)
    return [
        (pd.Timestamp(shape["x0"]), shape["y0"], pd.Timestamp(shape["x1"]), shape["y1"])
        for shape in figure["layout"]["shapes"]
        if shape["type"] == "line" and shape["xref"] == "x" and shape["yref"] == "y"
    ]


EXPECTED_SMT_LINE = (
    pd.Timestamp(SMT_LINE[0], unit="s"),
    SMT_LINE[1],
    pd.Timestamp(SMT_LINE[2], unit="s"),
    SMT_LINE[3],
)


@pytest.mark.parametrize(
    "signal, mid, smt, k",
    [("mid", True, False, False), ("smt", False, True, False), ("confluence", True, True, True)],
)
def test_app_signal_radio_shows_the_sections_of_the_chosen_signal(
    monkeypatch, tmp_path, signal, mid, smt, k
):
    at = open_app(monkeypatch, tmp_path)
    radio = widget(at.sidebar.radio, "Signal")
    assert radio.options == ["Mid reaction", "SMT", "Confluence", "Baseline"]
    assert radio.value == "mid"

    radio.set_value(signal)
    at.run()

    assert not at.exception
    assert shows(at, MID_WIDGETS) is mid
    assert shows(at, SMT_WIDGETS) is smt
    assert ("SMT" in labels(at.sidebar.expander)) is smt
    assert (K_LABEL in labels(at.sidebar.number_input)) is k
    assert run_button(at).disabled is False


def test_app_baseline_shows_its_kind_and_n_and_hides_the_a_and_b_controls(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.radio, "Signal").set_value("baseline")

    at.run()

    assert not at.exception
    kind = widget(at.sidebar.selectbox, "Baseline")
    assert kind.options == [
        "Always Up", "Always Down", "Momentum", "Mean reversion", "Pre-start drift"
    ]  # fmt: skip
    assert kind.value == "momentum"
    assert BASELINE_N_LABEL in labels(at.sidebar.number_input)
    assert not shows(at, MID_WIDGETS)
    assert not shows(at, SMT_WIDGETS)
    assert "SMT" not in labels(at.sidebar.expander)
    assert K_LABEL not in labels(at.sidebar.number_input)
    assert run_button(at).disabled is False

    kind.select("up")
    at.run()

    assert BASELINE_N_LABEL not in labels(at.sidebar.number_input)


def test_app_baseline_has_no_intrabar_mode(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.radio, "Decision mode").set_value("intrabar")
    at.run()
    assert MINUTE_LABEL in labels(at.sidebar.number_input)

    widget(at.sidebar.radio, "Signal").set_value("baseline")
    at.run()

    assert not at.exception
    assert "Decision mode" not in labels(at.sidebar.radio)
    assert MINUTE_LABEL not in labels(at.sidebar.number_input)
    assert run_button(at).disabled is False


def test_app_smt_section_starts_on_the_indicator_defaults(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.radio, "Signal").set_value("confluence")

    at.run()

    sidebar = at.sidebar
    assert widget(sidebar.multiselect, "SMT timeframes").value == ["5m"]
    cycles = widget(sidebar.multiselect, "SMT cycles")
    assert cycles.value == DEFAULT_SMT_CYCLES
    assert cycles.options == [*DEFAULT_SMT_CYCLES, "M", "Q", "Y"]
    assert widget(sidebar.selectbox, "SMT rule").value == "any"
    state = widget(sidebar.selectbox, "SMT state")
    assert (state.value, state.options) == (
        "forming",
        [
            "New (line created this step)",
            "Forming (current window)",
            "Carried over (protected, still on chart)",
            "Any SMT on chart (forming or carried)",
        ],
    )
    assert "Carried over: one from an earlier window, protected" in state.help
    correlates = widget(sidebar.number_input, "Minimum correlates")
    assert (correlates.min, correlates.max, correlates.value) == (1, 3, 1)
    tolerance = widget(sidebar.number_input, "Tolerance (%)")
    assert (tolerance.min, tolerance.value) == (0.0, 0.0)
    look_back = widget(sidebar.number_input, K_LABEL)
    assert (look_back.min, look_back.value) == (0, 0)
    assert not at.exception


@pytest.mark.parametrize(
    "mode, read",
    [
        ("after_close", "at its last closed bar"),
        ("intrabar", "on its bar still forming at each minute"),
    ],
)
def test_app_timeframe_help_says_how_the_mode_reads_a_bar(monkeypatch, tmp_path, mode, read):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.radio, "Decision mode").set_value(mode)
    widget(at.sidebar.radio, "Signal").set_value("confluence")

    at.run()

    assert not at.exception
    assert widget(at.sidebar.multiselect, "Timeframes").help == (
        f"Only timeframes up to the market duration. Each is read {read}."
    )
    assert widget(at.sidebar.multiselect, "SMT timeframes").help == (
        "The timeframes the SMT is read on, apart from the Indicator timeframes. "
        f"Only timeframes up to the market duration, each {read}."
    )


@pytest.mark.parametrize("asset, symbols", [("btc", 4), ("eth", 3)])
def test_app_smt_cycles_help_warns_of_the_long_warmup_of_month_quarter_and_year(
    monkeypatch, tmp_path, asset, symbols
):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.radio, "Signal").set_value("smt")
    widget(at.sidebar.selectbox, "Asset").select(asset)

    at.run()

    assert widget(at.sidebar.multiselect, "SMT cycles").help.endswith(
        "Month, Quarter and Year need a long warm-up (about 2x the cycle, plus a day) of 1m data "
        f"for {symbols} symbols; the first run downloads it."
    )


def test_app_minimum_correlates_are_bounded_by_the_assets_correlates(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.radio, "Signal").set_value("smt")
    widget(at.sidebar.selectbox, "Asset").select("eth")

    at.run()

    correlates = widget(at.sidebar.number_input, "Minimum correlates")
    assert (correlates.min, correlates.max, correlates.value) == (1, 2, 1)
    assert not at.exception


def test_app_smt_at_least_rule_asks_for_n_up_to_the_smt_timeframes(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.radio, "Signal").set_value("smt")
    at.run()
    assert not [n for n in at.sidebar.number_input if n.label.startswith("SMT N ")]

    widget(at.sidebar.multiselect, "SMT timeframes").set_value(["1m", "3m", "5m"])
    widget(at.sidebar.selectbox, "SMT rule").select("atleast")
    at.run()

    n = widget(at.sidebar.number_input, "SMT N (timeframes that must fire)")
    assert (n.min, n.max, n.value) == (1, 3, 2)
    assert not at.exception


def test_app_smt_section_names_the_cycles_that_run_on_none_of_the_timeframes(
    monkeypatch, tmp_path
):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.radio, "Signal").set_value("smt")
    note = "Cycles that run on none of the selected timeframes and never fire: 3M."

    at.run()
    assert note in texts(at.sidebar.caption)  # the default 3M does not run on the default 5m

    widget(at.sidebar.multiselect, "SMT cycles").set_value(["10M", "30M"])
    at.run()
    assert not any("never fire" in text for text in texts(at.sidebar.caption))

    widget(at.sidebar.multiselect, "SMT cycles").set_value(["3M", "30M"])
    at.run()
    assert note in texts(at.sidebar.caption)

    widget(at.sidebar.multiselect, "SMT timeframes").set_value(["1m", "5m"])
    at.run()
    assert not any("never fire" in text for text in texts(at.sidebar.caption))


def test_app_run_is_disabled_without_an_smt_cycle(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.radio, "Signal").set_value("smt")
    at.run()

    widget(at.sidebar.multiselect, "SMT cycles").set_value([])
    at.run()

    assert run_button(at).disabled is True
    assert any("at least one SMT cycle" in text for text in texts(at.sidebar.error))


def test_app_smt_run_renders_its_tiles(monkeypatch, tmp_path):
    settings = fixture_form(tmp_path, correlates=True, signal="smt")
    expected = split_summary(run_backtest(settings, tmp_path).bets)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    choose_signal(at, "smt")

    run_button(at).click().run()

    assert not at.exception
    shown = metrics(at)
    assert shown["In-sample n"] == str(expected["in_sample"]["n"]) == "1"
    assert shown["In-sample win rate"] == "0.0%"
    assert shown["Holdout n"] == "0"
    assert any("signal: SMT" in text for text in texts(at.caption))
    table = trades_table(at)
    assert (table["Side"].tolist(), table["Timeframes"].tolist()) == (["Down"], ["5m"])
    assert not any("already triggered a bet" in text for text in texts(at.warning))
    assert INDEPENDENT_HEADING not in texts(at.subheader)
    assert not any("(independent)" in label for label in shown)
    assert CONFLICT_NOTE not in texts(at.caption)  # no window had its signals disagree


def test_app_confluence_run_bets_where_the_mid_reaction_and_the_smt_agree(monkeypatch, tmp_path):
    at = run_smt_fixture(monkeypatch, tmp_path, signal="confluence")

    assert not at.exception
    assert metrics(at)["In-sample n"] == "1"
    table = trades_table(at)
    assert (table["Timeframes"].tolist(), table["Level"].tolist()) == (["A:5m|B:5m"], ["RHRL"])
    assert any("signal: Confluence" in text for text in texts(at.caption))
    assert CONFLUENCE_CONFLICT_NOTE not in texts(at.caption)


@pytest.mark.parametrize("repeats", [1, 2])
def test_app_warns_when_bets_come_from_an_smt_that_already_triggered_one(
    monkeypatch, tmp_path, repeats
):
    settings = fixture_form(tmp_path, correlates=True, signal="smt")
    add_windows_that_repeat_the_smt(tmp_path, repeats)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    choose_signal(at, "smt")

    run_button(at).click().run()

    assert not at.exception
    shown = metrics(at)
    assert shown["In-sample n"] == str(1 + repeats)
    assert OVERLAP_NOTES[repeats] in texts(at.warning)
    # the repeats win (their windows resolve Down), while the line's first bet lost
    assert shown["In-sample win rate"] == f"{repeats / (1 + repeats) * 100:.1f}%"
    notes = main_notes(at)
    assert notes[notes.index(OVERLAP_NOTES[repeats]) + 1] == INDEPENDENT_HEADING
    first = run_backtest(settings, tmp_path).bets.iloc[0]
    assert {label: value for label, value in shown.items() if "(independent)" in label} == {
        "In-sample n (independent)": "1",
        "In-sample win rate (independent)": "0.0%",
        "In-sample break-even (independent)": f"{(first['entry'] + first['fee_ps']) * 100:.1f}%",
        "In-sample p-value (independent)": "1.000",
        "Holdout n (independent)": "0",
        "Holdout win rate (independent)": "n/a",
        "Holdout break-even (independent)": "n/a",
        "Holdout p-value (independent)": "n/a",
    }
    table = trades_table(at)
    assert table["SMT cycles"].tolist() == ["30M"] * (1 + repeats)
    assert table["Overlap"].tolist() == ["", *["yes"] * repeats]


def test_app_trades_table_of_an_smt_run_shows_the_smt_cycles_and_a_blank_overlap(
    monkeypatch, tmp_path
):
    at = run_smt_fixture(monkeypatch, tmp_path)

    table = trades_table(at)
    assert table["SMT cycles"].tolist() == ["30M"]
    assert table["Overlap"].tolist() == [""]
    assert list(table.columns).index("Overlap") == list(table.columns).index("SMT cycles") + 1
    assert "Level" not in table.columns and "Mid" not in table.columns  # SMT bets have none


def test_app_level_kind_tab_explains_that_smt_bets_carry_no_level(monkeypatch, tmp_path):
    at = run_smt_fixture(monkeypatch, tmp_path)

    def captions_of(tab_label):
        tab = next(tab for tab in at.tabs if tab.label == tab_label)
        return texts(tab.caption)

    assert captions_of("Level kind") == [NO_LEVEL_NOTE]
    assert captions_of("Timeframes") == []  # the other tabs have a table

    at.radio(key="breakdown_sample").set_value("Holdout")
    at.run()

    assert captions_of("Level kind") == ["No bets in this sample."]
    assert captions_of("Timeframes") == ["No bets in this sample."]


def test_app_level_kind_tab_of_a_mid_run_shows_its_table(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()

    tab = next(tab for tab in at.tabs if tab.label == "Level kind")
    assert texts(tab.caption) == []
    assert len(tab.dataframe) == 1


def test_app_smt_drilldown_draws_the_smt_line_from_the_bet(monkeypatch, tmp_path):
    at = run_smt_fixture(monkeypatch, tmp_path)

    assert not at.exception
    assert smt_lines(at) == [EXPECTED_SMT_LINE]
    figure = json.loads(at.get("plotly_chart")[1].proto.spec)
    assert "SMT 30M" in [note["text"] for note in figure["layout"]["annotations"]]
    assert any("5m grid" in text for text in texts(at.caption))


def test_app_confluence_drilldown_draws_the_grid_of_a_and_the_smt_line(monkeypatch, tmp_path):
    at = run_smt_fixture(monkeypatch, tmp_path, signal="confluence")

    assert not at.exception
    assert widget(at.selectbox, "Timeframe for the bands").value == "5m"
    assert smt_lines(at) == [EXPECTED_SMT_LINE]
    assert any("PO3 81" in text for text in texts(at.caption))
    assert any("level the backtest reacted to" in text for text in texts(at.caption))


def test_app_mid_drilldown_draws_no_smt_line(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()

    assert smt_lines(at) == []


@pytest.mark.parametrize(
    "signal, smt_tfs, offered, chosen",
    [
        ("smt", ["1m"], ["1m"], "1m"),  # not one of the indicator timeframes
        ("smt", ["1m", "5m"], ["1m", "5m"], "5m"),
        ("confluence", ["1m", "5m"], ["5m"], "5m"),  # the grid is the indicator's
    ],
)
def test_app_drilldown_starts_on_the_largest_fired_timeframe_of_the_grids_side(
    monkeypatch, tmp_path, signal, smt_tfs, offered, chosen
):
    build_synthetic_cache(tmp_path, correlates=True)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    choose_signal(at, signal)
    widget(at.sidebar.multiselect, "SMT timeframes").set_value(smt_tfs)
    at.run()

    run_button(at).click().run()

    assert not at.exception
    timeframe = widget(at.selectbox, "Timeframe for the bands")
    assert (timeframe.options, timeframe.value) == (offered, chosen)
    assert len(smt_lines(at)) == 1  # on 1m alone the line ends a candle later than on 5m


def test_app_smt_run_counts_the_windows_where_bull_and_bear_smts_stand_at_once(
    monkeypatch, tmp_path
):
    build_synthetic_cache(tmp_path, correlates=True)
    path = one_minute_path(tmp_path, "ETHUSDT")
    eth = pd.read_parquet(path)
    eth["high"] = eth["open"]
    eth.loc[eth["ts"] == START_TS - 600, ["high", "low"]] = [3310.0, 3290.0]
    eth.to_parquet(path, index=False)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    choose_signal(at, "smt")

    run_button(at).click().run()

    assert not at.exception
    assert skip_outcomes(at)["Signals disagree"] == 2
    assert CONFLICT_NOTE in texts(at.caption)


def test_app_confluence_run_words_the_conflict_note_for_a_and_b(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path, correlates=True)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    choose_signal(at, "confluence")
    widget(at.sidebar.selectbox, "Direction").select("continuation")  # A turns against B
    at.run()

    run_button(at).click().run()

    assert not at.exception
    assert skip_outcomes(at)["Signals disagree"] == 1
    assert CONFLUENCE_CONFLICT_NOTE in texts(at.caption)
    assert CONFLICT_NOTE not in texts(at.caption)


def test_app_mid_run_lists_the_signals_disagree_row_without_the_smt_note(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()

    assert skip_outcomes(at)["Signals disagree"] == 0
    assert CONFLICT_NOTE not in texts(at.caption)
    assert CONFLUENCE_CONFLICT_NOTE not in texts(at.caption)


def test_app_signal_radio_warns_that_hidden_sections_reset(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)

    help_text = widget(at.sidebar.radio, "Signal").help

    assert "Settings of a hidden section reset to their defaults when you switch signals." in (
        help_text
    )


@pytest.mark.parametrize("signal", ["mid", "smt", "confluence"])
def test_app_intrabar_is_selectable_for_every_signal(monkeypatch, tmp_path, signal):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.radio, "Decision mode").set_value("intrabar")
    widget(at.sidebar.radio, "Signal").set_value(signal)

    at.run()

    assert not at.exception
    assert run_button(at).disabled is False
    assert texts(at.sidebar.error) == []
    assert not any("mid signal only" in text for text in texts(at.sidebar.caption))
    assert shows(at, SMT_WIDGETS) is (signal != "mid")


def test_app_hides_the_confluence_look_back_in_intrabar_mode(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.radio, "Signal").set_value("confluence")
    at.run()
    assert K_LABEL in labels(at.sidebar.number_input)
    assert CONFLUENCE_INTRABAR_NOTE not in texts(at.sidebar.caption)

    widget(at.sidebar.radio, "Decision mode").set_value("intrabar")
    at.run()
    assert K_LABEL not in labels(at.sidebar.number_input)
    assert CONFLUENCE_INTRABAR_NOTE in texts(at.sidebar.caption)
    assert run_button(at).disabled is False

    widget(at.sidebar.radio, "Decision mode").set_value("after_close")
    at.run()
    assert K_LABEL in labels(at.sidebar.number_input)
    assert not at.exception


def test_app_intrabar_smt_run_bets_at_the_first_minute_the_smt_forms(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path, intrabar=True, correlates=True)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    widget(at.sidebar.radio, "Decision mode").set_value("intrabar")
    choose_signal(at, "smt")

    run_button(at).click().run()

    assert not at.exception
    assert metrics(at)["In-sample n"] == "1"
    table = trades_table(at)
    assert (table["Minute"].tolist(), table["Side"].tolist()) == ([1], ["Down"])
    # next_quote: the +130 s point, 70 s after the decision at minute 1
    assert (table["SMT cycles"].tolist(), table["Fill delay (s)"].tolist()) == (["30M"], [70])
    assert any("decided intrabar, up to minute 2" in text for text in texts(at.caption))
    assert len(smt_lines(at)) == 1


def test_app_intrabar_confluence_run_bets_where_a_and_b_agree(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path, intrabar=True, correlates=True)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    widget(at.sidebar.radio, "Decision mode").set_value("intrabar")
    choose_signal(at, "confluence")

    run_button(at).click().run()

    assert not at.exception
    table = trades_table(at)
    assert (table["Minute"].tolist(), table["Timeframes"].tolist()) == ([2], ["A:5m|B:5m"])
    assert any("A and B at the same minute" in text for text in texts(at.caption))


def test_app_run_is_disabled_for_an_empty_date_range(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    start = widget(at.sidebar.date_input, "Start date (UTC)").value

    widget(at.sidebar.date_input, "End date (UTC, exclusive)").set_value(start)
    at.run()

    assert run_button(at).disabled is True
    assert at.sidebar.button(key="sync").disabled is True
    assert any("end date" in text.lower() for text in texts(at.sidebar.error))


def test_app_run_is_disabled_without_a_timeframe(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)

    widget(at.sidebar.multiselect, "Timeframes").set_value([])
    at.run()

    assert run_button(at).disabled is True
    assert any("at least one timeframe" in text.lower() for text in texts(at.sidebar.error))


def job_state(job_id: str, state: str = "running", kind: str = "sync", **changes) -> JobState:
    values = dict(
        id=job_id, kind=kind, argv=[], state=state, done=3, total=12, message="btc 5m: 3/12 slugs",
        pid=os.getpid(), started="2026-10-28T10:00:00Z", finished=None, error=None, lock=None,
    )  # fmt: skip
    return JobState(**{**values, **changes})


def write_job(jobs_dir: Path, job: JobState) -> None:
    jobs_dir.mkdir(parents=True, exist_ok=True)
    (jobs_dir / f"{job.id}.json").write_text(json.dumps(asdict(job)))


def open_job_app(monkeypatch, tmp_path: Path) -> tuple[AppTest, Path]:
    jobs_dir = tmp_path / "jobs"
    monkeypatch.setenv("PO3BT_JOBS", str(jobs_dir))
    return open_app(monkeypatch, tmp_path), jobs_dir


def test_app_sync_starts_a_background_job_for_the_range(monkeypatch, tmp_path):
    started = []

    def fake_start_job(kind, argv, jobs_dir, lock=None):
        started.append((kind, list(argv), jobs_dir, lock))
        return job_state("20261028-100000-abc123")

    monkeypatch.setattr("po3bt.jobs.start_job", fake_start_job)
    at, jobs_dir = open_job_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    assert any("tens of minutes" in text for text in texts(at.sidebar.caption))

    at.sidebar.button(key="sync").click().run()

    day = FIXTURE_DAY.isoformat()
    assert not at.exception
    assert started == [
        (
            "sync",
            ["-m", "po3bt.data.sync", "--asset", "btc", "--duration", "5m", "--start", day,
             "--end", (FIXTURE_DAY + timedelta(days=1)).isoformat(), "--cache-dir", str(tmp_path)],
            jobs_dir,
            "sync-btc-5m",
        )
    ]  # fmt: skip
    assert not at.warning


def test_app_sync_says_so_when_the_market_is_already_syncing(monkeypatch, tmp_path):
    def busy(*args, **kwargs):
        raise JobBusy("sync-btc-5m")

    monkeypatch.setattr("po3bt.jobs.start_job", busy)
    at, _ = open_job_app(monkeypatch, tmp_path)

    at.sidebar.button(key="sync").click().run()

    assert not at.exception
    assert texts(at.warning) == ["A sync of this market is already running."]


def test_app_sync_refuses_while_a_finder_of_the_market_runs(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr("po3bt.jobs.start_job", lambda *args, **kwargs: started.append(args))
    jobs_dir = tmp_path / "jobs"
    finder = job_state(
        "20261028-100000-aaaaaa", kind="finder", lock="finder-btc-5m", pid=os.getpid()
    )
    write_job(jobs_dir, finder)
    write_job(
        jobs_dir,
        job_state("20261028-090000-bbbbbb", kind="finder", lock="finder-eth-5m", pid=os.getpid()),
    )
    at, _ = open_job_app(monkeypatch, tmp_path)

    at.sidebar.button(key="sync").click().run()

    assert not at.exception
    assert started == []
    assert any("strategy finder run of this market is running" in t for t in texts(at.warning))

    widget(at.sidebar.selectbox, "Asset").select("sol").run()
    at.sidebar.button(key="sync").click().run()

    assert len(started) == 1


def test_app_run_shows_a_cache_file_error_instead_of_crashing(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)

    def locked(*args, **kwargs):
        raise PermissionError("[WinError 5] Access is denied: 'prices.parquet'")

    monkeypatch.setattr("po3bt.sim.backtest.run_backtest", locked)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()

    assert not at.exception
    assert any(
        "Could not run the backtest: PermissionError: [WinError 5]" in text
        for text in texts(at.error)
    )
    assert not at.metric


def test_app_jobs_panel_lists_running_jobs_first_with_progress_and_stop(monkeypatch, tmp_path):
    jobs_dir = tmp_path / "jobs"
    write_job(jobs_dir, job_state("20261028-100000-aaaaaa", state="running"))
    write_job(jobs_dir, job_state("20261028-110000-bbbbbb", state="done", message="all synced"))
    at, _ = open_job_app(monkeypatch, tmp_path)

    lines = texts(at.sidebar.caption)

    assert not at.exception
    running = next(i for i, t in enumerate(lines) if "20261028-100000-aaaaaa" in t)
    finished = next(i for i, t in enumerate(lines) if "20261028-110000-bbbbbb" in t)
    assert running < finished
    assert "btc 5m: 3/12 slugs" in lines[running]
    assert "all synced" in lines[finished]
    assert [bar.value for bar in at.sidebar.progress] == [25]
    assert [button.key for button in at.sidebar.button if button.key.startswith("stop_")] == [
        "stop_20261028-100000-aaaaaa"
    ]


def test_app_jobs_panel_stop_button_stops_the_job(monkeypatch, tmp_path):
    jobs_dir = tmp_path / "jobs"
    write_job(jobs_dir, job_state("20261028-100000-aaaaaa"))
    stopped = []
    monkeypatch.setattr("po3bt.jobs.stop_job", lambda job, directory: stopped.append(job.id))
    at, _ = open_job_app(monkeypatch, tmp_path)

    at.sidebar.button(key="stop_20261028-100000-aaaaaa").click().run()

    assert not at.exception
    assert stopped == ["20261028-100000-aaaaaa"]


def test_app_finished_sync_job_clears_the_last_run_once(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    jobs_dir = tmp_path / "jobs"
    write_job(jobs_dir, job_state("20261028-100000-aaaaaa", state="running"))
    at, _ = open_job_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    run_button(at).click().run()
    assert metrics(at)["In-sample n"] == "3"

    write_job(jobs_dir, job_state("20261028-100000-aaaaaa", state="done"))
    at.run()

    assert not at.exception
    assert not at.metric
    assert any("press Run" in text for text in texts(at.info))

    run_button(at).click().run()
    assert metrics(at)["In-sample n"] == "3"
    at.run()  # the same finished job must not clear the new results again
    assert metrics(at)["In-sample n"] == "3"


def test_app_finished_trades_job_clears_the_last_run_too(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    jobs_dir = tmp_path / "jobs"
    write_job(jobs_dir, job_state("20261028-100000-aaaaaa", kind="trades"))
    at, _ = open_job_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    run_button(at).click().run()
    assert metrics(at)["In-sample n"] == "3"

    write_job(jobs_dir, job_state("20261028-100000-aaaaaa", kind="trades", state="done"))
    at.run()

    assert not at.exception
    assert not at.metric


def test_app_sync_job_that_finished_before_the_session_keeps_the_last_run(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    write_job(tmp_path / "jobs", job_state("20261028-100000-aaaaaa", state="done"))
    at, _ = open_job_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()

    assert not at.exception
    assert metrics(at)["In-sample n"] == "3"


# --- strategy presets ------------------------------------------------------------------------

STRATEGY = "Strategy"
ALWAYS_UP = "Baseline: Always Up"


def pick(at: AppTest, name: str) -> AppTest:
    widget(at.sidebar.selectbox, STRATEGY).select(name).run()
    assert not at.exception
    return at


def delete_buttons(at: AppTest) -> list:
    return [button for button in at.sidebar.button if button.key == "delete_preset"]


def preset_files(tmp_path: Path) -> list[Path]:
    return sorted((tmp_path / "strategies").glob("*.json"))


def test_app_strategy_picker_lists_custom_then_the_presets(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)

    picker = widget(at.sidebar.selectbox, STRATEGY)

    assert not at.exception
    assert picker.value == "Custom"
    assert picker.options[0] == "Custom"
    assert ALWAYS_UP in picker.options
    assert len(picker.options) == 1 + len(BUILTIN_PRESETS)
    assert labels(at.sidebar.selectbox)[0] == STRATEGY


def test_app_picking_a_baseline_preset_sets_the_signal_widgets(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)

    pick(at, ALWAYS_UP)

    assert widget(at.sidebar.radio, "Signal").value == "baseline"
    assert widget(at.sidebar.selectbox, "Baseline").value == "up"
    assert BASELINE_N_LABEL not in labels(at.sidebar.number_input)
    assert not shows(at, MID_WIDGETS)
    assert run_button(at).disabled is False


def test_app_a_preset_keeps_the_range_and_market_of_the_sidebar(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at, holdout_pct=40)
    widget(at.sidebar.selectbox, "Asset").select("eth")
    at.run()

    pick(at, "Mid reaction (default)")

    assert widget(at.sidebar.selectbox, "Asset").value == "eth"
    assert widget(at.sidebar.date_input, "Start date (UTC)").value == FIXTURE_DAY
    assert widget(at.sidebar.slider, "Holdout (% of the range)").value == 40
    assert widget(at.sidebar.selectbox, "PO3 number").value == "Auto"  # the preset's own value


def test_app_run_after_picking_always_up_bets_up_only(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    pick(at, ALWAYS_UP)

    run_button(at).click().run()

    assert not at.exception
    run = at.session_state["last_run"]
    assert len(run["result"].bets) > 0
    assert set(run["result"].bets["dir"]) == {1}
    assert run["settings"].baseline == "up"


def test_app_changing_a_widget_after_a_preset_is_not_undone_by_the_next_rerun(
    monkeypatch, tmp_path
):
    at = open_app(monkeypatch, tmp_path)
    pick(at, ALWAYS_UP)

    widget(at.sidebar.selectbox, "Baseline").select("down")
    at.run()
    widget(at.sidebar.number_input, "Stake ($)").set_value(25.0)
    at.run()

    assert widget(at.sidebar.selectbox, "Baseline").value == "down"
    assert widget(at.sidebar.number_input, "Stake ($)").value == 25.0
    assert widget(at.sidebar.selectbox, STRATEGY).value == ALWAYS_UP


def test_app_picking_another_preset_replaces_the_settings_of_the_first(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    pick(at, "Confluence (default)")
    assert widget(at.sidebar.radio, "Signal").value == "confluence"
    assert "SMT cycles" in labels(at.sidebar.multiselect)

    pick(at, ALWAYS_UP)

    assert widget(at.sidebar.radio, "Signal").value == "baseline"
    assert "SMT cycles" not in labels(at.sidebar.multiselect)


def test_app_a_hidden_section_starts_from_its_defaults_after_a_preset(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    pick(at, ALWAYS_UP)

    widget(at.sidebar.radio, "Signal").set_value("smt")
    at.run()

    assert widget(at.sidebar.multiselect, "SMT cycles").value == DEFAULT_SMT_CYCLES
    assert widget(at.sidebar.selectbox, "SMT state").value == "forming"


def test_app_picking_custom_leaves_the_sidebar_as_it_is(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    pick(at, ALWAYS_UP)

    pick(at, "Custom")

    assert widget(at.sidebar.radio, "Signal").value == "baseline"


def save_as(at: AppTest, name: str, description: str = "") -> AppTest:
    at.sidebar.text_input(key="preset_name").set_value(name)
    at.sidebar.text_area(key="preset_description").set_value(description)
    at.sidebar.button(key="save_preset").click().run()
    return at


def test_app_save_as_preset_writes_a_user_file_with_the_current_form(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.radio, "Signal").set_value("smt")
    at.run()
    widget(at.sidebar.number_input, "Stake ($)").set_value(25.0)
    at.run()

    save_as(at, "My SMT", "tried it")

    assert not at.exception
    assert not at.sidebar.error
    saved = json.loads((tmp_path / "strategies" / "my-smt.json").read_text(encoding="utf-8"))
    assert (saved["name"], saved["description"], saved["source"]) == ("My SMT", "tried it", "user")
    assert (saved["settings"]["signal"], saved["settings"]["stake"]) == ("smt", 25.0)
    assert "asset" not in saved["settings"] and "start_ts" not in saved["settings"]
    assert widget(at.sidebar.selectbox, STRATEGY).value == "My SMT"


def test_app_a_saved_preset_can_be_picked_again(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.radio, "Signal").set_value("smt")
    at.run()
    widget(at.sidebar.number_input, "Stake ($)").set_value(25.0)
    at.run()
    save_as(at, "My SMT")
    pick(at, ALWAYS_UP)
    assert widget(at.sidebar.number_input, "Stake ($)").value == 10.0

    pick(at, "My SMT")

    assert widget(at.sidebar.radio, "Signal").value == "smt"
    assert widget(at.sidebar.number_input, "Stake ($)").value == 25.0


def test_app_save_as_preset_shows_the_error_for_a_built_in_name(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)

    save_as(at, ALWAYS_UP)

    assert not at.exception
    assert any("built-in" in error.value for error in at.sidebar.error)
    assert len(preset_files(tmp_path)) == len(BUILTIN_PRESETS)


def test_app_save_as_preset_needs_a_name(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)

    save_as(at, "   ")

    assert not at.exception
    assert texts(at.sidebar.error) == ["Name the preset first."]
    assert len(preset_files(tmp_path)) == len(BUILTIN_PRESETS)


def test_app_save_as_preset_with_an_unrunnable_form_shows_the_error(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.multiselect, "Timeframes").set_value([])
    at.run()

    save_as(at, "Broken")

    assert not at.exception
    assert any(
        text.startswith("The sidebar cannot run yet") for text in texts(at.sidebar.error)
    )
    assert not (tmp_path / "strategies" / "broken.json").exists()


def test_app_delete_removes_a_user_preset_and_returns_to_custom(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    save_as(at, "Scratch")
    assert (tmp_path / "strategies" / "scratch.json").exists()

    at.sidebar.button(key="delete_preset").click().run()

    assert not at.exception
    assert not (tmp_path / "strategies" / "scratch.json").exists()
    picker = widget(at.sidebar.selectbox, STRATEGY)
    assert picker.value == "Custom"
    assert "Scratch" not in picker.options


def test_app_a_built_in_preset_has_no_delete_button(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    assert not delete_buttons(at)

    pick(at, ALWAYS_UP)

    assert not delete_buttons(at)


def test_app_shows_a_warning_per_unreadable_preset_file(monkeypatch, tmp_path):
    shutil.copytree(BUILTIN_DIR, tmp_path / "strategies")
    (tmp_path / "strategies" / "broken.json").write_text("{not json", encoding="utf-8")

    at = open_app(monkeypatch, tmp_path)

    assert not at.exception
    assert any("broken.json" in warning.value for warning in at.sidebar.warning)


def test_app_a_preset_the_sidebar_cannot_hold_shows_an_error_and_keeps_the_sidebar(
    monkeypatch, tmp_path
):
    base = BacktestSettings(asset="btc", duration="5m", start_ts=0, end_ts=1)
    odd = replace(base, rule_n=2)
    shutil.copytree(BUILTIN_DIR, tmp_path / "strategies")
    save_preset(tmp_path / "strategies", preset_from_settings("Odd rule", "", "user", odd))
    at = open_app(monkeypatch, tmp_path)

    pick(at, "Odd rule")

    assert any("Odd rule" in error.value for error in at.sidebar.error)
    assert widget(at.sidebar.radio, "Signal").value == "mid"


def test_open_app_points_jobs_and_presets_below_the_cache_dir(monkeypatch, tmp_path):
    open_app(monkeypatch, tmp_path)

    assert os.environ[STRATEGIES_ENV] == str(tmp_path / "strategies")
    assert os.environ["PO3BT_JOBS"] == str(tmp_path / "jobs")
    assert len(preset_files(tmp_path)) == len(BUILTIN_PRESETS)


def test_app_a_timeframe_that_no_longer_fits_the_duration_goes_back_to_the_default(
    monkeypatch, tmp_path
):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.selectbox, "Duration").select("15m")
    at.run()
    widget(at.sidebar.multiselect, "Timeframes").set_value(["15m"])
    at.run()

    widget(at.sidebar.selectbox, "Duration").select("5m")
    at.run()

    assert not at.exception
    assert widget(at.sidebar.multiselect, "Timeframes").value == ["5m"]
    assert run_button(at).disabled is False


def test_app_a_kept_n_that_exceeds_the_new_timeframe_count_goes_back_to_the_default(
    monkeypatch, tmp_path
):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.multiselect, "Timeframes").set_value(["1m", "3m", "5m"])
    widget(at.sidebar.selectbox, "Rule").select("atleast")
    at.run()
    widget(at.sidebar.number_input, "N (timeframes that must fire)").set_value(3)
    at.run()

    widget(at.sidebar.multiselect, "Timeframes").set_value(["1m", "3m"])
    at.run()

    assert not at.exception
    assert widget(at.sidebar.number_input, "N (timeframes that must fire)").value == 2


def sent(at: AppTest, key: str) -> tuple[bool, int]:
    """What the number input told the browser on this run: (set_value, value)."""
    proto = at.sidebar.number_input(key=key).proto
    return proto.set_value, int(proto.value)


def test_app_an_untouched_decision_minute_follows_the_duration(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.radio, "Decision mode").set_value("intrabar")
    at.run()
    assert widget(at.sidebar.number_input, MINUTE_LABEL).value == default_max_minute("5m")

    widget(at.sidebar.selectbox, "Duration").select("1h")
    at.run()

    assert not at.exception
    assert widget(at.sidebar.number_input, MINUTE_LABEL).value == default_max_minute("1h")
    assert sent(at, "max_minute") == (True, default_max_minute("1h"))


def test_app_an_untouched_n_follows_the_number_of_timeframes(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.selectbox, "Rule").select("atleast")
    at.run()
    assert widget(at.sidebar.number_input, "N (timeframes that must fire)").value == 1

    widget(at.sidebar.multiselect, "Timeframes").set_value(["1m", "3m", "5m"])
    at.run()

    assert not at.exception
    assert widget(at.sidebar.number_input, "N (timeframes that must fire)").value == 2
    assert sent(at, "rule_n") == (True, 2)


def test_app_an_untouched_smt_n_follows_the_number_of_smt_timeframes(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.radio, "Signal").set_value("smt")
    at.run()
    widget(at.sidebar.selectbox, "SMT rule").select("atleast")
    at.run()
    assert widget(at.sidebar.number_input, "SMT N (timeframes that must fire)").value == 1

    widget(at.sidebar.multiselect, "SMT timeframes").set_value(["1m", "3m", "5m"])
    at.run()

    assert not at.exception
    assert widget(at.sidebar.number_input, "SMT N (timeframes that must fire)").value == 2
    assert sent(at, "smt_rule_n") == (True, 2)


def test_app_an_n_above_the_new_timeframe_count_is_sent_back_within_the_bound(
    monkeypatch, tmp_path
):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.multiselect, "Timeframes").set_value(["1m", "3m", "5m"])
    widget(at.sidebar.selectbox, "Rule").select("atleast")
    at.run()
    widget(at.sidebar.number_input, "N (timeframes that must fire)").set_value(3)
    at.run()

    widget(at.sidebar.multiselect, "Timeframes").set_value(["1m", "3m"])
    at.run()

    n = at.sidebar.number_input(key="rule_n")
    assert not at.exception
    assert (n.value, n.max) == (2, 2)
    assert sent(at, "rule_n") == (True, 2)


def test_app_values_typed_under_unchanged_bounds_survive_reruns(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    widget(at.sidebar.radio, "Decision mode").set_value("intrabar")
    widget(at.sidebar.multiselect, "Timeframes").set_value(["1m", "3m", "5m"])
    widget(at.sidebar.selectbox, "Rule").select("atleast")
    at.run()
    widget(at.sidebar.number_input, MINUTE_LABEL).set_value(3)
    widget(at.sidebar.number_input, "N (timeframes that must fire)").set_value(3)
    at.run()

    widget(at.sidebar.number_input, "Stake ($)").set_value(12.0)
    at.run()

    assert not at.exception
    assert widget(at.sidebar.number_input, MINUTE_LABEL).value == 3
    assert widget(at.sidebar.number_input, "N (timeframes that must fire)").value == 3
    assert sent(at, "max_minute")[0] is False  # nothing is pushed to the browser
    assert sent(at, "rule_n")[0] is False  # nothing is pushed to the browser


def test_app_a_preset_keeps_its_n_and_minute_under_the_new_bounds(monkeypatch, tmp_path):
    shutil.copytree(BUILTIN_DIR, tmp_path / "strategies")
    wanted = BacktestSettings(
        asset="btc", duration="5m", start_ts=0, end_ts=1, tfs=("1m", "3m", "5m"),
        rule="atleast", rule_n=3, mode="intrabar", max_minute=3,
    )  # fmt: skip
    save_preset(tmp_path / "strategies", preset_from_settings("Deep N", "", "user", wanted))
    at = open_app(monkeypatch, tmp_path)

    pick(at, "Deep N")

    assert widget(at.sidebar.number_input, "N (timeframes that must fire)").value == 3
    assert widget(at.sidebar.number_input, MINUTE_LABEL).value == 3


SHOWN_COMBOS = [
    (signal, mode, rule, smt_rule, "up")
    for signal in ("mid", "smt", "confluence")
    for mode in ("after_close", "intrabar")
    for rule in ("any", "atleast")
    for smt_rule in ("any", "atleast")
] + [("baseline", "after_close", "any", "any", kind) for kind in ("up", "momentum")]
FORM_WIDGET_KINDS = (
    "number_input", "selectbox", "multiselect", "radio", "slider", "date_input", "checkbox"
)  # fmt: skip


@pytest.mark.parametrize("signal, mode, rule, smt_rule, kind", SHOWN_COMBOS)
def test_shown_keys_are_the_widget_keys_the_app_renders(
    monkeypatch, tmp_path, signal, mode, rule, smt_rule, kind
):
    at = open_app(
        monkeypatch, tmp_path,
        signal=signal, mode=mode, rule=rule, smt_rule=smt_rule, baseline=kind,
    )  # fmt: skip
    form_keys = set(default_form(TODAY)) - set(FORM_FROM_BASE)
    form = {
        **default_form(TODAY), "signal": signal, "mode": mode,
        "rule": rule, "smt_rule": smt_rule, "baseline": kind,
    }  # fmt: skip

    rendered = {
        element.key
        for kind_ in FORM_WIDGET_KINDS
        for element in getattr(at.sidebar, kind_)
        if element.key in form_keys
    }

    assert not at.exception
    assert rendered == shown_keys(form) - set(FORM_FROM_BASE)


# --- fill model -----------------------------------------------------------------------------


def test_app_fill_select_offers_every_fill_and_defaults_to_next_quote(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)

    fill = widget(at.sidebar.selectbox, "Fill model")

    assert fill.options == list(FILL_LABELS.values())
    assert fill.value == "next_quote"
    assert widget(at.sidebar.number_input, "Latency (s)").value == 2
    assert widget(at.sidebar.number_input, "Max wait (s)").value == 90


def test_app_picking_real_trades_shows_the_fill_window_instead_of_the_max_wait(
    monkeypatch, tmp_path
):
    at = open_app(monkeypatch, tmp_path)
    labels = lambda: [n.label for n in at.sidebar.number_input]  # noqa: E731
    assert "Fill window (s)" not in labels()

    widget(at.sidebar.selectbox, "Fill model").select("trades")
    at.run()

    assert not at.exception
    assert widget(at.sidebar.number_input, "Fill window (s)").value == 10
    assert "Max wait (s)" not in labels()


def run_last_quote_fixture(monkeypatch, tmp_path) -> AppTest:
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    widget(at.sidebar.selectbox, "Fill model").select("last_quote")
    at.run()
    run_button(at).click().run()
    return at


def test_app_last_quote_run_shows_the_not_tradable_note_as_an_error(monkeypatch, tmp_path):
    at = run_last_quote_fixture(monkeypatch, tmp_path)

    assert not at.exception
    errors = texts(at.error)
    assert any(text.startswith("Prices come from quotes before the decision") for text in errors)
    assert not any(text.startswith("These prices predate the decision.") for text in errors)


def test_app_next_quote_run_shows_no_last_quote_note(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)

    run_button(at).click().run()

    assert not any("predate the decision" in text for text in texts(at.error))


def test_app_sync_real_trades_starts_a_job_with_the_bets_slugs(monkeypatch, tmp_path):
    started = []

    def fake_start_job(kind, argv, jobs_dir, lock=None):
        slugs = Path(argv[argv.index("--slugs-file") + 1])
        started.append((kind, list(argv), jobs_dir, lock, slugs))
        return job_state("20261028-100000-abc123", kind="trades")

    monkeypatch.setattr("po3bt.jobs.start_job", fake_start_job)
    at = run_last_quote_fixture(monkeypatch, tmp_path)
    bets = at.session_state["last_run"]["result"].bets

    at.button(key="sync_trades").click().run()

    assert not at.exception
    ((kind, argv, jobs_dir, lock, slugs_file),) = started
    assert kind == "trades"
    assert argv[:7] == ["-m", "po3bt.data.sync_trades", "--asset", "btc", "--duration", "5m",
                        "--slugs-file"]
    assert argv[8:] == ["--cache-dir", str(tmp_path)]
    assert lock == "trades-btc-5m"
    assert slugs_file.parent == jobs_dir
    assert slugs_file.read_text().split() == sorted(set(bets["slug"]))
    assert any("Trades sync started" in text for text in texts(at.info))


def test_app_sync_real_trades_says_so_when_the_market_is_already_syncing(monkeypatch, tmp_path):
    def busy(*args, **kwargs):
        raise JobBusy("trades-btc-5m")

    monkeypatch.setattr("po3bt.jobs.start_job", busy)
    at = run_last_quote_fixture(monkeypatch, tmp_path)

    at.button(key="sync_trades").click().run()

    assert not at.exception
    assert "A trades sync of this market is already running." in texts(at.warning)
    assert not list((tmp_path / "jobs").glob("*-slugs.txt"))  # the launcher cleaned up


def test_app_offers_no_trades_sync_when_the_fill_is_real_trades(monkeypatch, tmp_path):
    build_synthetic_cache(tmp_path, trades=True)
    at = open_app(monkeypatch, tmp_path)
    set_fixture_range(at)
    widget(at.sidebar.selectbox, "Fill model").select("trades")
    at.run()

    run_button(at).click().run()

    assert not at.exception
    assert not [b for b in at.button if b.key == "sync_trades"]


# --- the entry file and the hand-over from the Strategy finder ---------------------------------


def pending_settings(**changes) -> dict:
    s = BacktestSettings(
        asset="eth",
        duration="15m",
        start_ts=utc_midnight(FIXTURE_DAY),
        end_ts=utc_midnight(FIXTURE_DAY + timedelta(days=2)),
        holdout_frac=0.2,
        premium=0.02,
        price_cap=0.6,
    )
    return json.loads(replace(s, **changes).canonical_json())


def test_app_entry_serves_the_backtest_page(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)

    assert not at.exception
    assert "PO3 Polymarket backtest" in [title.value for title in at.title]
    assert at.sidebar.selectbox(key="preset") is not None


def test_app_pending_settings_fill_the_sidebar(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path, pending_settings=pending_settings())

    assert not at.exception
    assert not at.error
    assert at.sidebar.selectbox(key="asset").value == "eth"
    assert at.sidebar.selectbox(key="duration").value == "15m"
    assert at.sidebar.date_input(key="start_date").value == FIXTURE_DAY
    assert at.sidebar.slider(key="holdout_pct").value == 20
    assert at.sidebar.number_input(key="price_cap").value == pytest.approx(0.6)
    assert at.sidebar.number_input(key="premium").value == pytest.approx(0.02)
    assert "pending_settings" not in at.session_state


def test_app_pending_settings_the_sidebar_cannot_hold_show_an_error(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path, pending_settings=pending_settings(rule_n=2))

    assert not at.exception
    assert any(
        text.startswith("This strategy cannot be shown in the sidebar: ")
        for text in texts(at.sidebar.error)
    )


def test_app_pending_settings_with_a_holdout_below_the_slider_show_an_error(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path, pending_settings=pending_settings(holdout_frac=0.05))

    assert not at.exception
    assert any(
        text.startswith("This strategy cannot be shown in the sidebar: ")
        for text in texts(at.sidebar.error)
    )


def test_app_sidebar_is_kept_after_a_visit_to_the_finder_page(monkeypatch, tmp_path):
    monkeypatch.setenv("PO3BT_RUNS", str(tmp_path / "runs"))
    at = open_app(monkeypatch, tmp_path)
    at.sidebar.selectbox(key="asset").select("eth")
    at.sidebar.number_input(key="premium").set_value(0.05)
    at.run()

    at.switch_page("finder_page.py").run()
    at.switch_page("backtest_page.py").run()

    assert not at.exception
    assert at.sidebar.selectbox(key="asset").value == "eth"
    assert at.sidebar.number_input(key="premium").value == pytest.approx(0.05)


# --- gates ----------------------------------------------------------------------------------


def test_app_sidebar_offers_the_gates_and_the_a_gates_only_to_the_signals_that_read_a(
    monkeypatch, tmp_path
):
    at = open_app(monkeypatch, tmp_path)

    assert widget(at.sidebar.selectbox, "Trend").value == "off"
    assert widget(at.sidebar.selectbox, "Volatility").value == "off"
    assert widget(at.sidebar.number_input, "Min strength").value == 0.0
    assert not widget(at.sidebar.checkbox, "First touch only").value
    assert "Gates" in [subheader.value for subheader in at.sidebar.subheader]

    widget(at.sidebar.radio, "Signal").set_value("smt")
    at.run()

    assert widget(at.sidebar.selectbox, "Trend").value == "off"
    assert "Min strength" not in [n.label for n in at.sidebar.number_input]
    assert "First touch only" not in [c.label for c in at.sidebar.checkbox]


def test_app_the_gates_reach_the_settings_of_the_run(monkeypatch, tmp_path):
    at = open_app(monkeypatch, tmp_path)
    at.sidebar.selectbox(key="trend_filter").select("with")
    at.sidebar.selectbox(key="vol_filter").select("high")
    at.sidebar.number_input(key="min_strength").set_value(0.25)
    at.sidebar.checkbox(key="first_touch_only").check()

    at.run()
    run_button(at).click().run()

    s = at.session_state["last_run"]["settings"]
    assert (s.trend_filter, s.vol_filter, s.min_strength, s.first_touch_only) == (
        "with", "high", 0.25, True
    )


def test_app_pending_settings_with_gates_fill_the_sidebar(monkeypatch, tmp_path):
    gates = {
        "trend_filter": "with", "vol_filter": "high", "min_strength": 0.25,
        "first_touch_only": True,
    }  # fmt: skip
    at = open_app(monkeypatch, tmp_path, pending_settings=pending_settings(**gates))

    assert not at.exception
    assert not at.error
    assert at.sidebar.selectbox(key="trend_filter").value == "with"
    assert at.sidebar.selectbox(key="vol_filter").value == "high"
    assert at.sidebar.number_input(key="min_strength").value == pytest.approx(0.25)
    assert at.sidebar.checkbox(key="first_touch_only").value is True


def test_app_gates_are_kept_after_a_visit_to_the_finder_page(monkeypatch, tmp_path):
    monkeypatch.setenv("PO3BT_RUNS", str(tmp_path / "runs"))
    at = open_app(monkeypatch, tmp_path)
    at.sidebar.selectbox(key="trend_filter").select("against")
    at.sidebar.number_input(key="min_strength").set_value(0.5)
    at.sidebar.checkbox(key="first_touch_only").check()
    at.run()

    at.switch_page("finder_page.py").run()
    at.switch_page("backtest_page.py").run()

    assert not at.exception
    assert at.sidebar.selectbox(key="trend_filter").value == "against"
    assert at.sidebar.number_input(key="min_strength").value == pytest.approx(0.5)
    assert at.sidebar.checkbox(key="first_touch_only").value is True
