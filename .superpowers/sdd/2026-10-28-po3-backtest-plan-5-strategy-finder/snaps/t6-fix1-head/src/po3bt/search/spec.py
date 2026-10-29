import json
import math
from dataclasses import asdict, dataclass

from po3bt.settings import FILLS, MODES, SIGNALS
from po3bt.sim.backtest import SYMBOLS
from po3bt.timeutil import REGIME_CUTOVER_1, REGIME_CUTOVER_2

REGIMES = ("current", "all")
PROFILES = ("conservative", "balanced", "aggressive")


def check_profile(profile: str) -> None:
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}, expected one of {list(PROFILES)}")


class FinderError(Exception):
    pass


@dataclass(frozen=True)
class FinderSpec:
    asset: str
    duration: str
    start_ts: int
    end_ts: int
    regime: str = "current"
    holdout_frac: float = 0.2
    families: tuple[str, ...] = ("mid", "smt", "confluence", "baseline")
    modes: tuple[str, ...] = ("after_close",)
    budget: int = 300
    fill: str = "next_quote"
    premium: float = 0.01
    latency_s: int = 2
    seed: int = 0
    min_bets_per_fold: int = 20
    stake: float = 10.0
    profile: str = "balanced"

    def __post_init__(self):
        if self.asset not in SYMBOLS:
            raise ValueError(f"unsupported asset {self.asset!r}, expected one of {list(SYMBOLS)}")
        if self.regime not in REGIMES:
            raise ValueError(f"unknown regime {self.regime!r}, expected one of {list(REGIMES)}")
        check_profile(self.profile)
        if self.fill == "last_quote" or self.fill not in FILLS:
            allowed = [f for f in FILLS if f != "last_quote"]
            raise ValueError(f"unknown fill {self.fill!r}, expected one of {allowed}")
        if not self.families or not set(self.families) <= set(SIGNALS):
            raise ValueError(f"families must be a non-empty subset of {list(SIGNALS)}")
        if not self.modes or not set(self.modes) <= set(MODES):
            raise ValueError(f"modes must be a non-empty subset of {list(MODES)}")
        if self.budget < 1:
            raise ValueError(f"budget must be at least 1, got {self.budget}")
        if not 0 < self.holdout_frac < 1:
            raise ValueError(f"holdout_frac must be in (0, 1), got {self.holdout_frac}")
        if self.end_ts <= self.start_ts:
            raise ValueError("end_ts must be after start_ts")

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> "FinderSpec":
        data = json.loads(text)
        for name in ("families", "modes"):
            if name in data:
                data[name] = tuple(data[name])
        return cls(**data)


def effective_start(spec: FinderSpec) -> int:
    start = spec.start_ts
    if spec.regime == "current":
        if spec.duration == "5m":
            start = max(start, REGIME_CUTOVER_2)
        elif spec.duration == "15m":
            start = max(start, REGIME_CUTOVER_1)
    if start >= spec.end_ts:
        raise ValueError("the range has no data in the current regime")
    return start


def holdout_start(spec: FinderSpec) -> int:
    start = effective_start(spec)
    return math.ceil(start + (1 - spec.holdout_frac) * (spec.end_ts - start))
