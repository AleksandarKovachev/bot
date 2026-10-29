import hashlib
import json
from dataclasses import asdict, dataclass, field

from po3bt.signals.combine import RULES
from po3bt.signals.mid_reaction import MidReactionCfg
from po3bt.signals.smt_signal import SmtCfg

MODES = ("after_close", "intrabar")
# mid is signal A (the PO3 mid reaction), smt is signal B (SMT), confluence is C (A and B agree)
SIGNALS = ("mid", "smt", "confluence")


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
