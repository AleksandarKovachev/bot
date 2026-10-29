import hashlib
import json
from dataclasses import asdict, dataclass, field, fields

from po3bt.signals.combine import RULES
from po3bt.signals.mid_reaction import MidReactionCfg
from po3bt.signals.smt_signal import SmtCfg

MODES = ("after_close", "intrabar")
# mid is signal A (the PO3 mid reaction), smt is signal B (SMT), confluence is C (A and B agree)
SIGNALS = ("mid", "smt", "confluence", "baseline")
# the baseline signals every candidate has to beat
BASELINES = ("up", "down", "momentum", "mean_reversion", "drift")
FILLS = ("next_quote", "trades", "last_quote")
TREND_FILTERS = ("off", "with", "against")  # keep only bets with / against the 1h trend
VOL_FILTERS = ("off", "low", "mid", "high")  # keep only bets in this volatility bucket


@dataclass(frozen=True)
class BacktestSettings:
    asset: str
    duration: str
    start_ts: int
    end_ts: int
    tfs: tuple[str, ...] = ("5m",)
    rule: str = "any"
    rule_n: int = 1
    mid: MidReactionCfg = field(default_factory=MidReactionCfg)
    po3: str | int = "Auto"
    dr_width: str = "Auto"
    stake: float = 10.0
    premium: float = 0.01
    price_cap: float = 0.99
    sessions: frozenset[str] | None = None
    hours: frozenset[int] | None = None
    weekdays: frozenset[int] | None = None
    holdout_frac: float = 0.3
    mode: str = "after_close"
    max_minute: int | None = None  # intrabar only; max_minute_for resolves it per duration
    signal: str = "mid"
    smt: SmtCfg = field(default_factory=SmtCfg)
    smt_tfs: tuple[str, ...] = ("5m",)  # B's timeframes; tfs, rule and rule_n are A's
    smt_rule: str = "any"
    smt_rule_n: int = 1
    confluence_k: int = 0  # confluence: B agrees at A's window or up to k windows before it
    fill: str = "next_quote"  # how a bet is priced: see po3bt.sim.fees
    latency_s: int = 2  # seconds between the decision and the earliest fill
    max_wait_s: int = 90  # next_quote: how long after the latency a quote may come
    fill_window_s: int = 10  # trades: how long after the latency the buys are walked
    baseline: str = "momentum"  # signal "baseline": which rule
    baseline_n: int = 1  # momentum and mean_reversion: the look-back in market windows
    trend_filter: str = "off"  # gate: the bet's direction relative to the 1h trend
    vol_filter: str = "off"  # gate: the volatility bucket of the decision
    min_strength: float = 0.0  # gate: A's reaction strength; bets without A pass
    first_touch_only: bool = False  # gate: only the first signal on a (mid, dir) level

    def __post_init__(self):
        if self.mode not in MODES:
            raise ValueError(f"unknown mode {self.mode!r}, expected one of {list(MODES)}")
        if self.max_minute is not None and self.max_minute < 1:
            raise ValueError(f"max_minute must be at least 1, got {self.max_minute}")
        if self.signal not in SIGNALS:
            raise ValueError(f"unknown signal {self.signal!r}, expected one of {list(SIGNALS)}")
        if self.smt_rule not in RULES:
            raise ValueError(
                f"unknown smt_rule {self.smt_rule!r}, expected one of {sorted(RULES)}"
            )
        if self.smt_rule_n < 1:
            raise ValueError(f"smt_rule_n must be at least 1, got {self.smt_rule_n}")
        if self.confluence_k < 0:
            raise ValueError(f"confluence_k must be at least 0, got {self.confluence_k}")
        if self.fill not in FILLS:
            raise ValueError(f"unknown fill {self.fill!r}, expected one of {list(FILLS)}")
        if self.latency_s < 0:
            raise ValueError(f"latency_s must be at least 0, got {self.latency_s}")
        if self.max_wait_s < 1:
            raise ValueError(f"max_wait_s must be at least 1, got {self.max_wait_s}")
        if self.fill_window_s < 1:
            raise ValueError(f"fill_window_s must be at least 1, got {self.fill_window_s}")
        if self.baseline not in BASELINES:
            raise ValueError(
                f"unknown baseline {self.baseline!r}, expected one of {list(BASELINES)}"
            )
        if self.baseline_n < 1:
            raise ValueError(f"baseline_n must be at least 1, got {self.baseline_n}")
        if self.trend_filter not in TREND_FILTERS:
            raise ValueError(
                f"unknown trend_filter {self.trend_filter!r}, expected one of "
                f"{list(TREND_FILTERS)}"
            )
        if self.vol_filter not in VOL_FILTERS:
            raise ValueError(
                f"unknown vol_filter {self.vol_filter!r}, expected one of {list(VOL_FILTERS)}"
            )
        if self.min_strength < 0:
            raise ValueError(f"min_strength must be at least 0, got {self.min_strength}")
        if self.signal == "baseline" and self.mode == "intrabar":
            raise ValueError("the baseline signal is decided after close only, not intrabar")

    def canonical_json(self) -> str:
        return json.dumps(
            asdict(self), sort_keys=True, separators=(",", ":"), default=_sorted_members
        )

    def settings_hash(self) -> str:
        """SHA-1 of the settings as canonical JSON: sorted keys, frozensets as sorted lists.

        Equal settings hash equally in every process, so the hash can key caches and count
        the distinct configurations tried on a range.
        """
        return hashlib.sha1(self.canonical_json().encode("utf-8")).hexdigest()


def _sorted_members(value: object) -> list:
    if isinstance(value, frozenset):
        return sorted(value)
    raise TypeError(f"{type(value).__name__} is not JSON serializable")


def settings_from_dict(d: dict) -> BacktestSettings:
    """Rebuild settings from json.loads(canonical_json()); missing keys take the defaults."""
    d = dict(d)
    unknown = set(d) - {f.name for f in fields(BacktestSettings)}
    if unknown:
        raise ValueError(f"unknown settings keys {sorted(unknown)}")
    if "mid" in d:
        d["mid"] = _nested(MidReactionCfg, d["mid"], "kinds")
    if "smt" in d:
        d["smt"] = _nested(SmtCfg, d["smt"], "cycles")
    for name in ("tfs", "smt_tfs"):
        if name in d:
            d[name] = tuple(d[name])
    for name in ("sessions", "hours", "weekdays"):
        if d.get(name) is not None:
            d[name] = frozenset(d[name])
    return BacktestSettings(**d)


def _nested(cls, values: dict, set_field: str):
    values = dict(values)
    unknown = set(values) - {f.name for f in fields(cls)}
    if unknown:
        raise ValueError(f"unknown {cls.__name__} keys {sorted(unknown)}")
    if set_field in values:
        values[set_field] = frozenset(values[set_field])
    return cls(**values)
