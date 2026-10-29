import dataclasses
import json
import re

import pytest

from po3bt.settings import (
    BASELINES,
    TREND_FILTERS,
    VOL_FILTERS,
    BacktestSettings,
    settings_from_dict,
)
from po3bt.signals.mid_reaction import MidReactionCfg
from po3bt.signals.smt_signal import SmtCfg

START = 1735914600
END = START + 3600


def make(**overrides):
    return BacktestSettings(asset="btc", duration="5m", start_ts=START, end_ts=END, **overrides)


def test_defaults_match_the_documented_values():
    s = make()

    assert (s.tfs, s.rule, s.rule_n) == (("5m",), "any", 1)
    assert (s.mid, s.po3, s.dr_width) == (MidReactionCfg(), "Auto", "Auto")
    assert (s.stake, s.premium, s.price_cap) == (10.0, 0.01, 0.99)
    assert (s.sessions, s.hours, s.weekdays) == (None, None, None)
    assert s.holdout_frac == 0.3
    assert (s.mode, s.max_minute) == ("after_close", None)
    assert (s.signal, s.smt, s.smt_tfs) == ("mid", SmtCfg(), ("5m",))
    assert (s.smt_rule, s.smt_rule_n, s.confluence_k) == ("any", 1, 0)
    assert (s.trend_filter, s.vol_filter, s.min_strength, s.first_touch_only) == (
        "off", "off", 0.0, False
    )


def test_settings_are_frozen():
    s = make()

    with pytest.raises(dataclasses.FrozenInstanceError):
        s.stake = 20.0


def test_hash_is_a_sha1_hex_digest():
    assert re.fullmatch(r"[0-9a-f]{40}", make().settings_hash())


def test_equal_settings_have_equal_hashes():
    assert make(tfs=("3m", "5m")).settings_hash() == make(tfs=("3m", "5m")).settings_hash()


@pytest.mark.parametrize(
    "overrides",
    [
        {"tfs": ("3m",)},
        {"tfs": ("5m", "15m")},
        {"rule": "all"},
        {"rule_n": 2},
        {"mid": MidReactionCfg(kinds=frozenset({"RHRL", "EQ"}))},
        {"mid": MidReactionCfg(direction="continuation")},
        {"po3": 81},
        {"dr_width": "Wider (×3)"},
        {"stake": 11.0},
        {"premium": 0.02},
        {"price_cap": 0.9},
        {"sessions": frozenset({"NY"})},
        {"hours": frozenset({9})},
        {"weekdays": frozenset({4})},
        {"holdout_frac": 0.2},
        {"mode": "intrabar"},
        {"max_minute": 3},
        {"signal": "smt"},
        {"signal": "confluence"},
        {"smt": SmtCfg(state="on_chart")},
        {"smt": SmtCfg(cycles=frozenset({"30M"}))},
        {"smt": SmtCfg(min_corr=2)},
        {"smt": SmtCfg(tol_pct=0.1)},
        {"smt_tfs": ("1m",)},
        {"smt_tfs": ("1m", "5m")},
        {"smt_rule": "all"},
        {"smt_rule_n": 2},
        {"confluence_k": 1},
        {"fill": "trades"},
        {"fill": "last_quote"},
        {"latency_s": 3},
        {"max_wait_s": 60},
        {"fill_window_s": 5},
        {"signal": "baseline"},
        {"baseline": "up"},
        {"baseline_n": 2},
        {"trend_filter": "with"},
        {"trend_filter": "against"},
        {"vol_filter": "low"},
        {"vol_filter": "high"},
        {"min_strength": 0.5},
        {"first_touch_only": True},
        {"asset": "eth"},
        {"duration": "15m"},
        {"start_ts": START + 300},
        {"end_ts": END + 300},
    ],
)
def test_every_field_changes_the_hash(overrides):
    assert dataclasses.replace(make(), **overrides).settings_hash() != make().settings_hash()


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"mode": "live"}, "unknown mode 'live'"),
        ({"mode": "Intrabar"}, "unknown mode 'Intrabar'"),
        ({"max_minute": 0}, "max_minute must be at least 1, got 0"),
        ({"max_minute": -2}, "max_minute must be at least 1, got -2"),
    ],
)
def test_settings_reject_bad_mode_and_minute(overrides, message):
    with pytest.raises(ValueError, match=re.escape(message)):
        make(**overrides)


@pytest.mark.parametrize(
    ("mode", "max_minute"), [("intrabar", None), ("intrabar", 1), ("after_close", 59)]
)
def test_settings_accept_both_modes_and_any_positive_minute(mode, max_minute):
    s = make(mode=mode, max_minute=max_minute)

    assert (s.mode, s.max_minute) == (mode, max_minute)


def test_settings_keep_max_minute_as_given_without_clamping():
    assert make(max_minute=30).max_minute == 30  # a 5m window: max_minute_for clamps it to 4


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        (
            {"signal": "SMT"},
            "unknown signal 'SMT', expected one of ['mid', 'smt', 'confluence', 'baseline']",
        ),
        ({"signal": "both"}, "unknown signal 'both'"),
        (
            {"smt_rule": "most"},
            "unknown smt_rule 'most', expected one of ['all', 'any', 'atleast']",
        ),
        ({"smt_rule_n": 0}, "smt_rule_n must be at least 1, got 0"),
        ({"confluence_k": -1}, "confluence_k must be at least 0, got -1"),
    ],
)
def test_settings_validate_signal_and_smt_fields(overrides, message):
    with pytest.raises(ValueError, match=re.escape(message)):
        make(**overrides)


@pytest.mark.parametrize(
    "overrides",
    [
        {"signal": "mid"},
        {"signal": "smt", "smt_tfs": ("1m", "3m"), "smt_rule": "atleast", "smt_rule_n": 2},
        {"signal": "confluence", "confluence_k": 3, "smt_rule": "all"},
        {"signal": "smt", "smt": SmtCfg(cycles=frozenset(), state="new", min_corr=3)},
    ],
)
def test_settings_accept_every_signal_and_valid_smt_fields(overrides):
    s = make(**overrides)

    assert all(getattr(s, name) == value for name, value in overrides.items())


def test_no_filter_and_an_empty_filter_hash_differently():
    assert make(hours=None).settings_hash() != make(hours=frozenset()).settings_hash()


def test_hash_ignores_the_iteration_order_of_frozensets():
    ascending = frozenset([0, 8])
    descending = frozenset([8, 0])
    assert list(ascending) != list(descending)  # same members, different iteration order

    assert make(hours=ascending).settings_hash() == make(hours=descending).settings_hash()
    kinds_a = MidReactionCfg(kinds=frozenset(["RHRL", "EQ", "FCL"]))
    kinds_b = MidReactionCfg(kinds=frozenset(["FCL", "EQ", "RHRL"]))
    assert make(mid=kinds_a).settings_hash() == make(mid=kinds_b).settings_hash()
    cycles_a = SmtCfg(cycles=frozenset(["W", "30M", "D"]))
    cycles_b = SmtCfg(cycles=frozenset(["D", "W", "30M"]))
    assert make(smt=cycles_a).settings_hash() == make(smt=cycles_b).settings_hash()


def test_fill_settings_defaults():
    s = make()

    assert (s.fill, s.latency_s, s.max_wait_s, s.fill_window_s) == ("next_quote", 2, 90, 10)


@pytest.mark.parametrize(
    "overrides",
    [
        {"fill": "mid"},
        {"latency_s": -1},
        {"max_wait_s": 0},
        {"fill_window_s": 0},
    ],
)
def test_settings_reject_bad_fill_values(overrides):
    with pytest.raises(ValueError):
        make(**overrides)


def test_fill_is_part_of_the_hash():
    assert make(fill="trades").settings_hash() != make().settings_hash()


def test_baseline_defaults():
    s = make()

    assert (s.baseline, s.baseline_n) == ("momentum", 1)


@pytest.mark.parametrize("kind", BASELINES)
def test_settings_accept_every_baseline(kind):
    s = make(signal="baseline", baseline=kind, baseline_n=3)

    assert (s.signal, s.baseline, s.baseline_n) == ("baseline", kind, 3)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"baseline": "Up"}, "unknown baseline 'Up'"),
        ({"baseline_n": 0}, "baseline_n must be at least 1, got 0"),
        ({"signal": "baseline", "mode": "intrabar"}, "after close only"),
    ],
)
def test_settings_reject_bad_baseline_values(overrides, message):
    with pytest.raises(ValueError, match=re.escape(message)):
        make(**overrides)


def test_intrabar_is_fine_for_the_other_signals_with_a_baseline_chosen():
    assert make(signal="mid", mode="intrabar", baseline="up").mode == "intrabar"


def _round_trip(s):
    return settings_from_dict(json.loads(s.canonical_json()))


@pytest.mark.parametrize(
    "s",
    [
        make(),
        make(signal="baseline", baseline="drift", baseline_n=3),
        make(fill="trades", latency_s=5, fill_window_s=20, max_wait_s=30),
        make(trend_filter="against", vol_filter="mid", min_strength=0.25, first_touch_only=True),
        make(
            signal="smt",
            smt=SmtCfg(cycles=frozenset({"30M"}), state="new", min_corr=2, tol_pct=0.1),
            smt_tfs=("5m", "15m"),
            smt_rule="all",
        ),
        make(
            mode="intrabar",
            max_minute=3,
            tfs=("1m", "5m"),
            mid=MidReactionCfg(kinds=frozenset({"EQ"}), touch="band"),
            sessions=frozenset({"london"}),
            hours=frozenset({1, 2}),
            weekdays=frozenset({0, 4}),
            po3=4,
        ),
    ],
)
def test_settings_from_dict_round_trips(s):
    assert _round_trip(s) == s


def test_settings_from_dict_rejects_unknown_keys():
    d = json.loads(make().canonical_json())
    d["bogus"] = 1

    with pytest.raises(ValueError, match="bogus"):
        settings_from_dict(d)


def test_settings_from_dict_rejects_unknown_nested_keys():
    d = json.loads(make().canonical_json())
    d["smt"]["bogus"] = 1

    with pytest.raises(ValueError, match="bogus"):
        settings_from_dict(d)


def test_settings_from_dict_takes_defaults_for_missing_keys():
    s = settings_from_dict({"asset": "btc", "duration": "5m", "start_ts": START, "end_ts": END})

    assert s == make()


def test_settings_from_dict_rejects_unknown_mid_keys():
    d = json.loads(make().canonical_json())
    d["mid"]["bogus"] = 1

    with pytest.raises(ValueError, match="bogus"):
        settings_from_dict(d)


def test_settings_from_dict_still_validates_values():
    with pytest.raises(ValueError, match="fill"):
        settings_from_dict({"asset": "btc", "duration": "5m", "start_ts": START, "end_ts": END, "fill": "bogus"})


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"trend_filter": "up"}, "unknown trend_filter 'up'"),
        ({"trend_filter": "With"}, "unknown trend_filter 'With'"),
        ({"vol_filter": "extreme"}, "unknown vol_filter 'extreme'"),
        ({"vol_filter": "unknown"}, "unknown vol_filter 'unknown'"),
        ({"min_strength": -0.1}, "min_strength must be at least 0, got -0.1"),
    ],
)
def test_settings_reject_bad_gate_values(overrides, message):
    with pytest.raises(ValueError, match=message):
        make(**overrides)


@pytest.mark.parametrize("trend_filter", TREND_FILTERS)
@pytest.mark.parametrize("vol_filter", VOL_FILTERS)
def test_settings_accept_every_gate_value(trend_filter, vol_filter):
    s = make(trend_filter=trend_filter, vol_filter=vol_filter, min_strength=0.0)

    assert (s.trend_filter, s.vol_filter) == (trend_filter, vol_filter)
