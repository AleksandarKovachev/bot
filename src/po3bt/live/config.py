"""The live engine's JSON config: what to watch, on which timeframes, and which alerts to send."""

import json
from dataclasses import dataclass, field
from pathlib import Path

from po3bt.indicator.cycles import CYCLES
from po3bt.indicator.po3 import KINDS
from po3bt.indicator.smt import MAX_CORRELATES

FEEDS = ("oanda", "binance", "mt5")
TIMEFRAMES = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400}
ALERT_KINDS = ("new", "gone", "protected", "broken", "new_dealing_range")
DEFAULT_ALERTS = {"new": True, "gone": False, "protected": False, "broken": False,
                  "new_dealing_range": False}
DEFAULT_CYCLES = ("30M", "90M", "AM/PM", "SESS", "D", "W")  # ICT SMT Cycles v29.x defaults
# Bars loaded per timeframe at start-up: enough for a full previous Week on 1m (W needs two).
DEFAULT_WARMUP = {"1m": 20000, "5m": 6000, "15m": 3000, "30m": 2000, "1h": 2000, "4h": 1500,
                  "1d": 800}


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Correlate:
    symbol: str
    short: str
    inverted: bool = False


@dataclass(frozen=True)
class Instrument:
    feed: str
    symbol: str
    label: str
    short: str
    kind: str
    mintick: float
    correlates: tuple[Correlate, ...] = ()
    timeframes: tuple[str, ...] = ()


@dataclass(frozen=True)
class LiveConfig:
    instruments: tuple[Instrument, ...]
    timeframes: tuple[str, ...] = ("1m", "5m", "15m", "1h")
    cycles: frozenset[str] = frozenset(DEFAULT_CYCLES)
    tolerance_pct: float = 0.0
    warmup_bars: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_WARMUP))
    poll_delay_seconds: float = 5.0
    data_dir: Path = Path("data/live")
    oanda_env: str = "practice"
    mt5_path: str | None = None
    mt5_server_clock: str = "ny+7"  # the MT5 server's clock: New York + 7 h (Vantage) or utc
    alerts: dict[str, bool] = field(default_factory=lambda: dict(DEFAULT_ALERTS))

    def timeframes_of(self, inst: Instrument) -> tuple[str, ...]:
        return inst.timeframes or self.timeframes

    def feeds(self) -> set[str]:
        return {inst.feed for inst in self.instruments}


def _timeframes(raw, where: str) -> tuple[str, ...]:
    tfs = tuple(raw)
    unknown = [tf for tf in tfs if tf not in TIMEFRAMES]
    if unknown or not tfs:
        raise ConfigError(
            f"{where}: timeframes must be some of {list(TIMEFRAMES)}, got {list(tfs)}"
        )
    return tuple(sorted(set(tfs), key=TIMEFRAMES.__getitem__))


def _instrument(raw: dict, where: str) -> Instrument:
    try:
        symbol = str(raw["symbol"])
        feed = str(raw["feed"])
    except KeyError as exc:
        raise ConfigError(f"{where} lacks {exc.args[0]!r}") from None
    if feed not in FEEDS:
        raise ConfigError(f"{where}: feed must be one of {list(FEEDS)}, got {feed!r}")
    kind = raw.get("kind", "other")
    if kind not in KINDS:
        raise ConfigError(f"{where}: kind must be one of {list(KINDS)}, got {kind!r}")
    correlates = tuple(
        Correlate(str(c["symbol"]), str(c.get("short", c["symbol"])), bool(c.get("inverted")))
        for c in raw.get("correlates", [])
    )
    if len(correlates) > MAX_CORRELATES:
        raise ConfigError(f"{where}: at most {MAX_CORRELATES} correlates, got {len(correlates)}")
    mintick = float(raw.get("mintick", 0.01))
    if not mintick > 0:
        raise ConfigError(f"{where}: mintick must be positive, got {mintick}")
    tfs = _timeframes(raw["timeframes"], where) if "timeframes" in raw else ()
    return Instrument(
        feed=feed,
        symbol=symbol,
        label=str(raw.get("label", symbol)),
        short=str(raw.get("short", symbol)),
        kind=kind,
        mintick=mintick,
        correlates=correlates,
        timeframes=tfs,
    )


def _server_clock(value) -> str:
    if value not in ("ny+7", "utc"):
        raise ConfigError(f"mt5_server_clock must be 'ny+7' or 'utc', got {value!r}")
    return value


def parse_config(raw: dict) -> LiveConfig:
    instruments = tuple(
        _instrument(item, f"instruments[{i}]") for i, item in enumerate(raw.get("instruments", []))
    )
    if not instruments:
        raise ConfigError("the config lists no instruments")
    cycles = frozenset(raw.get("cycles", DEFAULT_CYCLES))
    if not cycles or not cycles <= set(CYCLES):
        raise ConfigError(f"cycles must be some of {list(CYCLES)}, got {sorted(cycles)}")
    alerts = dict(DEFAULT_ALERTS)
    for name, on in raw.get("alerts", {}).items():
        if name not in ALERT_KINDS:
            raise ConfigError(f"unknown alert {name!r}, expected some of {list(ALERT_KINDS)}")
        alerts[name] = bool(on)
    warmup = dict(DEFAULT_WARMUP)
    for tf, bars in raw.get("warmup_bars", {}).items():
        if tf not in TIMEFRAMES or int(bars) < 1:
            raise ConfigError(f"warmup_bars: {tf!r}: {bars!r} is not a timeframe and a bar count")
        warmup[tf] = int(bars)
    tolerance = float(raw.get("tolerance_pct", 0.0))
    if tolerance < 0:
        raise ConfigError(f"tolerance_pct must be >= 0, got {tolerance}")
    return LiveConfig(
        instruments=instruments,
        timeframes=_timeframes(raw.get("timeframes", ("1m", "5m", "15m", "1h")), "timeframes"),
        cycles=cycles,
        tolerance_pct=tolerance,
        warmup_bars=warmup,
        poll_delay_seconds=float(raw.get("poll_delay_seconds", 5.0)),
        data_dir=Path(raw.get("data_dir", "data/live")),
        oanda_env=str(raw.get("oanda_env", "practice")),
        mt5_path=str(raw["mt5_path"]) if raw.get("mt5_path") else None,
        mt5_server_clock=_server_clock(raw.get("mt5_server_clock", "ny+7")),
        alerts=alerts,
    )


def load_config(path: Path) -> LiveConfig:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{path} is not valid JSON: {exc}") from None
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} must hold a JSON object")
    return parse_config(raw)
