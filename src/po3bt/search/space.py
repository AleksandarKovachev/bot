import random
from dataclasses import dataclass, replace

from po3bt.data.bars import TF_SECONDS
from po3bt.indicator.cycles import DEFAULT_CYCLES, runs_on
from po3bt.indicator.po3 import DR_WIDTH
from po3bt.indicator.smt import CORRELATES
from po3bt.search.spec import FinderSpec, check_profile, effective_start
from po3bt.settings import TREND_FILTERS, VOL_FILTERS, BacktestSettings
from po3bt.signals.mid_reaction import (
    BAND_KINDS,
    CLOSE_RULES,
    DIRECTIONS,
    TOUCHES,
    MidReactionCfg,
)
from po3bt.signals.smt_signal import SMT_STATES, SmtCfg
from po3bt.ui_model import available_tfs, window_minutes

SESSION_SETS = (
    ("all", None),
    ("Asia", frozenset({"Asia"})),
    ("London", frozenset({"London"})),
    ("NY", frozenset({"NY"})),
    ("no-none", frozenset({"Asia", "London", "NY"})),
)
PRICE_CAPS = (0.99, 0.60, 0.55, 0.52)
PROFILE_CAPS = {
    "conservative": (0.55, 0.52),
    "balanced": PRICE_CAPS,
    "aggressive": (0.99, 0.60),
}
MIN_STRENGTHS = (0.0, 0.25, 0.5, 1.0)
FIRST_TOUCH_P = 0.5
A_FAMILIES = ("mid", "confluence")  # the families that read the mid reaction (A)
TOL_PCTS = (0.0, 0.01, 0.05)
CONFLUENCE_KS = (0, 1, 2)
RULE_KINDS = ("any", "all", "atleast")
MAX_TFS = 3
ATTEMPTS_PER_BUDGET = 50


@dataclass(frozen=True)
class Filter:
    id: str
    sessions: frozenset[str] | None
    price_cap: float


def filters_for(profile: str) -> tuple[Filter, ...]:
    check_profile(profile)
    return tuple(
        Filter(f"{name}|{cap:.2f}", sessions, cap)
        for name, sessions in SESSION_SETS
        for cap in PROFILE_CAPS[profile]
    )


FILTERS = filters_for("balanced")  # every filter id: the other profiles use a subset
FILTERS_BY_ID = {f.id: f for f in FILTERS}
# every baseline is compared on this filter before the holdout, whatever the profile
BASELINE_FILTER = Filter("all|0.99", None, 0.99)
# The finder never reads a bet's holdout column (it cuts at holdout_start itself), so every
# configuration carries this one holdout_frac: a new Holdout % keeps the same settings hashes
# and reuses the cached bets. What the report shows and hands over carries the spec's own.
CONFIG_HOLDOUT_FRAC = 0.2


def with_filter(s: BacktestSettings, filter_id: str) -> BacktestSettings:
    """The configuration with the filter applied by the engine: its sessions and price cap. The
    finder applies the filter to the bets after the backtest, which gives the same bets."""
    chosen = FILTERS_BY_ID[filter_id]
    return replace(s, sessions=chosen.sessions, price_cap=chosen.price_cap)


def _base(spec: FinderSpec, **overrides) -> BacktestSettings:
    return BacktestSettings(
        asset=spec.asset,
        duration=spec.duration,
        start_ts=effective_start(spec),
        end_ts=spec.end_ts,
        holdout_frac=CONFIG_HOLDOUT_FRAC,
        fill=spec.fill,
        premium=spec.premium,
        latency_s=spec.latency_s,
        stake=spec.stake,
        price_cap=0.99,
        **overrides,
    )


def fixed_configs(spec: FinderSpec) -> list[BacktestSettings]:
    configs = [_base(spec, signal=f) for f in spec.families if f != "baseline"]
    # the baselines are the bar the verdict compares against, so they are always run
    for name, ns in (("up", (1,)), ("down", (1,)), ("drift", (1,))):
        configs += [_base(spec, signal="baseline", baseline=name, baseline_n=n) for n in ns]
    for name in ("momentum", "mean_reversion"):
        configs += [_base(spec, signal="baseline", baseline=name, baseline_n=n) for n in (1, 2, 3)]
    return configs


def _strengths_for(close_rule: str) -> tuple[float, ...]:
    """Strengths that can change the bets under the close rule; the others share a hash.

    outside_band closes beyond the band edge, so the strength is always above 1; inside_band
    closes within it, so 1.0 would only keep the edge itself.
    """
    if close_rule == "outside_band":
        return (0.0,)
    if close_rule == "inside_band":
        return tuple(s for s in MIN_STRENGTHS if s < 1.0)
    return MIN_STRENGTHS


def _draw_tfs(rng: random.Random, available: list[str]) -> tuple[str, ...]:
    size = rng.randint(1, min(MAX_TFS, len(available)))
    return tuple(sorted(rng.sample(available, size), key=TF_SECONDS.__getitem__))


def _draw_rule(rng: random.Random, tfs: tuple[str, ...]) -> tuple[str, int]:
    if len(tfs) == 1:
        return "any", 1
    # atleast with rule_n == size is "all", so it needs at least three timeframes
    rule = rng.choice(RULE_KINDS if len(tfs) >= 3 else ("any", "all"))
    return rule, rng.randint(2, len(tfs) - 1) if rule == "atleast" else 1


def _draw_smt(rng: random.Random, spec: FinderSpec, available: list[str]):
    while True:
        tfs = _draw_tfs(rng, available)
        runnable = sorted(
            c for c in DEFAULT_CYCLES if any(runs_on(c, TF_SECONDS[tf]) for tf in tfs)
        )
        if runnable:
            break
    cycles = frozenset(rng.sample(runnable, rng.randint(1, min(3, len(runnable)))))
    cfg = SmtCfg(
        cycles=cycles,
        state=rng.choice(SMT_STATES),
        min_corr=rng.randint(1, len(CORRELATES[spec.asset])),
        tol_pct=rng.choice(TOL_PCTS),
    )
    rule, rule_n = _draw_rule(rng, tfs)
    return cfg, tfs, rule, rule_n


def _draw(rng: random.Random, spec: FinderSpec) -> BacktestSettings:
    families = [f for f in spec.families if f != "baseline"]
    family = rng.choice(families)
    mode = rng.choice(spec.modes)
    available = available_tfs(spec.duration)
    fields: dict = {"signal": family, "mode": mode}

    if family in ("mid", "confluence"):
        tfs = _draw_tfs(rng, available)
        rule, rule_n = _draw_rule(rng, tfs)
        kinds = frozenset(rng.sample(sorted(BAND_KINDS), rng.randint(1, len(BAND_KINDS))))
        fields.update(
            tfs=tfs,
            rule=rule,
            rule_n=rule_n,
            mid=MidReactionCfg(
                kinds=kinds,
                touch=rng.choice(sorted(TOUCHES)),
                close_rule=rng.choice(sorted(CLOSE_RULES)),
                direction=rng.choice(sorted(DIRECTIONS)),
            ),
            po3="Auto",
            dr_width=rng.choice(list(DR_WIDTH)),
        )
    if family in ("smt", "confluence"):
        cfg, tfs, rule, rule_n = _draw_smt(rng, spec, available)
        fields.update(smt=cfg, smt_tfs=tfs, smt_rule=rule, smt_rule_n=rule_n)
    if family == "confluence" and mode == "after_close":
        fields["confluence_k"] = rng.choice(CONFLUENCE_KS)
    fields["trend_filter"] = rng.choice(TREND_FILTERS)
    fields["vol_filter"] = rng.choice(VOL_FILTERS)
    if family in A_FAMILIES:
        fields["min_strength"] = rng.choice(_strengths_for(fields["mid"].close_rule))
        fields["first_touch_only"] = rng.random() < FIRST_TOUCH_P
    if mode == "intrabar":
        fields["max_minute"] = rng.randint(1, window_minutes(spec.duration) - 1)
    return _base(spec, **fields)


def sample_configs(spec: FinderSpec) -> list[BacktestSettings]:
    configs = fixed_configs(spec)
    seen = {c.settings_hash() for c in configs}
    target = max(spec.budget, len(configs))
    rng = random.Random(spec.seed)
    non_baseline = [f for f in spec.families if f != "baseline"]
    attempts = 0
    while non_baseline and len(configs) < target and attempts < ATTEMPTS_PER_BUDGET * spec.budget:
        attempts += 1
        config = _draw(rng, spec)
        digest = config.settings_hash()
        if digest not in seen:
            seen.add(digest)
            configs.append(config)
    return configs
