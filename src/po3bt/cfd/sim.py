"""CFD trades from signals: entry, stop, target and exit on 1m candles, scored in R multiples.

A signal at decision_ts (a bar close) enters at the open of the 1m candle that starts there, so
nothing after the decision is used. The stop sits beyond the SMT's extreme (the chart's high of a
bearish SMT, its low of a bullish one); the target is a multiple of that risk or a level of the
dealing range. Each later minute is checked for the stop FIRST, so a minute that reaches both
counts as a loss (1m candles do not say which came first). A trade still open after max_hold_s
exits at that minute's close. One trade at a time per instrument: signals while a trade is open
are skipped and counted.

R = (dir * (exit - entry) - cost) / risk, with risk = |entry - stop| and cost the round trip
(spread plus commission) in price units. A stop so close to the entry that the cost is over
max_cost_r of the risk is skipped (small_risk): no one can trade it, and its R would swamp every
average (a 0.01 stop against a 0.35 spread is -35 R).
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

TARGETS = ("rr", "eq", "dr", "level")
TRADE_COLUMNS = (
    "start_ts", "exit_ts", "dir", "entry", "stop", "target", "exit", "risk", "r", "won",
    "exit_reason", "tfs", "cycles",
)  # fmt: skip
SIGNAL_COLUMNS = ("decision_ts", "dir", "extreme", "dr_low", "dr_range")
MAX_ENTRY_GAP_S = 300  # the first candle at or after the decision must open within this


@dataclass(frozen=True)
class TradeCfg:
    target: str = "rr"  # rr: target_r x risk; eq: the range's EQ; dr: its far edge; level:
    # the signal's own target column (a liquidity level, the previous cycle's extreme ...)
    target_r: float = 2.0
    stop_buffer: float = 0.0  # price units beyond the SMT extreme
    max_hold_s: int = 4 * 3600
    cost: float = 0.0  # round-trip spread + commission, price units
    min_risk: float = 0.0  # skip a stop closer than this to the entry (price units)
    max_cost_r: float = 0.25  # skip a trade whose cost is more than this share of its risk

    def __post_init__(self):
        if self.target not in TARGETS:
            raise ValueError(f"unknown target {self.target!r}, expected one of {list(TARGETS)}")
        if not self.target_r > 0:
            raise ValueError(f"target_r must be positive, got {self.target_r}")
        if self.max_hold_s < 60:
            raise ValueError(f"max_hold_s must be at least 60, got {self.max_hold_s}")
        if self.stop_buffer < 0 or self.cost < 0 or self.min_risk < 0:
            raise ValueError("stop_buffer, cost and min_risk must be >= 0")
        if not self.max_cost_r > 0:
            raise ValueError(f"max_cost_r must be positive, got {self.max_cost_r}")


@dataclass(frozen=True)
class SimResult:
    trades: pd.DataFrame
    skipped: dict[str, int]


def _target(cfg: TradeCfg, direction: int, entry: float, risk: float, row) -> float:
    if cfg.target == "rr":
        return entry + direction * cfg.target_r * risk
    if cfg.target == "level":
        return float(getattr(row, "target", float("nan")))
    if cfg.target == "eq":
        return row.dr_low + row.dr_range / 2
    return row.dr_low if direction < 0 else row.dr_low + row.dr_range


def simulate(signals: pd.DataFrame, candles_1m: pd.DataFrame, cfg: TradeCfg) -> SimResult:
    """Trades for the signals (SIGNAL_COLUMNS, plus optional tfs / cycles), in time order.

    candles_1m: ts, open, high, low, close of the traded instrument, sorted by ts.
    """
    ts = candles_1m["ts"].to_numpy(dtype=np.int64)
    opens = candles_1m["open"].to_numpy(dtype=float)
    highs = candles_1m["high"].to_numpy(dtype=float)
    lows = candles_1m["low"].to_numpy(dtype=float)
    closes = candles_1m["close"].to_numpy(dtype=float)
    skipped = {"in_trade": 0, "no_candle": 0, "bad_stop": 0, "small_risk": 0, "bad_target": 0}
    rows = []
    busy_until = None
    for row in signals.sort_values("decision_ts", kind="stable").itertuples(index=False):
        direction = int(row.dir)
        if direction == 0:
            continue
        if busy_until is not None and row.decision_ts < busy_until:
            skipped["in_trade"] += 1
            continue
        i = int(np.searchsorted(ts, row.decision_ts))
        if i >= len(ts) or ts[i] - row.decision_ts > MAX_ENTRY_GAP_S:
            skipped["no_candle"] += 1
            continue
        entry = opens[i]
        stop = row.extreme - direction * cfg.stop_buffer
        risk = direction * (entry - stop)
        if not risk > 0:
            skipped["bad_stop"] += 1
            continue
        if risk < cfg.min_risk or cfg.cost > cfg.max_cost_r * risk:
            skipped["small_risk"] += 1
            continue
        target = _target(cfg, direction, entry, risk, row)
        if not direction * (target - entry) > 0:
            skipped["bad_target"] += 1
            continue
        end = int(np.searchsorted(ts, ts[i] + cfg.max_hold_s))
        window = slice(i, max(end, i + 1))
        if direction > 0:
            hit_stop = lows[window] <= stop
            hit_target = highs[window] >= target
        else:
            hit_stop = highs[window] >= stop
            hit_target = lows[window] <= target
        first_stop = int(hit_stop.argmax()) if hit_stop.any() else None
        first_target = int(hit_target.argmax()) if hit_target.any() else None
        if first_stop is not None and (first_target is None or first_stop <= first_target):
            k, exit_price, reason = first_stop, stop, "stop"
        elif first_target is not None:
            k, exit_price, reason = first_target, target, "target"
        else:
            k = window.stop - 1 - i
            exit_price = closes[i + k]
            reason = "time" if end < len(ts) else "end"
        exit_ts = int(ts[i + k]) + 60
        r = (direction * (exit_price - entry) - cfg.cost) / risk
        rows.append((
            int(ts[i]), exit_ts, direction, entry, stop, target, exit_price, risk, r, r > 0,
            reason, getattr(row, "tfs", ""), getattr(row, "cycles", ""),
        ))  # fmt: skip
        busy_until = exit_ts
    trades = pd.DataFrame(rows, columns=list(TRADE_COLUMNS))
    trades = trades.astype({"start_ts": "int64", "exit_ts": "int64", "dir": "int64"})
    return SimResult(trades, skipped)
