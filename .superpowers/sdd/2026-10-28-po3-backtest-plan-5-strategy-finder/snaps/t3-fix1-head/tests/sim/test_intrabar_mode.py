import dataclasses
import math

import numpy as np
import pandas as pd
import pytest
import requests
from fixtures.synthetic_cache import (
    ASSET,
    BAR_S,
    CORRELATE_LEVELS,
    CORRELATE_SYMBOLS,
    DURATION,
    FEE_EXPONENT,
    FEE_RATE,
    LOSS_OFFSET,
    MONTH_END_TS,
    MONTH_START_TS,
    SIGNAL_MINUTE,
    SMT_CYCLES,
    START_TS,
    SYMBOL,
    WIN_OFFSET,
    build_synthetic_cache,
    one_minute_path,
    synthetic_market,
)

from po3bt.data.bars import resample
from po3bt.data.binance import load_1m
from po3bt.data.polymarket import slug_for, window_starts
from po3bt.data.store import (
    load_markets,
    load_prices,
    markets_frame,
    prices_frame,
    save_markets,
    save_prices,
    save_trade_slugs,
    save_trades,
    trades_frame,
)
from po3bt.indicator.smt import SmtLine
from po3bt.settings import BacktestSettings
from po3bt.signals.combine import CONFLICT_DIR
from po3bt.signals.intrabar import TfReading
from po3bt.signals.mid_reaction import MidReactionCfg, mid_reaction_series
from po3bt.signals.smt_signal import SmtCfg
from po3bt.sim import backtest
from po3bt.sim.backtest import WARMUP_BARS, run_backtest
from po3bt.sim.fees import bet_result, fee_per_share
from po3bt.sim.intrabar import (
    IntrabarDecision,
    first_confluence,
    first_signal,
    max_minute_for,
    mid_reaction_sources,
)

T0 = 1_699_920_000  # a UTC midnight
WIN_T0 = START_TS + WIN_OFFSET
LOSS_T0 = START_TS + LOSS_OFFSET
WIN_DECISION_TS = WIN_T0 + 60 * SIGNAL_MINUTE
WIN_ENTRY = 0.56  # the 0.55 Up quote 30 s before minute 2 ends, + 0.01 premium
LOSS_ENTRY = 0.61  # 1 - the 0.40 Up quote 100 s before minute 2 ends, + 0.01 premium
# In the intrabar layout the bear SMT forms on the LOSS window's own bar: its first minute
# already takes the chart's 4162 high of the 30M window before (from WIN's own bar at 14:45)
# with 4201, and its second with 4213, while ETH stays below its 3310.
SMT_X1 = START_TS + WIN_OFFSET
SMT_LINE_MINUTE_1 = (SMT_X1, 4162.0, LOSS_T0, 4201.0)
SMT_LINE_MINUTE_2 = (SMT_X1, 4162.0, LOSS_T0, 4213.0)
SMT_FIELDS = ["cycles", "smt_cycle", "overlap", "smt_x1", "smt_y1", "smt_x2", "smt_y2"]
WALK_LEVELS = {SYMBOL: 95_000.0, **dict(zip(CORRELATE_SYMBOLS, CORRELATE_LEVELS, strict=True))}
# The walk's SMT: one cycle, as with several bull and bear SMTs stand at once in most windows
# of independent walks. Every warm-up here stays inside the month.
WALK_SMT = SmtCfg(cycles=frozenset({"30M"}))

COUNT_KEYS = {
    "expected", "missing", "windows", "signals", "bets", "no_signal", "conflict", "no_data",
    "no_price", "no_fill", "no_trades", "above_cap", "unresolved", "fee_unknown", "filtered",
    "gated", "overlap",
}  # fmt: skip
# every stored window lands in exactly one of these; overlap counts bets, so it is not one
OUTCOMES = (
    "unresolved", "fee_unknown", "no_signal", "conflict", "no_data", "filtered", "gated", "no_price",
    "no_fill", "no_trades", "above_cap", "bets",
)  # fmt: skip
WINDOWS_IN_AN_HOUR = 12
WALK_START_TS = MONTH_START_TS + 4 * 86400  # keeps a 15m warm-up (300 bars, 75 h) in the month
WALK_END_TS = WALK_START_TS + 86400
DECISION_FIELDS = [
    "slug", "start_ts", "decision_ts", "minute", "dir", "tfs", "kind", "mid", "entry",
    "entry_delay_s", "quote_ts",
]  # fmt: skip


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the backtest must read the cache, never the network")

    monkeypatch.setattr(requests, "get", refuse)


@pytest.fixture
def settings(tmp_path):
    return build_synthetic_cache(tmp_path, intrabar=True)


class ScriptedSource:
    def __init__(self, tf, script):
        self.tf = tf
        self.calls = []
        self._script = script  # the dir read at minute k is script[k - 1]; None is missing

    def at(self, decision_ts):
        self.calls.append(decision_ts)
        minute = (decision_ts - T0) // 60
        direction = self._script[minute - 1]
        return None if direction is None else reading(direction, minute)


def counts_of(expected=WINDOWS_IN_AN_HOUR, **overrides):
    counts = {**dict.fromkeys(COUNT_KEYS, 0), "expected": expected, **overrides}
    return {**counts, "missing": expected - counts["windows"]}


def fee_of(entry):
    return fee_per_share(entry, FEE_RATE, FEE_EXPONENT, True)


def scale_candles(cache_dir, from_ts, to_ts=None, factor=1.1):
    path = one_minute_path(cache_dir)
    frame = pd.read_parquet(path)
    hit = frame["ts"] >= from_ts
    if to_ts is not None:
        hit &= frame["ts"] < to_ts
    frame.loc[hit, ["open", "high", "low", "close"]] *= factor
    frame.to_parquet(path, index=False)


def perturb_candles(cache_dir, from_ts, how, symbol=SYMBOL, seed=101):
    # every 1m candle of symbol with ts >= from_ts moves: "up" x1.1, "down" x0.9, or "walk",
    # an independent random walk from the last close before from_ts (with the steps of the
    # chart's walk, scaled to the symbol's level), so a leak of any of them into an earlier
    # decision can move a reaction or an SMT either way
    path = one_minute_path(cache_dir, symbol)
    frame = pd.read_parquet(path)
    hit = (frame["ts"] >= from_ts).to_numpy()
    columns = ["open", "high", "low", "close"]
    if how == "walk":
        rng = np.random.default_rng(seed)
        last_close = frame.loc[~hit, "close"].iloc[-1]
        scale = WALK_LEVELS[symbol] / WALK_LEVELS[SYMBOL]
        close = last_close + np.cumsum(rng.normal(0, 30 * scale, hit.sum()))
        open_ = np.concatenate(([last_close], close[:-1]))
        wicks = np.abs(rng.normal(0, 12 * scale, (2, hit.sum())))
        high = np.maximum(open_, close) + wicks[0]
        low = np.minimum(open_, close) - wicks[1]
        frame.loc[hit, columns] = np.column_stack([open_, high, low, close])
    else:
        frame.loc[hit, columns] *= {"up": 1.1, "down": 0.9}[how]
    frame.to_parquet(path, index=False)


def perturb_chart_and_correlates(cache_dir, from_ts, how):
    for seed, symbol in enumerate((SYMBOL, *CORRELATE_SYMBOLS), start=101):
        perturb_candles(cache_dir, from_ts, how, symbol, seed)


def truncate_candles(cache_dir, before_ts, symbols=(SYMBOL,)):
    for symbol in symbols:
        path = one_minute_path(cache_dir, symbol)
        candles = pd.read_parquet(path)
        candles[candles["ts"] < before_ts].to_parquet(path, index=False)


def extend_flat(cache_dir, until_ts):
    # continue every stored symbol's 1m candles flat at its last close, up to until_ts
    for path in sorted((cache_dir / "binance").glob("*/*.parquet")):
        frame = pd.read_parquet(path)
        last = frame.iloc[-1]
        flat = pd.DataFrame({"ts": np.arange(int(last["ts"]) + 60, until_ts, 60), "volume": 1.0})
        for column in ("open", "high", "low", "close"):
            flat[column] = last["close"]
        pd.concat([frame, flat[frame.columns]], ignore_index=True).to_parquet(path, index=False)


def add_priced_markets(cache_dir, *t0s):
    # markets opening at t0s, each with an even Up quote 30 s before its open
    stored = load_markets(cache_dir, ASSET, DURATION)
    added = markets_frame([synthetic_market(t0, outcome=0) for t0 in t0s])
    save_markets(cache_dir, ASSET, DURATION, pd.concat([stored, added], ignore_index=True))
    quotes = load_prices(cache_dir, ASSET, DURATION)
    new_quotes = prices_frame([(slug_for(ASSET, DURATION, t0), t0 - 30, 0.5) for t0 in t0s])
    save_prices(cache_dir, ASSET, DURATION, pd.concat([quotes, new_quotes], ignore_index=True))


def rewrite_quotes(cache_dir, keep):
    prices = load_prices(cache_dir, ASSET, DURATION)
    points = [
        (slug, t, p_up)
        for slug, t, p_up in zip(prices["slug"], prices["t"], prices["p_up"])
        if keep(slug, t)
    ]
    save_prices(cache_dir, ASSET, DURATION, prices_frame(points))


def flip_quotes_after(cache_dir, after_ts):
    prices = load_prices(cache_dir, ASSET, DURATION)
    p_up = np.where(prices["t"] > after_ts, 1.0 - prices["p_up"], prices["p_up"])
    points = list(zip(prices["slug"], prices["t"], p_up))
    save_prices(cache_dir, ASSET, DURATION, prices_frame(points))


def decisions(bets, up_to_ts, fields=DECISION_FIELDS):
    rows = bets[bets["decision_ts"] <= up_to_ts]
    return rows[fields].reset_index(drop=True)


def largest_fired(tfs):
    # the largest fired timeframe of each bet's tfs, on B's side for confluence ("A:1m|B:5m")
    return tfs.str.split("|").str[-1].str.removeprefix("B:").str.split("+").str[-1]


def chosen_bets(bets, largest_tf):
    # two Up and two Down bets fired by the largest timeframe, a third and two thirds into the
    # day, so the forming bar of a timeframe above 1m decides them and both sides are covered
    fired_by_largest = bets[largest_fired(bets["tfs"]) == largest_tf]
    chosen = []
    for direction in (1, -1):
        side = fired_by_largest[fired_by_largest["dir"] == direction]
        assert len(side) >= 3, f"too few {direction:+d} bets fired by {largest_tf}"
        chosen += [side.iloc[len(side) // 3], side.iloc[2 * len(side) // 3]]
    return chosen


def assert_partition(counts):
    assert sum(counts[outcome] for outcome in OUTCOMES) == counts["windows"]
    assert counts["signals"] == (
        counts["bets"]
        + counts["filtered"]
        + counts["gated"]
        + counts["no_price"]
        + counts["no_fill"]
        + counts["no_trades"]
        + counts["above_cap"]
    )


def random_walk_candles(rng, level, step=30.0, wick=12.0):
    ts = np.arange(MONTH_START_TS, MONTH_END_TS, 60)
    close = level + np.cumsum(rng.normal(0, step, len(ts)))
    open_ = np.concatenate(([close[0]], close[:-1]))
    wicks = np.abs(rng.normal(0, wick, (2, len(ts))))
    return pd.DataFrame(
        {
            "ts": ts,
            "open": open_,
            "high": np.maximum(open_, close) + wicks[0],
            "low": np.minimum(open_, close) - wicks[1],
            "close": close,
            "volume": 1.0,
        }
    )


def random_walk_cache(cache_dir, seed=3, correlates=False):
    # random-walk 1m candles over the fixture month, and a market for every window of the
    # walk day, quoted every minute from 30 s before its open; correlates=True also writes an
    # independent walk for each correlate, with the chart's moves relative to its level
    rng = np.random.default_rng(seed)
    path = one_minute_path(cache_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    random_walk_candles(rng, WALK_LEVELS[SYMBOL]).to_parquet(path, index=False)
    if correlates:
        for k, symbol in enumerate(CORRELATE_SYMBOLS):
            scale = WALK_LEVELS[symbol] / WALK_LEVELS[SYMBOL]
            candles = random_walk_candles(
                np.random.default_rng(10 + k), WALK_LEVELS[symbol], 30 * scale, 12 * scale
            )
            path = one_minute_path(cache_dir, symbol)
            path.parent.mkdir(parents=True, exist_ok=True)
            candles.to_parquet(path, index=False)
    markets = [
        synthetic_market(t0, outcome=int(rng.integers(0, 2)))
        for t0 in window_starts(DURATION, WALK_START_TS, WALK_END_TS)
    ]
    save_markets(cache_dir, ASSET, DURATION, markets_frame(markets))
    points = [
        (market.slug, market.start_ts - 30 + 60 * j, float(rng.uniform(0.3, 0.7)))
        for market in markets
        for j in range(6)
    ]
    save_prices(cache_dir, ASSET, DURATION, prices_frame(points))


def walk_settings(cache_dir, correlates=False, **overrides):
    # priced by the last quote before the decision, so a decision and its entry read nothing
    # from the decision on, as the lookahead tests here check
    random_walk_cache(cache_dir, correlates=correlates)
    return BacktestSettings(
        asset=ASSET,
        duration=DURATION,
        start_ts=WALK_START_TS,
        end_ts=WALK_END_TS,
        mode="intrabar",
        **{"fill": "last_quote", **overrides},
    )


# --- first_signal and max_minute_for -------------------------------------------------------


def reading(direction, minute):
    return TfReading(direction, {"minute": minute})


@pytest.mark.parametrize(
    ("rule", "n", "expected"),
    [
        ("any", 1, IntrabarDecision(2, 1, ["1m"], {"1m": reading(1, 2), "5m": reading(0, 2)}, "signal")),
        ("all", 1, IntrabarDecision(3, 1, ["1m", "5m"], {"1m": reading(1, 3), "5m": reading(1, 3)}, "signal")),
        ("atleast", 2, IntrabarDecision(3, 1, ["1m", "5m"], {"1m": reading(1, 3), "5m": reading(1, 3)}, "signal")),
    ],
)  # fmt: skip
def test_first_signal_takes_first_minute(rule, n, expected):
    fast = ScriptedSource("1m", [0, 1, 1, -1])
    slow = ScriptedSource("5m", [None, 0, 1, -1])

    decision = first_signal([slow, fast], T0, 4, rule, n)

    assert decision == expected
    assert fast.calls == slow.calls == [T0 + 60 * k for k in range(1, expected.minute + 1)]


def test_first_signal_reads_no_minute_past_max_minute():
    fast = ScriptedSource("1m", [0, 0, 1])

    decision = first_signal([fast], T0, 2, "any", 1)

    assert (decision.minute, decision.dir, decision.reason) == (0, 0, "none")
    assert fast.calls == [T0 + 60, T0 + 120]


def test_first_signal_leaves_missing_timeframes_out_of_the_readings():
    fast = ScriptedSource("1m", [-1])
    slow = ScriptedSource("15m", [None])

    decision = first_signal([fast, slow], T0, 1, "any", 1)

    assert decision == IntrabarDecision(1, -1, ["1m"], {"1m": reading(-1, 1)}, "signal")


@pytest.mark.parametrize(
    ("fast", "slow", "reason"),
    [
        ([None, None, None], [None, None, None], "no_data"),
        ([1, 0, 0], [-1, 0, 0], "conflict"),  # one conflicting minute is enough
        ([None, 1, None], [None, -1, None], "conflict"),  # conflict wins over no_data
        ([None, 0, None], [None, None, None], "none"),  # one minute with data is enough
        ([0, 0, 0], [0, 0, 0], "none"),
        ([1, 1, 0], [-1, 1, 0], "signal"),  # an earlier conflict does not block a signal
        # a timeframe whose own bar fired both ways is a conflict too
        ([CONFLICT_DIR, 0, 0], [0, 0, 0], "conflict"),
        ([CONFLICT_DIR, None, None], [None, None, None], "conflict"),
        ([1, 0, 0], [CONFLICT_DIR, 0, 0], "conflict"),
        ([CONFLICT_DIR, 1, 0], [None, 1, 0], "signal"),
    ],
)
def test_first_signal_reason_aggregation(fast, slow, reason):
    sources = [ScriptedSource("1m", fast), ScriptedSource("5m", slow)]

    decision = first_signal(sources, T0, 3, "any", 1)

    assert decision.reason == reason
    if reason == "signal":
        assert (decision.minute, decision.dir, decision.fired) == (2, 1, ["1m", "5m"])
    else:
        assert decision == IntrabarDecision(0, 0, [], {}, reason)


@pytest.mark.parametrize("max_minute", [0, -1])
def test_first_signal_needs_at_least_one_minute(max_minute):
    with pytest.raises(ValueError, match="max_minute"):
        first_signal([ScriptedSource("1m", [1])], T0, max_minute, "any", 1)


@pytest.mark.parametrize(
    ("duration", "max_minute", "expected"),
    [
        ("5m", None, 2),
        ("15m", None, 7),
        ("1h", None, 30),
        ("5m", 1, 1),
        ("5m", 4, 4),
        ("5m", 5, 4),  # a bet at minute 5 would leave nothing of a 5m window
        ("5m", 60, 4),
        ("15m", 14, 14),
        ("15m", 15, 14),
        ("1h", 59, 59),
        ("1h", 100, 59),
    ],
)
def test_max_minute_default_and_clamp(duration, max_minute, expected):
    s = BacktestSettings(
        asset=ASSET, duration=duration, start_ts=START_TS, end_ts=START_TS + 3600,
        mode="intrabar", max_minute=max_minute,
    )  # fmt: skip

    assert max_minute_for(s) == expected


# --- the backtest in intrabar mode ---------------------------------------------------------


def test_intrabar_bets_this_window_at_minute_k(tmp_path, settings):
    result = run_backtest(settings, tmp_path)

    assert settings.mode == "intrabar"
    assert result.counts == counts_of(windows=4, signals=3, bets=2, no_price=1, unresolved=1)
    win, loss = result.bets.to_dict("records")
    assert (win["slug"], win["start_ts"]) == (slug_for(ASSET, DURATION, WIN_T0), WIN_T0)
    assert (win["decision_ts"], win["minute"]) == (WIN_DECISION_TS, SIGNAL_MINUTE)
    assert (win["dir"], win["tfs"], win["kind"], win["mid"]) == (1, "5m", "RHRL", 4131.0)
    assert win["entry"] == pytest.approx(WIN_ENTRY)  # the 0.90 quote after minute 2 is ignored
    assert (win["entry_delay_s"], win["quote_ts"]) == (-30, WIN_DECISION_TS - 30)
    assert win["fee_ps"] == pytest.approx(fee_of(WIN_ENTRY))
    assert (win["outcome"], win["won"]) == (1, True)
    assert win["pnl"] == pytest.approx(bet_result(10, WIN_ENTRY, fee_of(WIN_ENTRY), True))
    assert (loss["start_ts"], loss["decision_ts"], loss["minute"]) == (
        LOSS_T0, LOSS_T0 + 60 * SIGNAL_MINUTE, SIGNAL_MINUTE
    )  # fmt: skip
    assert (loss["dir"], loss["tfs"], loss["kind"], loss["mid"]) == (-1, "5m", "RHRL", 4212.0)
    assert loss["entry"] == pytest.approx(LOSS_ENTRY)  # a quote over 60 s old is still used
    assert loss["entry_delay_s"] == -100
    assert (loss["outcome"], loss["won"]) == (1, False)
    assert loss["pnl"] == pytest.approx(bet_result(10, LOSS_ENTRY, fee_of(LOSS_ENTRY), False))


def test_intrabar_next_quote_waits_for_the_point_after_the_minute(tmp_path, settings):
    s = dataclasses.replace(settings, fill="next_quote")

    result = run_backtest(s, tmp_path)

    bets = result.bets.set_index("start_ts")
    win, loss = bets.loc[WIN_T0], bets.loc[LOSS_T0]
    # not the 0.55 and 0.40 quotes before minute 2 ends, but the first ones 2 s or more after
    assert (win["decision_ts"], win["minute"]) == (WIN_DECISION_TS, SIGNAL_MINUTE)
    assert win["entry"] == pytest.approx(0.91)  # Up at 0.90 + 0.01, on the +150 s point
    assert (win["entry_delay_s"], win["quote_ts"]) == (30, WIN_T0 + 150)
    assert loss["entry"] == pytest.approx(0.91)  # Down at 1 - 0.10 + 0.01, on the +130 s point
    assert (loss["entry_delay_s"], loss["quote_ts"]) == (10, LOSS_T0 + 130)
    assert win["fee_ps"] == pytest.approx(fee_of(0.91))
    assert set(bets["fill"]) == {"next_quote"}
    assert_partition(result.counts)


def test_intrabar_trades_fill_walks_the_buys_after_the_minute(tmp_path):
    s = dataclasses.replace(
        build_synthetic_cache(tmp_path, intrabar=True, trades=True), fill="trades"
    )

    result = run_backtest(s, tmp_path)

    win, loss = result.bets.to_dict("records")
    assert win["start_ts"] == WIN_T0
    assert win["entry"] == pytest.approx(10 / (10 + 4 / 0.62))
    assert (win["entry_delay_s"], win["quote_ts"]) == (5, WIN_DECISION_TS + 5)
    assert loss["start_ts"] == LOSS_T0
    assert loss["entry"] == pytest.approx(0.30)
    assert (loss["entry_delay_s"], loss["minute"]) == (4, SIGNAL_MINUTE)
    assert result.counts == counts_of(windows=4, signals=3, bets=2, no_fill=1, unresolved=1)


LATE_MINUTE = 4  # the last decision minute of a 5m window, 60 s before it ends


class LateSource:
    # reads Up at minute 4 of every window and nothing before it
    tf = "5m"

    def at(self, decision_ts):
        direction = 1 if decision_ts % BAR_S == 60 * LATE_MINUTE else 0
        return TfReading(direction, {"kind": "RHRL", "mid": 4131.0, "strength": 1.0})


def decide_late(monkeypatch, settings, **overrides):
    # every resolved window of the fixture is bet Up at t0 + 240
    monkeypatch.setattr(backtest, "mid_reaction_sources", lambda s, candles: [LateSource()])
    return dataclasses.replace(settings, max_minute=LATE_MINUTE, **overrides)


# WIN's only quote: decided at t0 + 240, next_quote waits until t0 + 332, past the end at
# t0 + 300, where the price has all but settled
@pytest.mark.parametrize(
    ("quote_offset", "filled"),
    [(BAR_S - 1, True), (BAR_S, False), (BAR_S + 30, False)],
    ids=["a_second_before_the_end", "at_the_end", "after_the_end"],
)
def test_intrabar_next_quote_never_fills_at_or_after_the_window_end(
    tmp_path, settings, monkeypatch, quote_offset, filled
):
    s = decide_late(monkeypatch, settings, fill="next_quote")
    quote = (slug_for(ASSET, DURATION, WIN_T0), WIN_T0 + quote_offset, 0.50)
    save_prices(tmp_path, ASSET, DURATION, prices_frame([quote]))  # NO_PRICE and LOSS have none

    result = run_backtest(s, tmp_path)

    if filled:
        bet = result.bets.iloc[0]
        assert list(result.bets["start_ts"]) == [WIN_T0]
        assert (bet["decision_ts"], bet["minute"]) == (WIN_T0 + 240, LATE_MINUTE)
        assert (bet["entry"], bet["quote_ts"]) == (pytest.approx(0.51), WIN_T0 + quote_offset)
    else:
        assert result.bets.empty
    assert result.counts == counts_of(
        windows=4, signals=3, bets=int(filled), no_price=3 - int(filled), unresolved=1
    )


# WIN's Up buys, as (seconds from the open, price, size), with a 60 s window from t0 + 242
@pytest.mark.parametrize(
    ("trades", "fill"),
    [
        ([(250, 0.60, 10.0), (299, 0.62, 20.0)], (10 / (10 + 4 / 0.62), 299)),
        ([(250, 0.60, 10.0), (300, 0.62, 20.0)], None),  # the stake needs the trade at the end
        ([(250, 0.60, 100.0), (300, 0.62, 20.0)], (0.60, 250)),  # the one at the end is not
    ],
    ids=["completes_before_the_end", "needs_a_trade_at_the_end", "done_before_the_end"],
)
def test_intrabar_trades_fill_needing_a_trade_at_or_after_the_window_end_is_no_fill(
    tmp_path, settings, monkeypatch, trades, fill
):
    s = decide_late(monkeypatch, settings, fill="trades", fill_window_s=60)
    slug = slug_for(ASSET, DURATION, WIN_T0)
    rows = [(slug, WIN_T0 + offset, 1, "BUY", price, size) for offset, price, size in trades]
    save_trades(tmp_path, ASSET, DURATION, trades_frame(rows))
    save_trade_slugs(tmp_path, ASSET, DURATION, {slug})  # NO_PRICE and LOSS are not synced

    result = run_backtest(s, tmp_path)

    if fill is None:
        assert result.bets.empty
    else:
        bet = result.bets.iloc[0]
        assert list(result.bets["start_ts"]) == [WIN_T0]
        assert (bet["entry"], bet["quote_ts"]) == (pytest.approx(fill[0]), WIN_T0 + fill[1])
    filled = fill is not None
    assert result.counts == counts_of(
        windows=4, signals=3, bets=int(filled), no_fill=1 - int(filled), no_trades=2, unresolved=1
    )


def test_intrabar_bets_have_the_mode_1_columns_and_dtypes(tmp_path, settings):
    after_close = build_synthetic_cache(tmp_path / "after_close")
    expected = run_backtest(after_close, tmp_path / "after_close").bets

    bets = run_backtest(settings, tmp_path).bets

    assert list(bets.columns) == list(expected.columns)
    assert bets.dtypes.to_dict() == expected.dtypes.to_dict()


def test_intrabar_does_not_bet_before_the_signal_minute(tmp_path, settings):
    s = dataclasses.replace(settings, max_minute=SIGNAL_MINUTE - 1)

    result = run_backtest(s, tmp_path)

    assert result.counts == counts_of(windows=4, no_signal=3, unresolved=1)
    assert result.bets.empty


def test_intrabar_two_timeframes_firing_together_join_in_length_order(tmp_path, settings):
    s = dataclasses.replace(settings, tfs=("5m", "1m"))

    result = run_backtest(s, tmp_path)

    win, loss = result.bets.to_dict("records")
    assert (win["minute"], win["dir"], win["tfs"], win["kind"], win["mid"]) == (
        SIGNAL_MINUTE, 1, "1m+5m", "RHRL", 4131.0
    )  # fmt: skip
    assert (loss["minute"], loss["dir"], loss["tfs"]) == (SIGNAL_MINUTE, -1, "1m+5m")
    assert result.counts == counts_of(windows=4, signals=3, bets=2, no_price=1, unresolved=1)


class FiringSource:
    def __init__(self, tf, kind, mid):
        self.tf = tf
        self._reading = TfReading(1, {"kind": kind, "mid": mid, "strength": 1.0})

    def at(self, decision_ts):
        return self._reading


def test_intrabar_bet_details_come_from_the_largest_fired_timeframe(
    tmp_path, settings, monkeypatch
):
    def sources(s, candles):
        return [
            FiringSource("1m", "FCL", 4158.0),
            FiringSource("5m", "EQ", 4171.5),
            FiringSource("3m", "RHRL", 4131.0),
        ]

    monkeypatch.setattr(backtest, "mid_reaction_sources", sources)
    # the largest timeframe is in the middle of both orders, so neither the first or last
    # source nor the first or last of s.tfs gives the details by accident
    s = dataclasses.replace(settings, tfs=("3m", "5m", "1m"))

    bets = run_backtest(s, tmp_path).bets

    first = bets.iloc[0]
    assert (first["minute"], first["dir"], first["tfs"]) == (1, 1, "1m+3m+5m")
    assert (first["kind"], first["mid"]) == ("EQ", 4171.5)


def test_intrabar_price_cap_applies_to_the_minute_k_entry(tmp_path, settings):
    s = dataclasses.replace(settings, price_cap=0.58)

    result = run_backtest(s, tmp_path)

    assert list(result.bets["start_ts"]) == [WIN_T0]
    assert result.counts == counts_of(
        windows=4, signals=3, bets=1, above_cap=1, no_price=1, unresolved=1
    )


def test_intrabar_holdout_goes_by_the_window_open(tmp_path, settings):
    s = dataclasses.replace(settings, holdout_frac=0.73)  # holdout from 972 s: after WIN's open

    bets = run_backtest(s, tmp_path).bets

    holdout_from = s.start_ts + (1 - s.holdout_frac) * (s.end_ts - s.start_ts)
    assert WIN_T0 < holdout_from < WIN_DECISION_TS
    assert list(bets["holdout"]) == [False, True]


def test_intrabar_window_whose_bar_reacts_both_ways_counts_conflict(tmp_path, settings):
    # a flat window after UNRESOLVED's, whose own bar goes down through the FCL mid 4158 and
    # up through the EQ mid 4171.5 in its first minute, closing between them: +1 and -1 at once
    t0 = START_TS + 2400
    path = one_minute_path(tmp_path)
    frame = pd.read_parquet(path)
    own_bar = frame["ts"].between(t0, t0 + 240)
    frame.loc[own_bar, ["open", "high", "low", "close"]] = 4165.0
    frame.loc[frame["ts"] == t0, ["high", "low"]] = [4175.0, 4150.0]
    frame.to_parquet(path, index=False)
    save_markets(
        tmp_path,
        ASSET,
        DURATION,
        pd.concat(
            [load_markets(tmp_path, ASSET, DURATION), markets_frame([synthetic_market(t0, 1)])],
            ignore_index=True,
        ),
    )

    result = run_backtest(settings, tmp_path)

    assert result.counts == counts_of(
        windows=5, signals=3, bets=2, no_price=1, conflict=1, unresolved=1
    )
    assert t0 not in set(result.bets["start_ts"])


def test_intrabar_window_without_candles_counts_no_data(tmp_path, settings):
    week_later = START_TS + 7 * 86400
    save_markets(tmp_path, ASSET, DURATION, markets_frame([synthetic_market(week_later, 1)]))
    s = dataclasses.replace(settings, start_ts=week_later, end_ts=week_later + 3600)

    result = run_backtest(s, tmp_path)

    assert result.counts == counts_of(windows=1, no_data=1)


# The WIN window's own minutes, replacing its crafted bar, with the minute-3 candle missing.
# Minute 1 closes back below the RHRL mid 4131, so nothing reacts. At minute 2 the 1m bar
# (the second candle) bounces down off the FCL mid 4158 (-1) while the 5m bar so far bounces
# up off the RHRL mid 4131 (+1): a conflict. At minute 3 the 1m bar has no candle, so it is
# missing, and the 5m bar still reads +1 on the two candles it has.
GAP_CANDLES = {
    0: (4165.0, 4165.0, 4128.0, 4129.0),
    60: (4140.0, 4160.0, 4140.0, 4150.0),
    180: (4150.0, 4150.0, 4150.0, 4150.0),
    240: (4150.0, 4150.0, 4150.0, 4150.0),
}
GAP_MINUTE = 3


def write_gap_window(cache_dir, t0):
    path = one_minute_path(cache_dir)
    frame = pd.read_parquet(path)
    frame = frame[~frame["ts"].between(t0, t0 + 240)]
    rows = pd.DataFrame(
        [(t0 + offset, *candle, 1.0) for offset, candle in GAP_CANDLES.items()],
        columns=["ts", "open", "high", "low", "close", "volume"],
    )
    pd.concat([frame, rows]).sort_values("ts").to_parquet(path, index=False)


@pytest.mark.parametrize(
    ("rule", "expected"),
    [
        ("any", IntrabarDecision(GAP_MINUTE, 1, ["5m"], {"5m": TfReading(1, {"kind": "RHRL", "mid": 4131.0, "strength": pytest.approx(19 / 9)})}, "signal")),
        ("all", IntrabarDecision(0, 0, [], {}, "conflict")),
    ],
)  # fmt: skip
def test_intrabar_minute_missing_from_1m_lets_5m_decide_alone(tmp_path, settings, rule, expected):
    write_gap_window(tmp_path, WIN_T0)
    s = dataclasses.replace(settings, tfs=("1m", "5m"), rule=rule, max_minute=4)
    candles = load_1m(SYMBOL, s.start_ts - WARMUP_BARS * 300, s.end_ts, tmp_path)
    readers = mid_reaction_sources(s, candles)  # stateful: one set per sweep of decision times

    at_gap = [reader.at(WIN_T0 + 60 * GAP_MINUTE) for reader in readers]
    decision = first_signal(mid_reaction_sources(s, candles), WIN_T0, 4, rule, 1)
    result = run_backtest(s, tmp_path)

    assert at_gap == [
        None, TfReading(1, {"kind": "RHRL", "mid": 4131.0, "strength": pytest.approx(19 / 9)})
    ]  # fmt: skip
    assert decision == expected
    assert_partition(result.counts)
    if rule == "any":
        win = result.bets.iloc[0]
        assert (win["start_ts"], win["decision_ts"]) == (WIN_T0, WIN_T0 + 60 * GAP_MINUTE)
        assert (win["minute"], win["dir"], win["tfs"]) == (GAP_MINUTE, 1, "5m")
        assert (win["entry"], win["entry_delay_s"]) == (pytest.approx(0.91), -30)  # the 0.90
        assert result.counts == counts_of(windows=4, signals=3, bets=2, no_price=1, unresolved=1)
    else:
        assert WIN_T0 not in set(result.bets["start_ts"])
        assert result.counts == counts_of(
            windows=4, signals=2, bets=1, no_price=1, conflict=1, unresolved=1
        )


def test_intrabar_counts_partition_the_windows_of_a_gappy_random_walk(tmp_path):
    s = walk_settings(
        tmp_path, tfs=("1m", "5m"), max_minute=4, hours=frozenset(range(20)), price_cap=0.65
    )
    rng = np.random.default_rng(17)
    path = one_minute_path(tmp_path)
    candles = pd.read_parquet(path)
    dark_from, dark_to = s.start_ts + 6 * 3600, s.start_ts + 7 * 3600
    in_day = candles["ts"].between(s.start_ts, s.end_ts - 1)
    dropped = in_day & (rng.random(len(candles)) < 0.15)  # 15% of the day's minutes
    dark = candles["ts"].between(dark_from, dark_to - 1)  # and one whole hour
    candles[~(dropped | dark)].to_parquet(path, index=False)
    markets = load_markets(tmp_path, ASSET, DURATION)
    markets.loc[markets.index % 37 == 5, "outcome"] = -1
    fee_unknown = markets.index % 41 == 7
    markets.loc[fee_unknown, ["fee_rate", "fee_exponent"]] = float("nan")
    markets.loc[fee_unknown, ["fees_enabled", "fee_known"]] = False
    save_markets(tmp_path, ASSET, DURATION, markets)
    unquoted = set(markets["slug"].iloc[3::23])
    rewrite_quotes(tmp_path, keep=lambda slug, t: slug not in unquoted)
    dark_windows = markets[
        markets["start_ts"].between(dark_from, dark_to - 1)
        & markets["outcome"].isin([0, 1])
        & markets["fee_known"]
    ]

    result = run_backtest(s, tmp_path)

    counts = result.counts
    assert counts["windows"] == 288
    assert_partition(counts)
    assert len(result.bets) == counts["bets"]
    assert counts["no_data"] >= len(dark_windows) > 0
    for outcome in ("unresolved", "fee_unknown", "no_signal", "filtered", "no_price", "above_cap"):
        assert counts[outcome] > 0, outcome
    assert counts["bets"] > 0


def test_intrabar_loads_the_same_warmed_up_candles_as_mode_1(tmp_path, settings, monkeypatch):
    calls = []
    real_load_1m = backtest.load_1m

    def spy(symbol, start_ts, end_ts, cache_dir):
        calls.append((symbol, start_ts, end_ts, cache_dir))
        return real_load_1m(symbol, start_ts, end_ts, cache_dir)

    monkeypatch.setattr(backtest, "load_1m", spy)
    s = dataclasses.replace(settings, tfs=("1m", "5m"))

    run_backtest(s, tmp_path)

    assert calls == [(SYMBOL, s.start_ts - WARMUP_BARS * 300, s.end_ts, tmp_path)]


def test_intrabar_reads_the_minutes_of_a_window_running_past_the_end(tmp_path, settings):
    s = dataclasses.replace(settings, end_ts=LOSS_T0 + 60)  # LOSS opens 60 s before the end

    bets = run_backtest(s, tmp_path).bets

    assert list(bets["start_ts"]) == [WIN_T0, LOSS_T0]
    assert bets["minute"].iloc[1] == SIGNAL_MINUTE


def test_intrabar_candle_before_the_decision_does_change_the_bet(tmp_path, settings):
    before = run_backtest(settings, tmp_path).bets

    scale_candles(tmp_path, from_ts=WIN_DECISION_TS - 60, to_ts=WIN_DECISION_TS)
    after = run_backtest(settings, tmp_path).bets

    assert WIN_T0 in set(before["start_ts"])
    assert decisions(after, WIN_DECISION_TS).to_dict("records") != decisions(
        before, WIN_DECISION_TS
    ).to_dict("records")


@pytest.mark.parametrize("how", ["up", "down", "walk"])
@pytest.mark.parametrize("tfs", [("5m",), ("1m", "5m")])
@pytest.mark.parametrize("t0", [WIN_T0, LOSS_T0], ids=["up_bet", "down_bet"])
def test_intrabar_lookahead_on_the_synthetic_cache(tmp_path, settings, t0, tfs, how):
    s = dataclasses.replace(settings, tfs=tfs)
    before = run_backtest(s, tmp_path).bets
    decision_ts = int(before.loc[before["start_ts"] == t0, "decision_ts"].iloc[0])

    perturb_candles(tmp_path, decision_ts, how)
    flip_quotes_after(tmp_path, decision_ts)
    after = run_backtest(s, tmp_path).bets

    pd.testing.assert_frame_equal(decisions(after, decision_ts), decisions(before, decision_ts))


@pytest.mark.parametrize("how", ["up", "down", "walk"])
@pytest.mark.parametrize("tfs", [("5m",), ("15m",), ("1m", "5m")])
def test_intrabar_lookahead(tmp_path, tfs, how):
    s = walk_settings(tmp_path, tfs=tfs, max_minute=4)
    before = run_backtest(s, tmp_path)
    assert_partition(before.counts)

    for chosen in chosen_bets(before.bets, tfs[-1]):
        decision_ts = int(chosen["decision_ts"])
        random_walk_cache(tmp_path)  # undo the previous bet's perturbation
        perturb_candles(tmp_path, decision_ts, how)
        flip_quotes_after(tmp_path, decision_ts)
        after = run_backtest(s, tmp_path).bets

        pd.testing.assert_frame_equal(
            decisions(after, decision_ts), decisions(before.bets, decision_ts)
        )
        later_before = before.bets[before.bets["decision_ts"] > decision_ts]
        later_after = after[after["decision_ts"] > decision_ts]
        assert not later_after[DECISION_FIELDS].reset_index(drop=True).equals(
            later_before[DECISION_FIELDS].reset_index(drop=True)
        )  # the perturbation did reach the decisions after it


@pytest.mark.parametrize("tfs", [("5m",), ("15m",), ("1m", "5m")])
def test_intrabar_prefix_invariance(tmp_path, tfs):
    s = walk_settings(tmp_path, tfs=tfs, max_minute=4)
    before = run_backtest(s, tmp_path).bets

    for chosen in chosen_bets(before, tfs[-1]):
        decision_ts = int(chosen["decision_ts"])
        random_walk_cache(tmp_path)  # undo the previous bet's truncation
        truncate_candles(tmp_path, before_ts=decision_ts)
        rewrite_quotes(tmp_path, keep=lambda slug, t: t <= decision_ts)
        after = run_backtest(s, tmp_path)

        assert (after.bets["decision_ts"] > decision_ts).sum() == 0
        assert_partition(after.counts)
        pd.testing.assert_frame_equal(
            decisions(after.bets, decision_ts), decisions(before, decision_ts)
        )


def test_one_minute_tf_matches_mode_1_reading_on_closed_bars(tmp_path):
    s = walk_settings(tmp_path, tfs=("1m",), max_minute=4)
    candles = load_1m(SYMBOL, s.start_ts - WARMUP_BARS * 60, s.end_ts, tmp_path)
    series = mid_reaction_series(resample(candles, "1m"), 60, s.mid, s.po3, s.dr_width)
    closed = series.set_index("close_ts")
    expected = []
    for t0 in window_starts(DURATION, s.start_ts, s.end_ts):
        for minute in range(1, 5):
            row = closed.loc[t0 + 60 * minute]
            if row["dir"] != 0:
                expected.append((t0, t0 + 60 * minute, minute, row["dir"], row["kind"], row["mid"]))
                break

    bets = run_backtest(s, tmp_path).bets

    columns = ["start_ts", "decision_ts", "minute", "dir", "kind", "mid"]
    assert list(bets[columns].itertuples(index=False, name=None)) == expected
    assert set(bets["tfs"]) == {"1m"}
    assert set(bets["minute"]) == {1, 2, 3, 4}


# --- signals B (SMT) and C (confluence) ----------------------------------------------------


@pytest.fixture
def smt_settings(tmp_path):
    return dataclasses.replace(
        build_synthetic_cache(tmp_path, intrabar=True, correlates=True), signal="smt"
    )


def smt_walk_settings(cache_dir, **overrides):
    return walk_settings(
        cache_dir,
        correlates=True,
        max_minute=4,
        **{"signal": "smt", "smt": WALK_SMT, **overrides},
    )


def agreed(minute, direction):
    # a confluence decision on the 5m sources of A and B, both firing at that minute
    fired = {"5m": reading(direction, minute)}
    return IntrabarDecision(minute, direction, ["5m"], fired, "signal", ["5m"], fired)


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ([1, 0, 1], [0, 1, 1], agreed(3, 1)),
        ([-1, -1, 0], [1, -1, 0], agreed(2, -1)),
        ([1, 1, 1], [-1, 0, 0], IntrabarDecision(0, 0, [], {}, "conflict")),
        ([0, 0, 0], [1, 1, 1], IntrabarDecision(0, 0, [], {}, "none")),
        ([None, None, None], [1, 1, 1], IntrabarDecision(0, 0, [], {}, "no_data")),
        ([None, 0, None], [1, 1, 1], IntrabarDecision(0, 0, [], {}, "none")),
        ([CONFLICT_DIR, 0, 0], [1, 1, 1], IntrabarDecision(0, 0, [], {}, "conflict")),
        ([1, 1, 1], [None, None, None], IntrabarDecision(0, 0, [], {}, "none")),
        ([1, 1, 1], [CONFLICT_DIR, 0, 0], IntrabarDecision(0, 0, [], {}, "none")),
    ],
    ids=[
        "only_the_minute_both_fire",  # A at 1 and B at 2 are not an agreement
        "a_later_agreement_overrides_a_conflict",
        "opposite_directions_conflict",
        "b_alone_never_bets",
        "a_without_data",
        "one_minute_of_a_with_data",
        "a_bar_firing_both_ways",
        "b_without_data_is_no_signal",  # as mode 1 reads it: B gives no direction
        "b_bar_firing_both_ways_is_no_signal",
    ],
)
def test_first_confluence_same_minute_agreement(a, b, expected):
    decision = first_confluence(
        [ScriptedSource("5m", a)], [ScriptedSource("5m", b)], T0, 3, "any", 1, "any", 1
    )

    assert decision == expected


def test_first_confluence_combines_a_and_b_by_their_own_rules():
    a = [ScriptedSource("1m", [1, 1, 1]), ScriptedSource("5m", [0, 1, 1])]
    b = [ScriptedSource("1m", [1, 1, 1]), ScriptedSource("5m", [1, 0, 1])]

    decision = first_confluence(a, b, T0, 3, "all", 1, "atleast", 2)

    # minute 1: A is not all fired; minute 2: B has one of the two it needs
    assert (decision.minute, decision.dir, decision.reason) == (3, 1, "signal")
    assert (decision.fired, decision.b_fired) == (["1m", "5m"], ["1m", "5m"])
    assert set(decision.readings) == set(decision.b_readings) == {"1m", "5m"}
    assert b[0].calls == [T0 + 120, T0 + 180]  # B is read only at the minutes A fires


@pytest.mark.parametrize("max_minute", [0, -1])
def test_first_confluence_needs_at_least_one_minute(max_minute):
    with pytest.raises(ValueError, match="max_minute"):
        first_confluence(
            [ScriptedSource("5m", [1])], [ScriptedSource("5m", [1])], T0, max_minute,
            "any", 1, "any", 1,
        )  # fmt: skip


def test_smt_intrabar_bets_at_the_first_minute_the_smt_forms(tmp_path, smt_settings):
    result = run_backtest(smt_settings, tmp_path)

    assert result.counts == counts_of(windows=4, signals=1, bets=1, no_signal=2, unresolved=1)
    bet = result.bets.iloc[0]
    assert (bet["start_ts"], bet["decision_ts"], bet["minute"]) == (LOSS_T0, LOSS_T0 + 60, 1)
    assert (bet["dir"], bet["signal"], bet["tfs"], bet["cycles"]) == (-1, "smt", "5m", "30M")
    assert bet["kind"] is None
    assert math.isnan(bet["mid"])
    assert (bet["smt_x1"], bet["smt_y1"], bet["smt_x2"], bet["smt_y2"]) == SMT_LINE_MINUTE_1
    assert not bet["overlap"]
    assert bet["entry"] == pytest.approx(LOSS_ENTRY)  # 1 - the 0.40 quote 40 s before + 0.01
    assert bet["entry_delay_s"] == -40


def test_smt_intrabar_bets_have_the_mode_1_columns_and_dtypes(tmp_path, smt_settings):
    after_close = dataclasses.replace(
        build_synthetic_cache(tmp_path / "after_close", correlates=True), signal="smt"
    )
    expected = run_backtest(after_close, tmp_path / "after_close").bets

    bets = run_backtest(smt_settings, tmp_path).bets

    assert list(bets.columns) == list(expected.columns)
    assert bets.dtypes.to_dict() == expected.dtypes.to_dict()


class FiringSmtSource:
    def __init__(self, tf, cycles, line):
        self.tf = tf
        self._reading = TfReading(-1, {"cycles": cycles, "line": line})

    def at(self, decision_ts):
        return self._reading


def test_smt_intrabar_bet_details_come_from_the_largest_fired_timeframe(
    tmp_path, smt_settings, monkeypatch
):
    def sources(s, candles, correlates):
        return [
            FiringSmtSource("1m", "10M", SmtLine(1, 2, 3.0, 4, 5.0)),
            FiringSmtSource("5m", "10M+30M", SmtLine(10, 20, 30.0, 40, 50.0)),
            FiringSmtSource("3m", "30M", SmtLine(100, 200, 300.0, 400, 500.0)),
        ]

    monkeypatch.setattr(backtest, "smt_sources", sources)
    # the largest timeframe is in the middle of both orders, as for the mid signal
    s = dataclasses.replace(smt_settings, smt_tfs=("3m", "5m", "1m"))

    bets = run_backtest(s, tmp_path).bets

    first = bets.iloc[0]
    assert (first["minute"], first["dir"], first["tfs"]) == (1, -1, "1m+3m+5m")
    assert (first["cycles"], first["smt_cycle"]) == ("10M+30M", "30M")
    assert (first["smt_x1"], first["smt_y1"], first["smt_x2"], first["smt_y2"]) == (
        20.0, 30.0, 40.0, 50.0
    )  # fmt: skip


def test_smt_intrabar_without_the_diverging_correlate_does_not_bet(tmp_path, smt_settings):
    path = one_minute_path(tmp_path, "ETHUSDT")
    eth = pd.read_parquet(path)
    eth["high"] = eth["open"]  # drop ETH's higher high: no correlate diverges any more
    eth.to_parquet(path, index=False)

    result = run_backtest(smt_settings, tmp_path)

    assert result.counts == counts_of(windows=4, no_signal=3, unresolved=1)


def test_confluence_intrabar_bets_where_a_and_b_agree_at_the_same_minute(tmp_path, smt_settings):
    s = dataclasses.replace(smt_settings, signal="confluence")

    result = run_backtest(s, tmp_path)

    assert result.counts == counts_of(windows=4, signals=1, bets=1, no_signal=2, unresolved=1)
    bet = result.bets.iloc[0]
    # B forms at minute 1 already, but A fires only at minute 2
    assert (bet["start_ts"], bet["minute"], bet["dir"]) == (LOSS_T0, SIGNAL_MINUTE, -1)
    assert (bet["signal"], bet["tfs"]) == ("confluence", "A:5m|B:5m")
    assert (bet["kind"], bet["mid"]) == ("RHRL", 4212.0)
    assert bet["cycles"] == "30M"
    assert (bet["smt_x1"], bet["smt_y1"], bet["smt_x2"], bet["smt_y2"]) == SMT_LINE_MINUTE_2
    assert (bet["entry"], bet["entry_delay_s"]) == (pytest.approx(LOSS_ENTRY), -100)


def test_confluence_intrabar_counts_a_against_b_as_conflict(tmp_path, smt_settings):
    s = dataclasses.replace(
        smt_settings, signal="confluence", mid=MidReactionCfg(direction="continuation")
    )

    result = run_backtest(s, tmp_path)

    # A turned around: Up on LOSS at minute 2, against B's Down
    assert result.counts == counts_of(windows=4, no_signal=2, conflict=1, unresolved=1)


def test_confluence_intrabar_ignores_confluence_k(tmp_path, smt_settings):
    s = dataclasses.replace(smt_settings, signal="confluence")
    expected = run_backtest(s, tmp_path)

    result = run_backtest(dataclasses.replace(s, confluence_k=3), tmp_path)

    pd.testing.assert_frame_equal(result.bets, expected.bets)
    assert result.counts == expected.counts


# Overlap goes by the line read at the decision minute, as in mode 1: a forming line also
# fires on the next window of its 30M window, and carried over after it ends at 15:30.
@pytest.mark.parametrize(
    ("state", "bet_offsets", "overlap"),
    [
        ("new", [0], [False]),
        ("forming", [0, 300], [False, True]),
        ("carried", [600, 900, 1200], [False, True, True]),
        ("on_chart", [0, 300, 600, 900, 1200], [False, True, True, True, True]),
    ],
)
def test_overlap_in_intrabar_mode(tmp_path, smt_settings, state, bet_offsets, overlap):
    later = [LOSS_T0 + BAR_S * i for i in range(1, 5)]  # 15:25 to 15:40
    extend_flat(tmp_path, until_ts=later[-1] + BAR_S)
    add_priced_markets(tmp_path, *later)
    s = dataclasses.replace(
        smt_settings, smt=SmtCfg(cycles=SMT_CYCLES, state=state), end_ts=later[-1] + BAR_S
    )

    result = run_backtest(s, tmp_path)

    bets = result.bets
    assert list(bets["start_ts"] - LOSS_T0) == bet_offsets
    assert set(bets["minute"]) == {1}
    assert list(bets["overlap"]) == overlap
    assert result.counts["overlap"] == sum(overlap)
    assert set(zip(bets["smt_x1"], bets["smt_x2"])) == {(SMT_X1, LOSS_T0)}  # one line
    assert_partition(result.counts)


def test_intrabar_smt_loads_the_correlates_with_the_mode_1_warmup(
    tmp_path, smt_settings, monkeypatch
):
    calls = []
    real_load_1m = backtest.load_1m

    def spy(symbol, start_ts, end_ts, cache_dir):
        calls.append((symbol, start_ts, end_ts))
        return real_load_1m(symbol, start_ts, end_ts, cache_dir)

    monkeypatch.setattr(backtest, "load_1m", spy)
    after_close = dataclasses.replace(smt_settings, mode="after_close")

    run_backtest(after_close, tmp_path)
    mode_1_calls = list(calls)
    calls.clear()
    run_backtest(smt_settings, tmp_path)

    assert calls == mode_1_calls
    assert [call[0] for call in calls] == [SYMBOL, *CORRELATE_SYMBOLS]


@pytest.mark.parametrize("how", ["up", "down", "walk"])
@pytest.mark.parametrize(
    "overrides",
    [
        {"smt_tfs": ("5m",), "smt": SmtCfg(cycles=frozenset({"10M", "30M", "90M"}), min_corr=2)},
        {
            "smt_tfs": ("1m", "5m"),
            "smt": dataclasses.replace(WALK_SMT, state="on_chart"),
        },
        {"signal": "confluence", "tfs": ("1m",), "smt_tfs": ("5m",)},
    ],
    ids=["smt_5m_three_cycles", "smt_1m_5m_on_chart", "confluence"],
)
def test_smt_intrabar_lookahead(tmp_path, overrides, how):
    s = smt_walk_settings(tmp_path, **overrides)
    before = run_backtest(s, tmp_path)
    assert_partition(before.counts)
    fields = [*DECISION_FIELDS, *SMT_FIELDS]

    for chosen in chosen_bets(before.bets, s.smt_tfs[-1]):
        decision_ts = int(chosen["decision_ts"])
        random_walk_cache(tmp_path, correlates=True)  # undo the previous bet's perturbation
        perturb_chart_and_correlates(tmp_path, decision_ts, how)
        flip_quotes_after(tmp_path, decision_ts)
        after = run_backtest(s, tmp_path).bets

        pd.testing.assert_frame_equal(
            decisions(after, decision_ts, fields), decisions(before.bets, decision_ts, fields)
        )
        later_before = before.bets[before.bets["decision_ts"] > decision_ts]
        later_after = after[after["decision_ts"] > decision_ts]
        assert not later_after[fields].reset_index(drop=True).equals(
            later_before[fields].reset_index(drop=True)
        )  # the perturbation did reach the decisions after it


@pytest.mark.parametrize(
    "overrides",
    [{"smt_tfs": ("1m", "5m")}, {"signal": "confluence", "tfs": ("1m",), "smt_tfs": ("5m",)}],
    ids=["smt", "confluence"],
)
def test_smt_intrabar_prefix_invariance(tmp_path, overrides):
    s = smt_walk_settings(tmp_path, **overrides)
    before = run_backtest(s, tmp_path).bets
    fields = [*DECISION_FIELDS, *SMT_FIELDS]

    for chosen in chosen_bets(before, s.smt_tfs[-1]):
        decision_ts = int(chosen["decision_ts"])
        random_walk_cache(tmp_path, correlates=True)  # undo the previous bet's truncation
        truncate_candles(tmp_path, decision_ts, symbols=(SYMBOL, *CORRELATE_SYMBOLS))
        rewrite_quotes(tmp_path, keep=lambda slug, t: t <= decision_ts)
        after = run_backtest(s, tmp_path)

        assert (after.bets["decision_ts"] > decision_ts).sum() == 0
        assert_partition(after.counts)
        pd.testing.assert_frame_equal(
            decisions(after.bets, decision_ts, fields), decisions(before, decision_ts, fields)
        )
