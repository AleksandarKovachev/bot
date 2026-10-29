import pytest

from po3bt.data.bars import TF_SECONDS
from po3bt.indicator.cycles import runs_on
from po3bt.search.space import (
    CONFIG_HOLDOUT_FRAC,
    FILTERS,
    FILTERS_BY_ID,
    filters_for,
    fixed_configs,
    sample_configs,
    with_filter,
)
from po3bt.search.spec import FinderSpec, effective_start
from po3bt.settings import TREND_FILTERS, VOL_FILTERS
from po3bt.timeutil import REGIME_CUTOVER_2

END = REGIME_CUTOVER_2 + 30 * 86400


def make(**overrides):
    base = {"asset": "btc", "duration": "15m", "start_ts": REGIME_CUTOVER_2, "end_ts": END}
    return FinderSpec(**{**base, **overrides})


def test_filters_has_twenty_unique_ids():
    ids = [f.id for f in FILTERS]

    assert len(ids) == 20
    assert len(set(ids)) == 20
    assert ids[0] == "all|0.99"
    assert ids[1] == "all|0.60"
    assert ids[4] == "Asia|0.99"
    assert ids[-1] == "no-none|0.52"


def test_filters_sessions_and_caps():
    by_id = {f.id: f for f in FILTERS}

    assert by_id["all|0.99"].sessions is None
    assert by_id["London|0.55"].sessions == frozenset({"London"})
    assert by_id["no-none|0.60"].sessions == frozenset({"Asia", "London", "NY"})
    assert by_id["NY|0.52"].price_cap == 0.52


def test_fixed_configs_with_all_families_is_three_plus_nine():
    configs = fixed_configs(make())

    assert len(configs) == 12
    assert [c.signal for c in configs[:3]] == ["mid", "smt", "confluence"]
    baselines = [(c.baseline, c.baseline_n) for c in configs if c.signal == "baseline"]
    assert len(baselines) == 9
    assert ("up", 1) in baselines
    assert ("down", 1) in baselines
    assert ("drift", 1) in baselines
    assert {("momentum", n) for n in (1, 2, 3)} <= set(baselines)
    assert {("mean_reversion", n) for n in (1, 2, 3)} <= set(baselines)


def test_fixed_configs_respects_the_families():
    signals = [c.signal for c in fixed_configs(make(families=("mid",)))]

    assert signals == ["mid"] + ["baseline"] * 9
    assert [c.signal for c in fixed_configs(make(families=("baseline",)))] == ["baseline"] * 9


def test_sample_configs_is_deterministic_per_seed():
    spec = make(budget=40, seed=3)

    first = [c.settings_hash() for c in sample_configs(spec)]
    second = [c.settings_hash() for c in sample_configs(spec)]
    other = [c.settings_hash() for c in sample_configs(make(budget=40, seed=4))]

    assert first == second
    assert first != other


def test_sample_configs_are_distinct_and_fill_the_budget():
    configs = sample_configs(make(budget=40))

    assert len({c.settings_hash() for c in configs}) == len(configs) == 40


def test_sample_configs_budget_below_fixed_returns_the_fixed():
    spec = make(budget=1)

    assert [c.settings_hash() for c in sample_configs(spec)] == [
        c.settings_hash() for c in fixed_configs(spec)
    ]


def test_sample_configs_take_range_and_fill_from_the_spec():
    spec = make(budget=40, start_ts=1000, fill="trades", premium=0.02, latency_s=5, stake=7.0)

    for c in sample_configs(spec):
        assert c.asset == "btc"
        assert c.duration == "15m"
        assert c.start_ts == effective_start(spec)
        assert c.end_ts == spec.end_ts
        assert c.holdout_frac == CONFIG_HOLDOUT_FRAC  # the finder never reads it
        assert (c.fill, c.premium, c.latency_s, c.stake) == ("trades", 0.02, 5, 7.0)
        assert c.price_cap == 0.99
        assert c.sessions is None
        assert c.hours is None
        assert c.weekdays is None


def test_sample_configs_draw_intrabar_only_when_asked():
    after_close = sample_configs(make(budget=60))
    both = sample_configs(make(budget=120, modes=("after_close", "intrabar")))

    assert {c.mode for c in after_close} == {"after_close"}
    assert {c.mode for c in both} == {"after_close", "intrabar"}
    assert all(c.signal != "baseline" for c in both if c.mode == "intrabar")
    assert all(c.confluence_k == 0 for c in both if c.mode == "intrabar")


def test_sample_configs_smt_cycles_run_on_a_drawn_timeframe():
    fixed = 2 + 9  # two families and the nine baselines
    drawn = sample_configs(make(budget=80, families=("smt", "confluence")))[fixed:]

    assert len(drawn) == 69
    for c in drawn:
        secs = [TF_SECONDS[tf] for tf in c.smt_tfs]
        assert all(any(runs_on(cy, s) for s in secs) for cy in c.smt.cycles)
        assert 1 <= c.smt.min_corr <= 3


def test_sample_configs_respect_ranges():
    for c in sample_configs(make(budget=80, modes=("after_close", "intrabar"))):
        assert 1 <= len(c.tfs) <= 3
        assert len(c.tfs) > 1 or c.rule == "any"
        if c.max_minute is not None:
            assert 1 <= c.max_minute <= 14


def test_sample_configs_draw_sorted_timeframes():
    for c in sample_configs(make(budget=40)):
        assert list(c.tfs) == sorted(c.tfs, key=TF_SECONDS.__getitem__)
        assert list(c.smt_tfs) == sorted(c.smt_tfs, key=TF_SECONDS.__getitem__)


def test_sample_configs_never_draw_atleast_equivalent_to_all():
    for c in sample_configs(make(budget=200)):
        if c.rule == "atleast":
            assert c.rule_n < len(c.tfs)
        if c.smt_rule == "atleast":
            assert c.smt_rule_n < len(c.smt_tfs)


def test_filters_for_sizes_and_caps():
    assert [len(filters_for(p)) for p in ("conservative", "balanced", "aggressive")] == [10, 20, 10]
    assert filters_for("balanced") == FILTERS
    assert {f.price_cap for f in filters_for("conservative")} == {0.55, 0.52}
    assert {f.price_cap for f in filters_for("aggressive")} == {0.99, 0.60}


def test_every_profile_filter_is_a_balanced_filter():
    balanced = {f.id: f for f in FILTERS}

    for profile in ("conservative", "aggressive"):
        assert all(balanced[f.id] == f for f in filters_for(profile))


def test_filters_for_rejects_an_unknown_profile():
    with pytest.raises(ValueError, match="unknown profile"):
        filters_for("reckless")


def test_sampled_gates_vary_and_the_a_gates_only_apply_to_a_families():
    configs = sample_configs(make(budget=400, seed=5, families=("mid", "smt", "confluence")))
    sampled = [c for c in configs if c.signal != "baseline"]

    assert {c.trend_filter for c in sampled} == set(TREND_FILTERS)
    assert {c.vol_filter for c in sampled} == set(VOL_FILTERS)
    a_families = [c for c in sampled if c.signal in ("mid", "confluence")]
    assert {c.min_strength for c in a_families} == {0.0, 0.25, 0.5, 1.0}
    assert {c.first_touch_only for c in a_families} == {True, False}
    for c in sampled:
        if c.signal == "smt":
            assert (c.min_strength, c.first_touch_only) == (0.0, False)


def test_fixed_and_baseline_configs_keep_every_gate_off():
    for c in fixed_configs(make()):
        gates = (c.trend_filter, c.vol_filter, c.min_strength, c.first_touch_only)
        assert gates == ("off", "off", 0.0, False)


def test_min_strength_is_only_drawn_where_it_can_change_the_bets():
    configs = sample_configs(make(budget=600, seed=2, families=("mid", "confluence")))
    by_rule = {}
    for c in configs:
        if c.signal != "baseline":
            by_rule.setdefault(c.mid.close_rule, set()).add(c.min_strength)

    assert by_rule["outside_band"] == {0.0}
    assert by_rule["inside_band"] == {0.0, 0.25, 0.5}
    assert by_rule["beyond_mid"] == {0.0, 0.25, 0.5, 1.0}
    assert by_rule["any"] == {0.0, 0.25, 0.5, 1.0}


def test_the_holdout_fraction_does_not_change_the_sampled_configurations():
    twenty, thirty = make(budget=40, holdout_frac=0.2), make(budget=40, holdout_frac=0.3)

    assert [c.settings_hash() for c in sample_configs(twenty)] == [
        c.settings_hash() for c in sample_configs(thirty)
    ]
    assert CONFIG_HOLDOUT_FRAC == FinderSpec.__dataclass_fields__["holdout_frac"].default


def test_with_filter_applies_the_filters_sessions_and_cap():
    base = sample_configs(make(budget=1))[0]

    s = with_filter(base, "no-none|0.55")

    assert (s.sessions, s.price_cap) == (frozenset({"Asia", "London", "NY"}), 0.55)
    assert with_filter(base, "all|0.99") == base
    assert set(FILTERS_BY_ID) == {f.id for f in FILTERS}
