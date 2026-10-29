import dataclasses
import json

import pytest
from fixtures.synthetic_cache import build_synthetic_cache

from po3bt.search.spec import PROFILES, FinderError, FinderSpec, effective_start, holdout_start
from po3bt.sim.backtest import run_backtest
from po3bt.timeutil import REGIME_CUTOVER_1, REGIME_CUTOVER_2

END = REGIME_CUTOVER_2 + 30 * 86400


def make(**overrides):
    base = {"asset": "btc", "duration": "5m", "start_ts": 1000, "end_ts": END}
    return FinderSpec(**{**base, **overrides})


def test_defaults_match_the_brief():
    spec = make()

    assert spec.regime == "current"
    assert spec.holdout_frac == 0.2
    assert spec.families == ("mid", "smt", "confluence", "baseline")
    assert spec.modes == ("after_close",)
    assert spec.budget == 300
    assert (spec.fill, spec.premium, spec.latency_s) == ("next_quote", 0.01, 2)
    assert (spec.seed, spec.min_bets_per_fold, spec.stake) == (0, 20, 10.0)
    assert spec.profile == "balanced"


def test_json_round_trip():
    spec = make(families=("mid", "smt"), modes=("after_close", "intrabar"), seed=7)

    assert FinderSpec.from_json(spec.to_json()) == spec


def test_finder_error_is_an_exception():
    assert issubclass(FinderError, Exception)


@pytest.mark.parametrize(
    "overrides",
    [
        {"asset": "nope"},
        {"fill": "last_quote"},
        {"fill": "nope"},
        {"families": ()},
        {"families": ("mid", "nope")},
        {"modes": ()},
        {"modes": ("nope",)},
        {"budget": 0},
        {"holdout_frac": 0.0},
        {"holdout_frac": 1.0},
        {"end_ts": 1000},
        {"end_ts": 999},
    ],
)
def test_invalid_spec_raises_value_error(overrides):
    with pytest.raises(ValueError):
        make(**overrides)


@pytest.mark.parametrize(
    ("duration", "start_ts", "expected"),
    [
        ("5m", 1000, REGIME_CUTOVER_2),
        ("5m", REGIME_CUTOVER_2 + 5, REGIME_CUTOVER_2 + 5),
        ("15m", 1000, REGIME_CUTOVER_1),
        ("15m", REGIME_CUTOVER_1 + 60, REGIME_CUTOVER_1 + 60),
        ("1h", 1000, 1000),
    ],
)
def test_effective_start_current_regime(duration, start_ts, expected):
    spec = make(duration=duration, start_ts=start_ts)

    assert effective_start(spec) == expected


def test_effective_start_all_regimes_keeps_the_start():
    spec = make(regime="all")

    assert effective_start(spec) == 1000


def test_effective_start_without_data_in_the_regime_raises():
    spec = make(end_ts=REGIME_CUTOVER_2)

    with pytest.raises(ValueError, match="no data in the current regime"):
        effective_start(spec)


@pytest.mark.parametrize("frac", [0.2, 0.37, 0.5, 0.6])
def test_holdout_start_matches_the_backtest_holdout_flag(tmp_path, frac):
    cfg = dataclasses.replace(build_synthetic_cache(tmp_path), fill="next_quote")
    spec = FinderSpec(
        asset=cfg.asset,
        duration=cfg.duration,
        start_ts=cfg.start_ts,
        end_ts=cfg.end_ts,
        regime="all",
        holdout_frac=frac,
    )
    bets = run_backtest(dataclasses.replace(cfg, holdout_frac=frac), tmp_path).bets

    boundary = holdout_start(spec)

    assert bets["holdout"].any()
    assert not bets["holdout"].all()
    assert list(bets["start_ts"] >= boundary) == list(bets["holdout"])


def test_holdout_start_is_the_ceiling_of_the_boundary():
    spec = make(duration="1h", start_ts=0, end_ts=1001, holdout_frac=0.5)

    assert holdout_start(spec) == 501


def test_profiles_are_the_three_and_round_trip():
    assert PROFILES == ("conservative", "balanced", "aggressive")
    for profile in PROFILES:
        assert FinderSpec.from_json(make(profile=profile).to_json()).profile == profile


def test_unknown_profile_is_rejected():
    with pytest.raises(ValueError, match="unknown profile"):
        make(profile="reckless")


def test_a_spec_json_without_a_profile_is_balanced():
    data = json.loads(make().to_json())
    del data["profile"]

    assert FinderSpec.from_json(json.dumps(data)).profile == "balanced"
