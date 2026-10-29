import dataclasses
import math
import re
from collections import defaultdict

import numpy as np
import pandas as pd
import pytest
import requests
from fixtures import finder_cache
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
    NO_PRICE_OFFSET,
    SMT_CYCLES,
    SMT_LINE,
    START_TS,
    SYMBOL,
    UNRESOLVED_OFFSET,
    WARMUP_S,
    WIN_OFFSET,
    build_synthetic_cache,
    one_minute_path,
    synthetic_market,
)

from po3bt.data.bars import resample
from po3bt.data.binance import load_1m
from po3bt.data.polymarket import LONG_NAMES, slug_for, window_starts
from po3bt.data.store import (
    load_markets,
    load_prices,
    load_trade_slugs,
    markets_frame,
    prices_frame,
    save_markets,
    save_prices,
    save_trade_slugs,
)
from po3bt.data.sync import BINANCE_SYMBOLS
from po3bt.indicator.smt import CORRELATES, SmtLine
from po3bt.settings import FILLS, BacktestSettings
from po3bt.signals.intrabar import TfReading
from po3bt.signals.mid_reaction import MidReactionCfg, mid_reaction_series
from po3bt.signals.smt_signal import SmtCfg
from po3bt.sim import backtest
from po3bt.sim.backtest import run_backtest
from po3bt.sim.fees import bet_result, fee_per_share
from po3bt.stats.features import TOUCH_WINDOWS, add_features
from po3bt.stats.features import warmup_s as features_warmup_s

WIN_T0 = START_TS + WIN_OFFSET
NO_PRICE_T0 = START_TS + NO_PRICE_OFFSET
LOSS_T0 = START_TS + LOSS_OFFSET

BET_COLUMNS = [
    "slug", "start_ts", "decision_ts", "minute", "dir", "signal", "tfs", "kind", "mid",
    "strength", "first_touch", "cycles", "smt_cycle", "overlap", "smt_x1", "smt_y1", "smt_x2",
    "smt_y2", "entry", "entry_delay_s", "quote_ts", "fill", "fee_ps", "fee_rate", "fee_exponent",
    "outcome", "won", "pnl", "stake", "session", "hour", "weekday", "regime", "fee_regime", "holdout",
]  # fmt: skip
SMT_COLUMNS = [
    "signal", "cycles", "smt_cycle", "overlap", "smt_x1", "smt_y1", "smt_x2", "smt_y2"
]  # fmt: skip
COUNT_KEYS = {
    "expected", "missing", "windows", "signals", "bets", "no_signal", "conflict", "no_data",
    "no_price", "no_fill", "no_trades", "above_cap", "unresolved", "fee_unknown", "filtered",
    "gated", "overlap",
}  # fmt: skip
OUTCOMES = (
    "unresolved", "fee_unknown", "no_signal", "conflict", "no_data", "filtered", "gated",
    "no_price", "no_fill", "no_trades", "above_cap", "bets",
)  # fmt: skip
# the outcomes of a window with a signal
SIGNAL_OUTCOMES = (
    "bets", "filtered", "gated", "no_price", "no_fill", "no_trades", "above_cap"
)  # fmt: skip
WINDOWS_IN_AN_HOUR = 12
DECISION_FIELDS = ["slug", "start_ts", "dir", "tfs", "kind", "mid", "entry"]
SMT_DECISION_FIELDS = [*DECISION_FIELDS, *SMT_COLUMNS]
ENTRY = 0.505
STRENGTH_WIN = 28 / 9  # close 4159 on the RHRL 4131, half-band 9
STRENGTH_LOSS = 7 / 9  # close 4205 on the RHRL 4212
FEE_PS = fee_per_share(ENTRY, FEE_RATE, FEE_EXPONENT, True)
# Keeps the warm-up of a day-long SMT cycle (3 days) or of 300 15m bars inside the month.
WALK_START_TS = MONTH_START_TS + 4 * 86400


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the backtest must read the cache, never the network")

    monkeypatch.setattr(requests, "get", refuse)


@pytest.fixture
def settings(tmp_path):
    return build_synthetic_cache(tmp_path)


@pytest.fixture
def smt_settings(tmp_path):
    return dataclasses.replace(build_synthetic_cache(tmp_path, correlates=True), signal="smt")


def counts_of(expected=WINDOWS_IN_AN_HOUR, **overrides):
    counts = {**dict.fromkeys(COUNT_KEYS, 0), "expected": expected, **overrides}
    return {**counts, "missing": expected - counts["windows"]}


def scale_candles(cache_dir, from_ts, to_ts=None, factor=1.1):
    path = one_minute_path(cache_dir)
    frame = pd.read_parquet(path)
    hit = frame["ts"] >= from_ts
    if to_ts is not None:
        hit &= frame["ts"] < to_ts
    frame.loc[hit, ["open", "high", "low", "close"]] *= factor
    frame.to_parquet(path, index=False)


def add_markets(cache_dir, *markets):
    stored = load_markets(cache_dir, ASSET, DURATION)
    combined = pd.concat([stored, markets_frame(markets)], ignore_index=True)
    save_markets(cache_dir, ASSET, DURATION, combined)


def add_priced_markets(cache_dir, *t0s):
    """Markets opening at t0s, each with an even Up quote 30 s before its open."""
    add_markets(cache_dir, *(synthetic_market(t0, outcome=0) for t0 in t0s))
    stored = load_prices(cache_dir, ASSET, DURATION)
    added = prices_frame([(slug_for(ASSET, DURATION, t0), t0 - 30, 0.5) for t0 in t0s])
    save_prices(cache_dir, ASSET, DURATION, pd.concat([stored, added], ignore_index=True))


def extend_flat(cache_dir, until_ts):
    """Continue every stored symbol's 1m candles flat at its last close, up to until_ts."""
    for path in sorted((cache_dir / "binance").glob("*/*.parquet")):
        frame = pd.read_parquet(path)
        last = frame.iloc[-1]
        flat = pd.DataFrame({"ts": np.arange(int(last["ts"]) + 60, until_ts, 60), "volume": 1.0})
        for column in ("open", "high", "low", "close"):
            flat[column] = last["close"]
        pd.concat([frame, flat[frame.columns]], ignore_index=True).to_parquet(path, index=False)


def truncate_candles(cache_dir, before_ts):
    for symbol in (SYMBOL, *CORRELATE_SYMBOLS):
        path = one_minute_path(cache_dir, symbol)
        candles = pd.read_parquet(path)
        candles[candles["ts"] < before_ts].to_parquet(path, index=False)


def set_outcome(cache_dir, outcome, *start_tss):
    markets = load_markets(cache_dir, ASSET, DURATION)
    markets.loc[markets["start_ts"].isin(start_tss), "outcome"] = outcome
    save_markets(cache_dir, ASSET, DURATION, markets)


def set_fee_unknown(cache_dir, *start_tss):
    markets = load_markets(cache_dir, ASSET, DURATION)
    hit = markets["start_ts"].isin(start_tss)
    markets.loc[hit, ["fee_rate", "fee_exponent"]] = float("nan")
    markets.loc[hit, ["fees_enabled", "fee_known"]] = False
    save_markets(cache_dir, ASSET, DURATION, markets)


def decisions(bets, up_to_ts, fields=DECISION_FIELDS):
    rows = bets[bets["start_ts"] <= up_to_ts]
    return rows[fields].reset_index(drop=True)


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


def random_walk_cache(cache_dir, start_ts, end_ts, correlates=False):
    """Random-walk 1m candles over the fixture month, and a priced market for every window.

    correlates=True also writes an independent random walk for each correlate of the asset.
    """
    rng = np.random.default_rng(3)
    path = one_minute_path(cache_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    random_walk_candles(rng, 95_000).to_parquet(path, index=False)
    if correlates:
        for k, (symbol, level) in enumerate(zip(CORRELATE_SYMBOLS, CORRELATE_LEVELS, strict=True)):
            scale = level / 95_000  # the chart's moves, relative to its level
            rng_k = np.random.default_rng(10 + k)
            candles = random_walk_candles(rng_k, level, 30 * scale, 12 * scale)
            path = one_minute_path(cache_dir, symbol)
            path.parent.mkdir(parents=True, exist_ok=True)
            candles.to_parquet(path, index=False)
    markets = [
        synthetic_market(t0, outcome=int(rng.integers(0, 2)))
        for t0 in window_starts(DURATION, start_ts, end_ts)
    ]
    save_markets(cache_dir, ASSET, DURATION, markets_frame(markets))
    points = [(market.slug, market.start_ts - 30, 0.5) for market in markets]
    save_prices(cache_dir, ASSET, DURATION, prices_frame(points))


def walk_settings(**overrides):
    # priced, as random_walk_cache quotes, by the last quote before the open
    end_ts = WALK_START_TS + 86400
    return BacktestSettings(
        asset=ASSET,
        duration=DURATION,
        start_ts=WALK_START_TS,
        end_ts=end_ts,
        **{"fill": "last_quote", **overrides},
    )


def test_counts_classify_every_window_of_the_synthetic_cache(tmp_path, settings):
    result = run_backtest(settings, tmp_path)

    assert result.counts == counts_of(windows=4, signals=3, bets=2, no_price=1, unresolved=1)


def test_pnl_sums_one_winning_and_one_losing_bet_at_the_same_entry(tmp_path, settings):
    result = run_backtest(settings, tmp_path)

    expected = bet_result(10, ENTRY, FEE_PS, True) + bet_result(10, ENTRY, FEE_PS, False)
    assert result.bets["pnl"].sum() == pytest.approx(expected)


def test_bets_have_the_documented_columns_in_order(tmp_path, settings):
    result = run_backtest(settings, tmp_path)

    assert list(result.bets.columns) == BET_COLUMNS


def test_winning_bet_is_up_on_the_5m_rhrl_at_the_price_before_the_open(tmp_path, settings):
    result = run_backtest(settings, tmp_path)

    win = result.bets.iloc[0]
    assert win["slug"] == slug_for(ASSET, DURATION, WIN_T0)
    assert win["start_ts"] == WIN_T0
    assert (win["dir"], win["tfs"], win["kind"], win["mid"]) == (1, "5m", "RHRL", 4131.0)
    assert win["entry"] == pytest.approx(ENTRY)  # the 0.90 point after the open is ignored
    assert win["fee_ps"] == pytest.approx(FEE_PS)
    assert (win["outcome"], win["won"], win["stake"]) == (1, True, 10.0)
    assert win["pnl"] == pytest.approx(bet_result(10, ENTRY, FEE_PS, True))


def test_losing_bet_is_down_on_the_5m_rhrl_and_pays_the_down_price(tmp_path, settings):
    result = run_backtest(settings, tmp_path)

    loss = result.bets.iloc[1]
    assert loss["slug"] == slug_for(ASSET, DURATION, LOSS_T0)
    assert loss["start_ts"] == LOSS_T0
    assert (loss["dir"], loss["tfs"], loss["kind"], loss["mid"]) == (-1, "5m", "RHRL", 4212.0)
    assert loss["entry"] == pytest.approx(ENTRY)  # 1 - 0.505 + 0.01
    assert loss["fee_ps"] == pytest.approx(FEE_PS)
    assert (loss["outcome"], loss["won"]) == (1, False)
    assert loss["pnl"] == pytest.approx(bet_result(10, ENTRY, FEE_PS, False))


def test_down_outcome_makes_the_up_bet_lose_and_the_down_bet_win(tmp_path, settings):
    set_outcome(tmp_path, 0, WIN_T0, LOSS_T0)  # WIN bets Up, LOSS bets Down

    result = run_backtest(settings, tmp_path)

    assert list(result.bets["start_ts"]) == [WIN_T0, LOSS_T0]
    assert list(result.bets["dir"]) == [1, -1]
    assert list(result.bets["outcome"]) == [0, 0]
    assert list(result.bets["won"]) == [False, True]
    assert list(result.bets["pnl"]) == pytest.approx(
        [bet_result(10, ENTRY, FEE_PS, False), bet_result(10, ENTRY, FEE_PS, True)]
    )


def test_mode_1_unchanged(tmp_path, settings):
    result = run_backtest(settings, tmp_path)

    bets = result.bets
    assert settings.mode == "after_close"
    assert list(bets["start_ts"]) == list(bets["decision_ts"]) == [WIN_T0, LOSS_T0]
    assert list(bets["minute"]) == [0, 0]
    assert list(bets["entry_delay_s"]) == [-30, -20]  # quotes 30 s and 20 s before the opens
    assert result.counts == counts_of(windows=4, signals=3, bets=2, no_price=1, unresolved=1)


@pytest.mark.parametrize("max_minute", [1, 4, 30])
def test_mode_1_ignores_max_minute(tmp_path, settings, max_minute):
    expected = run_backtest(settings, tmp_path)

    result = run_backtest(dataclasses.replace(settings, max_minute=max_minute), tmp_path)

    pd.testing.assert_frame_equal(result.bets, expected.bets)
    assert result.counts == expected.counts


def test_bets_carry_the_new_york_context_regime_and_fee_regime(tmp_path, settings):
    result = run_backtest(settings, tmp_path)

    win, loss = result.bets.to_dict("records")
    assert (win["session"], win["hour"], win["weekday"]) == ("NY", 9, 4)
    assert (loss["session"], loss["hour"], loss["weekday"]) == ("NY", 10, 4)
    assert win["regime"] == loss["regime"] == "single-price"
    assert win["fee_regime"] == loss["fee_regime"] == "0.072^1.0"


def test_holdout_marks_the_bets_in_the_last_fraction_of_the_range(tmp_path, settings):
    result = run_backtest(settings, tmp_path)  # holdout starts 70% in: 15:00 + 0.7 * 1h

    assert list(result.bets["holdout"]) == [False, True]
    assert result.bets["holdout"].dtype == bool


@pytest.mark.parametrize(
    ("holdout_frac", "expected"), [(0.0, [False, False]), (1.0, [True, True])]
)
def test_holdout_fraction_extremes_cover_none_or_all_of_the_range(
    tmp_path, settings, holdout_frac, expected
):
    s = dataclasses.replace(settings, holdout_frac=holdout_frac)

    result = run_backtest(s, tmp_path)

    assert list(result.bets["holdout"]) == expected


def test_bets_have_numeric_dtypes_and_bool_flags(tmp_path, settings):
    result = run_backtest(settings, tmp_path)

    dtypes = result.bets.dtypes.astype(str).to_dict()
    assert dtypes["start_ts"] == dtypes["dir"] == dtypes["outcome"] == "int64"
    assert dtypes["decision_ts"] == dtypes["minute"] == dtypes["entry_delay_s"] == "int64"
    assert dtypes["quote_ts"] == dtypes["hour"] == dtypes["weekday"] == "int64"
    assert dtypes["won"] == dtypes["holdout"] == "bool"
    assert dtypes["fill"] == "object"
    assert dtypes["first_touch"] == "bool"
    for column in (
        "mid", "strength", "entry", "fee_ps", "fee_rate", "fee_exponent", "pnl", "stake"
    ):
        assert dtypes[column] == "float64"


def test_stake_and_premium_flow_into_entry_and_pnl(tmp_path, settings):
    s = dataclasses.replace(settings, stake=20.0, premium=0.02)

    result = run_backtest(s, tmp_path)

    win = result.bets.iloc[0]
    entry = 0.495 + 0.02
    fee_ps = fee_per_share(entry, FEE_RATE, FEE_EXPONENT, True)
    assert win["entry"] == pytest.approx(entry)
    assert win["stake"] == 20.0
    assert win["pnl"] == pytest.approx(bet_result(20.0, entry, fee_ps, True))


def test_markets_without_fees_have_zero_fee_and_the_none_fee_regime(tmp_path, settings):
    markets = load_markets(tmp_path, ASSET, DURATION)
    markets["fees_enabled"] = False
    save_markets(tmp_path, ASSET, DURATION, markets)

    result = run_backtest(settings, tmp_path)

    assert list(result.bets["fee_ps"]) == [0.0, 0.0]
    assert list(result.bets["fee_regime"]) == ["none", "none"]
    assert list(result.bets["pnl"]) == pytest.approx(
        [bet_result(10, ENTRY, 0.0, True), bet_result(10, ENTRY, 0.0, False)]
    )


def test_window_whose_fee_is_unknown_is_skipped_and_counted_instead_of_bet_fee_free(
    tmp_path, settings
):
    set_fee_unknown(tmp_path, WIN_T0)

    result = run_backtest(settings, tmp_path)

    assert result.counts == counts_of(
        windows=4, signals=2, bets=1, no_price=1, unresolved=1, fee_unknown=1
    )
    assert list(result.bets["start_ts"]) == [LOSS_T0]
    assert "none" not in set(result.bets["fee_regime"])


def test_fee_unknown_is_checked_after_unresolved_and_before_the_signal(tmp_path, settings):
    flat_t0 = START_TS + 1200  # the 5m bar before it is flat: it would count no_signal
    add_markets(tmp_path, synthetic_market(flat_t0, outcome=1))
    set_fee_unknown(tmp_path, flat_t0, START_TS + UNRESOLVED_OFFSET)

    result = run_backtest(settings, tmp_path)

    assert result.counts == counts_of(
        windows=5, signals=3, bets=2, no_price=1, unresolved=1, fee_unknown=1
    )


def test_coverage_counts_the_expected_windows_of_the_range_and_the_missing_ones(
    tmp_path, settings
):
    result = run_backtest(settings, tmp_path)

    assert len(window_starts(DURATION, settings.start_ts, settings.end_ts)) == 12
    assert (result.counts["expected"], result.counts["windows"]) == (12, 4)
    assert result.counts["missing"] == 8


def test_coverage_of_a_range_without_markets_is_all_missing(tmp_path, settings):
    s = dataclasses.replace(settings, end_ts=settings.start_ts + 86400)  # one day: 288 windows
    save_markets(tmp_path, ASSET, DURATION, markets_frame([]))

    result = run_backtest(s, tmp_path)

    assert result.counts == counts_of(expected=288)
    assert result.counts["missing"] == 288


def test_coverage_counts_the_repeated_dst_hour_once(tmp_path, settings):
    fall_back_day = (1793505600, 1793595600)  # 2026-11-01 in New York: 25 hourly windows
    starts = window_starts("1h", *fall_back_day)
    stored = {slug_for(ASSET, "1h", ts): ts for ts in starts}  # 24 slugs, as Polymarket has
    markets = [
        dataclasses.replace(synthetic_market(ts, outcome=-1), slug=slug, end_ts=ts + 3600)
        for slug, ts in stored.items()
    ]
    save_markets(tmp_path, ASSET, "1h", markets_frame(markets))
    s = dataclasses.replace(
        settings, duration="1h", start_ts=fall_back_day[0], end_ts=fall_back_day[1]
    )

    result = run_backtest(s, tmp_path)

    assert (len(starts), len(stored)) == (25, 24)
    assert result.counts["expected"] == result.counts["windows"] == 24
    assert result.counts["missing"] == 0


def test_session_is_none_when_the_open_is_outside_every_session(tmp_path):
    evening = START_TS + 7 * 3600  # 21:30Z, 16:30 in New York: after NY, before Asia
    s = build_synthetic_cache(tmp_path, start_ts=evening)

    result = run_backtest(s, tmp_path)

    assert list(result.bets["session"]) == ["none", "none"]
    assert list(result.bets["hour"]) == [16, 17]


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        ({"sessions": frozenset({"NY"})}, dict(bets=2, no_price=1)),
        ({"sessions": frozenset({"London"})}, dict(filtered=3)),
        ({"sessions": frozenset({"none"})}, dict(filtered=3)),
        ({"hours": frozenset({9})}, dict(bets=1, no_price=1, filtered=1)),
        ({"hours": frozenset({10})}, dict(bets=1, filtered=2)),
        ({"hours": frozenset()}, dict(filtered=3)),
        ({"weekdays": frozenset({4})}, dict(bets=2, no_price=1)),
        ({"weekdays": frozenset({0, 1})}, dict(filtered=3)),
    ],
)
def test_filters_run_on_the_open_and_before_the_price_lookup(
    tmp_path, settings, filters, expected
):
    s = dataclasses.replace(settings, **filters)

    result = run_backtest(s, tmp_path)

    assert result.counts == counts_of(windows=4, signals=3, unresolved=1, **expected)


def test_session_filter_accepts_the_none_label_outside_every_session(tmp_path):
    evening = START_TS + 7 * 3600
    s = dataclasses.replace(
        build_synthetic_cache(tmp_path, start_ts=evening), sessions=frozenset({"none"})
    )

    result = run_backtest(s, tmp_path)

    assert result.counts["bets"] == 2


def test_price_cap_above_the_entry_skips_the_bet_as_above_cap(tmp_path, settings):
    s = dataclasses.replace(settings, price_cap=0.50)

    result = run_backtest(s, tmp_path)

    assert result.counts == counts_of(windows=4, signals=3, above_cap=2, no_price=1, unresolved=1)
    assert result.bets.empty


def test_price_cap_above_the_entry_keeps_the_bets(tmp_path, settings):
    s = dataclasses.replace(settings, price_cap=0.51)

    result = run_backtest(s, tmp_path)

    assert result.counts["bets"] == 2 and result.counts["above_cap"] == 0


# --- the fill models ----------------------------------------------------------------------


def trades_settings(cache_dir, **overrides):
    return dataclasses.replace(
        build_synthetic_cache(cache_dir, trades=True), **{"fill": "trades", **overrides}
    )


def unsync_trades(cache_dir, *t0s):
    synced = load_trade_slugs(cache_dir, ASSET, DURATION)
    dropped = {slug_for(ASSET, DURATION, t0) for t0 in t0s}
    save_trade_slugs(cache_dir, ASSET, DURATION, synced - dropped)


def test_every_fill_model_has_a_pricer():
    assert set(backtest.PRICERS) == set(FILLS)


def test_next_quote_prices_from_the_first_point_after_decision_plus_latency(tmp_path, settings):
    s = dataclasses.replace(settings, fill="next_quote")

    result = run_backtest(s, tmp_path)

    bets = result.bets
    assert list(bets["start_ts"]) == [WIN_T0, NO_PRICE_T0, LOSS_T0]
    assert list(bets["dir"]) == [1, 1, -1]
    # Up at 0.90 + 0.01, Up at 0.50 + 0.01 and Down at 1 - 0.10 + 0.01, all after the open
    assert list(bets["entry"]) == pytest.approx([0.91, 0.51, 0.91])
    assert list(bets["entry_delay_s"]) == [30, 10, 20]
    assert list(bets["quote_ts"]) == [WIN_T0 + 30, NO_PRICE_T0 + 10, LOSS_T0 + 20]
    assert list(bets["fill"]) == ["next_quote"] * 3
    assert list(bets["fee_ps"]) == pytest.approx(
        [fee_per_share(entry, FEE_RATE, FEE_EXPONENT, True) for entry in (0.91, 0.51, 0.91)]
    )
    assert result.counts["no_price"] == 0
    assert result.counts == counts_of(windows=4, signals=3, bets=3, unresolved=1)


@pytest.mark.parametrize(
    ("overrides", "bet_t0s"),
    [
        # from 20 s after the open: NO_PRICE's point at +10 s is too early, LOSS's at +20 s is
        # just in time
        ({"latency_s": 20}, [WIN_T0, LOSS_T0]),
        # up to 2 + 15 s after the open: only NO_PRICE's point at +10 s comes in time
        ({"max_wait_s": 15}, [NO_PRICE_T0]),
        ({"latency_s": 0, "max_wait_s": 10}, [NO_PRICE_T0]),  # and so it does up to +10 s
    ],
)
def test_next_quote_waits_for_the_latency_and_at_most_max_wait(
    tmp_path, settings, overrides, bet_t0s
):
    s = dataclasses.replace(settings, fill="next_quote", **overrides)

    result = run_backtest(s, tmp_path)

    assert list(result.bets["start_ts"]) == bet_t0s
    assert result.counts["no_price"] == 3 - len(bet_t0s)


def test_last_quote_keeps_the_old_entries_with_negative_delays(tmp_path, settings):
    result = run_backtest(settings, tmp_path)

    bets = result.bets
    assert settings.fill == "last_quote"
    assert list(bets["start_ts"]) == [WIN_T0, LOSS_T0]
    assert list(bets["entry"]) == pytest.approx([0.505, 0.505])
    assert list(bets["entry_delay_s"]) == [-30, -20]
    assert list(bets["quote_ts"]) == [WIN_T0 - 30, LOSS_T0 - 20]
    assert list(bets["fill"]) == ["last_quote"] * 2
    assert result.counts == counts_of(windows=4, signals=3, bets=2, no_price=1, unresolved=1)


def test_trades_fill_prices_the_synced_windows(tmp_path):
    s = trades_settings(tmp_path)

    result = run_backtest(s, tmp_path)

    win, loss = result.bets.to_dict("records")
    # 10 Up shares at 0.60, then the last $4 of the stake at 0.62: the buy before the latency,
    # the one before the decision, the Down buy and the Up sell are not read
    assert win["start_ts"] == WIN_T0
    assert win["entry"] == pytest.approx(10 / (10 + 4 / 0.62))
    assert (win["quote_ts"], win["entry_delay_s"]) == (WIN_T0 + 5, 5)
    assert win["fee_ps"] == pytest.approx(fee_per_share(win["entry"], FEE_RATE, FEE_EXPONENT, True))
    assert win["pnl"] == pytest.approx(bet_result(10, win["entry"], win["fee_ps"], True))
    assert loss["start_ts"] == LOSS_T0
    assert loss["entry"] == pytest.approx(0.30)
    assert (loss["quote_ts"], loss["entry_delay_s"]) == (LOSS_T0 + 4, 4)
    assert list(result.bets["fill"]) == ["trades", "trades"]
    assert result.counts["no_fill"] == 1  # NO_PRICE: $2 of Up buys, short of the $10 stake
    assert result.counts["no_trades"] == 0
    assert result.counts == counts_of(windows=4, signals=3, bets=2, no_fill=1, unresolved=1)


def test_trades_fill_adds_no_premium(tmp_path):
    result = run_backtest(trades_settings(tmp_path, premium=0.05), tmp_path)

    assert list(result.bets["entry"]) == pytest.approx([10 / (10 + 4 / 0.62), 0.30])


@pytest.mark.parametrize(
    ("overrides", "win_fill", "no_fill"),
    [
        ({"stake": 5.0}, (0.60, WIN_T0 + 3), 1),  # the 0.60 buys alone cover $5
        ({"latency_s": 4}, (0.62, WIN_T0 + 5), 1),  # from +4 s: only the 0.62 buys
        ({"fill_window_s": 2}, None, 2),  # up to +4 s: WIN's $6 fall short too
    ],
)
def test_trades_fill_reads_stake_latency_and_fill_window(tmp_path, overrides, win_fill, no_fill):
    result = run_backtest(trades_settings(tmp_path, **overrides), tmp_path)

    bets = result.bets.set_index("start_ts")
    assert (bets.loc[LOSS_T0, "entry"], bets.loc[LOSS_T0, "quote_ts"]) == (
        pytest.approx(0.30), LOSS_T0 + 4
    )  # fmt: skip
    if win_fill is None:
        assert WIN_T0 not in bets.index
    else:
        assert (bets.loc[WIN_T0, "entry"], bets.loc[WIN_T0, "quote_ts"]) == (
            pytest.approx(win_fill[0]), win_fill[1]
        )  # fmt: skip
    assert result.counts["no_fill"] == no_fill


def test_window_without_synced_trades_counts_no_trades(tmp_path):
    s = trades_settings(tmp_path)
    unsync_trades(tmp_path, LOSS_T0)  # its trades are still stored, but not marked synced

    result = run_backtest(s, tmp_path)

    assert list(result.bets["start_ts"]) == [WIN_T0]
    assert result.counts["no_trades"] == 1
    assert result.counts == counts_of(
        windows=4, signals=3, bets=1, no_fill=1, no_trades=1, unresolved=1
    )


def test_trades_fill_without_any_synced_trades_counts_every_signal_no_trades(tmp_path, settings):
    s = dataclasses.replace(settings, fill="trades")  # the cache has no trades

    result = run_backtest(s, tmp_path)

    assert result.bets.empty
    assert result.counts == counts_of(windows=4, signals=3, no_trades=3, unresolved=1)


# LOSS (10:20 in New York) is filtered out in every case, before it is priced
@pytest.mark.parametrize(
    ("fill", "unsynced", "price_cap", "expected"),
    [
        ("next_quote", (), 0.90, {"bets": 1, "above_cap": 1}),  # WIN's 0.91 is above the cap
        ("last_quote", (), 0.90, {"bets": 1, "no_price": 1}),
        ("trades", (), 0.90, {"bets": 1, "no_fill": 1}),
        ("trades", (), 0.55, {"above_cap": 1, "no_fill": 1}),  # WIN's 0.61 is above it
        ("trades", (NO_PRICE_T0,), 0.90, {"bets": 1, "no_trades": 1}),
        ("trades", (LOSS_T0,), 0.90, {"bets": 1, "no_fill": 1}),  # filtered, not no_trades
        ("trades", (WIN_T0, NO_PRICE_T0), 0.90, {"no_trades": 2}),
    ],
    ids=[
        "next_quote", "last_quote", "trades", "trades_above_cap", "trades_unsynced",
        "trades_unsynced_and_filtered", "trades_two_unsynced",
    ],
)  # fmt: skip
def test_signal_outcomes_sum_to_the_signals(tmp_path, fill, unsynced, price_cap, expected):
    s = trades_settings(tmp_path, fill=fill, price_cap=price_cap, hours=frozenset({9}))
    unsync_trades(tmp_path, *unsynced)

    result = run_backtest(s, tmp_path)

    counts = result.counts
    assert counts == counts_of(windows=4, signals=3, filtered=1, unresolved=1, **expected)
    assert counts["signals"] == sum(counts[outcome] for outcome in SIGNAL_OUTCOMES)
    assert sum(counts[outcome] for outcome in OUTCOMES) == counts["windows"]
    assert len(result.bets) == counts["bets"]


def test_fee_rate_and_exponent_columns(tmp_path, settings):
    markets = load_markets(tmp_path, ASSET, DURATION)
    markets.loc[markets["start_ts"] == LOSS_T0, "fees_enabled"] = False  # rate and exponent kept
    save_markets(tmp_path, ASSET, DURATION, markets)

    result = run_backtest(settings, tmp_path)

    win, loss = result.bets.to_dict("records")
    assert (win["fee_rate"], win["fee_exponent"]) == (FEE_RATE, FEE_EXPONENT)
    assert win["fee_ps"] == pytest.approx(
        fee_per_share(win["entry"], win["fee_rate"], win["fee_exponent"], True)
    )
    assert (loss["fee_rate"], loss["fee_exponent"], loss["fee_ps"]) == (0.0, 1.0, 0.0)
    assert (loss["fee_regime"], win["fee_regime"]) == ("none", "0.072^1.0")
    dtypes = result.bets.dtypes.astype(str)
    assert dtypes["fee_rate"] == dtypes["fee_exponent"] == "float64"


def test_two_timeframes_firing_together_join_in_length_order_and_read_the_largest(
    tmp_path, settings
):
    s = dataclasses.replace(settings, tfs=("5m", "1m"))

    result = run_backtest(s, tmp_path)

    win = result.bets.iloc[0]  # 1m fires +1 on FCL 4158, 5m +1 on RHRL 4131
    assert (win["dir"], win["tfs"], win["kind"], win["mid"]) == (1, "1m+5m", "RHRL", 4131.0)
    assert result.bets.iloc[1]["tfs"] == "5m"
    assert result.counts == counts_of(
        windows=4, signals=2, bets=2, conflict=1, unresolved=1
    )


def test_all_rule_needs_every_timeframe_to_fire(tmp_path, settings):
    s = dataclasses.replace(settings, tfs=("1m", "5m"), rule="all")

    result = run_backtest(s, tmp_path)

    assert list(result.bets["start_ts"]) == [WIN_T0]
    assert result.counts == counts_of(
        windows=4, signals=1, bets=1, no_signal=1, conflict=1, unresolved=1
    )


def test_atleast_rule_needs_rule_n_timeframes_to_fire(tmp_path, settings):
    s = dataclasses.replace(settings, tfs=("1m", "5m"), rule="atleast", rule_n=2)

    result = run_backtest(s, tmp_path)

    assert list(result.bets["start_ts"]) == [WIN_T0]


def test_window_without_a_signal_counts_no_signal(tmp_path, settings):
    flat_t0 = START_TS + 1200  # the 5m bar before it is flat
    add_markets(tmp_path, synthetic_market(flat_t0, outcome=1))

    result = run_backtest(settings, tmp_path)

    assert result.counts == counts_of(
        windows=5, signals=3, bets=2, no_signal=1, no_price=1, unresolved=1
    )


def test_bar_reacting_both_ways_counts_conflict(tmp_path, settings):
    # a flat window after UNRESOLVED's, read on the bar before it, which goes down through the
    # FCL mid 4158 and up through the EQ mid 4171.5 and closes between them: +1 and -1 at once
    t0 = START_TS + 2400
    path = one_minute_path(tmp_path)
    frame = pd.read_parquet(path)
    frame.loc[frame["ts"].between(t0 - BAR_S, t0 - 60), ["open", "high", "low", "close"]] = 4165.0
    frame.loc[frame["ts"] == t0 - BAR_S, ["high", "low"]] = [4175.0, 4150.0]
    frame.to_parquet(path, index=False)
    add_markets(tmp_path, synthetic_market(t0, outcome=1))

    result = run_backtest(settings, tmp_path)

    assert result.counts == counts_of(
        windows=5, signals=3, bets=2, no_price=1, conflict=1, unresolved=1
    )
    assert t0 not in set(result.bets["start_ts"])


def test_window_before_the_first_candle_counts_no_data(tmp_path, settings):
    first_candle_ts = START_TS - WARMUP_S
    add_markets(tmp_path, synthetic_market(first_candle_ts, outcome=1))
    s = dataclasses.replace(settings, start_ts=first_candle_ts)

    result = run_backtest(s, tmp_path)

    assert result.counts == counts_of(
        expected=24, windows=5, signals=3, bets=2, no_data=1, no_price=1, unresolved=1
    )


def test_no_candles_in_the_loaded_range_counts_every_resolved_window_as_no_data(
    tmp_path, settings
):
    week_later = START_TS + 7 * 86400
    add_markets(tmp_path, synthetic_market(week_later, outcome=1))
    s = dataclasses.replace(settings, start_ts=week_later, end_ts=week_later + 3600)

    result = run_backtest(s, tmp_path)

    assert result.counts == counts_of(windows=1, no_data=1)
    assert result.bets.empty


def test_unresolved_windows_are_counted_as_unresolved_whatever_the_candles_say(
    tmp_path, settings
):
    first_candle_ts = START_TS - WARMUP_S
    add_markets(
        tmp_path,
        synthetic_market(START_TS + 1200, outcome=-1),  # the bar before it is flat: no signal
        synthetic_market(first_candle_ts, outcome=-1),  # no candle before it: no data
    )
    s = dataclasses.replace(settings, start_ts=first_candle_ts)

    result = run_backtest(s, tmp_path)

    assert result.counts == counts_of(
        expected=24, windows=6, signals=3, bets=2, no_price=1, unresolved=3
    )


def test_windows_are_the_markets_opening_from_start_up_to_end_exclusive(tmp_path, settings):
    s = dataclasses.replace(settings, start_ts=WIN_T0, end_ts=LOSS_T0)

    result = run_backtest(s, tmp_path)

    assert result.counts == counts_of(
        expected=7, windows=3, signals=2, bets=1, no_price=1, unresolved=1
    )
    assert list(result.bets["start_ts"]) == [WIN_T0]


def test_range_without_markets_returns_an_empty_typed_result_without_loading_candles(
    tmp_path, settings
):
    s = dataclasses.replace(settings, asset="eth")  # nothing synced for eth

    result = run_backtest(s, tmp_path)

    assert result.counts == counts_of()
    assert list(result.bets.columns) == BET_COLUMNS
    assert result.bets.empty
    assert result.bets["start_ts"].dtype == "int64"
    assert result.bets["won"].dtype == bool
    assert result.bets["pnl"].dtype == "float64"


@pytest.mark.parametrize(
    ("asset", "symbol"), [("btc", "BTCUSDT"), ("eth", "ETHUSDT"), ("sol", "SOLUSDT")]
)
def test_candles_come_from_the_assets_binance_symbol(
    tmp_path, settings, monkeypatch, asset, symbol
):
    save_markets(tmp_path, asset, DURATION, markets_frame([synthetic_market(WIN_T0, 1)]))
    calls = spy_on_load_1m(monkeypatch)
    s = dataclasses.replace(settings, asset=asset)

    run_backtest(s, tmp_path)

    assert [call[0] for call in calls] == [symbol]


@pytest.mark.parametrize(
    ("tfs", "warmup_s"),
    [
        (("5m",), 300 * 300),
        (("1m", "5m"), 300 * 300),
        (("5m", "15m"), 300 * 900),
        (("1h",), 300 * 3600),
    ],
)
def test_candles_are_loaded_with_a_warmup_of_300_bars_of_the_longest_timeframe(
    tmp_path, settings, monkeypatch, tfs, warmup_s
):
    calls = spy_on_load_1m(monkeypatch)
    s = dataclasses.replace(settings, tfs=tfs)

    run_backtest(s, tmp_path)

    assert calls == [("BTCUSDT", s.start_ts - warmup_s, s.end_ts, tmp_path)]


@pytest.mark.parametrize("tfs", [("5m",), ("1m", "5m")])
@pytest.mark.parametrize("t0", [WIN_T0, LOSS_T0])
def test_bets_up_to_a_window_ignore_every_candle_from_its_open(tmp_path, settings, tfs, t0):
    s = dataclasses.replace(settings, tfs=tfs)
    before = run_backtest(s, tmp_path).bets
    assert t0 in set(before["start_ts"])

    scale_candles(tmp_path, from_ts=t0)
    after = run_backtest(s, tmp_path).bets

    pd.testing.assert_frame_equal(decisions(after, t0), decisions(before, t0))


def test_scaling_the_candles_before_the_open_does_change_the_bet(tmp_path, settings):
    before = run_backtest(settings, tmp_path).bets

    scale_candles(tmp_path, from_ts=WIN_T0 - BAR_S, to_ts=WIN_T0)
    after = run_backtest(settings, tmp_path).bets

    assert WIN_T0 in set(before["start_ts"])
    assert WIN_T0 not in set(after["start_ts"])


@pytest.mark.parametrize("bet", [15, 50])
@pytest.mark.parametrize("overrides", [{}, {"tfs": ("1m", "3m", "5m")}], ids=["default", "3tfs"])
def test_auto_po3_decisions_up_to_a_bet_survive_dropping_every_candle_from_its_open(
    tmp_path, overrides, bet
):
    start_ts = MONTH_START_TS + 2 * 86400  # keeps the warm-up of 300 5m bars inside the month
    random_walk_cache(tmp_path, start_ts, start_ts + 86400)
    s = BacktestSettings(
        asset=ASSET,
        duration=DURATION,
        start_ts=start_ts,
        end_ts=start_ts + 86400,
        fill="last_quote",  # random_walk_cache quotes each window 30 s before its open only
        **overrides,
    )
    assert s.po3 == "Auto"
    before = run_backtest(s, tmp_path).bets
    t0 = int(before["start_ts"].iloc[bet])

    path = one_minute_path(tmp_path)
    candles = pd.read_parquet(path)
    candles[candles["ts"] < t0].to_parquet(path, index=False)
    after = run_backtest(s, tmp_path).bets

    assert (after["start_ts"] > t0).sum() == 0
    pd.testing.assert_frame_equal(decisions(after, t0), decisions(before, t0))


@pytest.mark.parametrize(
    "overrides",
    [
        {"asset": "ada"},
        {"duration": "2m"},
        {"tfs": ()},
        {"tfs": ("5m", "7m")},
        {"smt_tfs": ()},
        {"smt_tfs": ("5m", "7m")},
    ],
)
def test_unsupported_settings_raise_value_error(tmp_path, settings, overrides):
    s = dataclasses.replace(settings, **overrides)

    with pytest.raises(ValueError):
        run_backtest(s, tmp_path)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"smt_tfs": ()}, "at least one SMT timeframe is required"),
        ({"smt_tfs": ("5m", "7m")}, "unsupported SMT timeframes ['7m']"),
    ],
)
def test_smt_timeframes_are_validated_like_the_timeframes(tmp_path, settings, overrides, message):
    s = dataclasses.replace(settings, **overrides)

    with pytest.raises(ValueError, match=re.escape(message)):
        run_backtest(s, tmp_path)


@pytest.mark.parametrize(
    ("signal", "asset", "min_corr", "message"),
    [
        ("smt", "eth", 3, "min_corr 3 is more than the 2 correlates of eth (BTCUSDT, SOLUSDT)"),
        ("confluence", "sol", 3, "min_corr 3 is more than the 2 correlates of sol"),
        ("smt", "btc", 4, "min_corr 4 is more than the 3 correlates of btc"),
    ],
)
def test_min_corr_above_the_assets_correlates_raises(
    tmp_path, settings, signal, asset, min_corr, message
):
    s = dataclasses.replace(settings, signal=signal, asset=asset, smt=SmtCfg(min_corr=min_corr))

    with pytest.raises(ValueError, match=re.escape(message)):
        run_backtest(s, tmp_path)


def test_min_corr_is_not_checked_for_the_mid_signal(tmp_path, settings):
    expected = run_backtest(settings, tmp_path)

    result = run_backtest(dataclasses.replace(settings, smt=SmtCfg(min_corr=4)), tmp_path)

    pd.testing.assert_frame_equal(result.bets, expected.bets)


def test_smt_min_corr_up_to_the_assets_correlates_runs(tmp_path, smt_settings):
    s = dataclasses.replace(smt_settings, smt=SmtCfg(cycles=SMT_CYCLES, min_corr=3))

    result = run_backtest(s, tmp_path)

    assert result.counts["windows"] == 4  # only ETH diverges, so no window fires
    assert result.counts["bets"] == 0


def test_the_symbol_tables_agree():
    assert set(backtest.SYMBOLS) == set(BINANCE_SYMBOLS) == set(CORRELATES) == set(LONG_NAMES)
    assert {"xrp", "doge"} <= set(backtest.SYMBOLS)
    for asset, symbol in backtest.SYMBOLS.items():
        assert BINANCE_SYMBOLS[asset][0] == symbol
        assert set(CORRELATES[asset]) <= set(BINANCE_SYMBOLS[asset])


def test_strength_of_a_mid_bet_is_the_series_value_of_its_bar(tmp_path, settings):
    result = run_backtest(settings, tmp_path)

    bets = result.bets.set_index("start_ts")
    assert bets.loc[WIN_T0, "strength"] == pytest.approx(STRENGTH_WIN)
    assert bets.loc[LOSS_T0, "strength"] == pytest.approx(STRENGTH_LOSS)
    series = mid_reaction_series(
        resample(load_1m(SYMBOL, settings.start_ts - 3600, settings.end_ts, tmp_path), "5m"),
        300,
        settings.mid,
        settings.po3,
        settings.dr_width,
    )
    bar = series[series["close_ts"] == WIN_T0].iloc[0]
    assert bets.loc[WIN_T0, "strength"] == bar["strength"]


def test_second_signal_on_the_same_level_within_three_windows_is_not_a_first_touch(
    tmp_path, settings
):
    s = dataclasses.replace(settings, fill="next_quote")  # prices NO_PRICE too

    bets = run_backtest(s, tmp_path).bets.set_index("start_ts")

    assert bets.loc[WIN_T0, "mid"] == bets.loc[NO_PRICE_T0, "mid"]
    assert bets.loc[WIN_T0, "first_touch"]
    assert not bets.loc[NO_PRICE_T0, "first_touch"]
    assert bets.loc[LOSS_T0, "first_touch"]


def test_a_signal_dropped_by_the_price_cap_still_counts_as_a_touch(tmp_path, settings):
    s = dataclasses.replace(settings, fill="next_quote", price_cap=0.6)  # WIN is above the cap

    bets = run_backtest(s, tmp_path).bets.set_index("start_ts")

    assert WIN_T0 not in bets.index
    assert not bets.loc[NO_PRICE_T0, "first_touch"]


def _set_market(cache_dir, start_ts, **values):
    markets = load_markets(cache_dir, ASSET, DURATION)
    for column, value in values.items():
        markets.loc[markets["start_ts"] == start_ts, column] = value
    save_markets(cache_dir, ASSET, DURATION, markets)


def _drop_market(cache_dir, start_ts):
    markets = load_markets(cache_dir, ASSET, DURATION)
    save_markets(cache_dir, ASSET, DURATION, markets[markets["start_ts"] != start_ts])


@pytest.mark.parametrize("make_unusable", [
    lambda cache_dir: _set_market(cache_dir, WIN_T0, outcome=-1),
    lambda cache_dir: set_fee_unknown(cache_dir, WIN_T0),
], ids=["unresolved", "fee_unknown"])  # fmt: skip
def test_a_signal_on_an_unresolved_or_fee_unknown_window_still_counts_as_a_touch(
    tmp_path, settings, make_unusable
):
    s = dataclasses.replace(settings, fill="next_quote")
    make_unusable(tmp_path)

    result = run_backtest(s, tmp_path)

    bets = result.bets.set_index("start_ts")
    assert WIN_T0 not in bets.index
    assert not bets.loc[NO_PRICE_T0, "first_touch"]
    assert result.counts["signals"] == 2  # the dropped window is not a signal of the counts


def test_first_touch_is_true_again_after_more_than_three_windows(tmp_path, settings):
    _drop_market(tmp_path, NO_PRICE_T0)
    _set_market(tmp_path, START_TS + UNRESOLVED_OFFSET, outcome=1)
    s = dataclasses.replace(settings, fill="last_quote")

    bets = run_backtest(s, tmp_path).bets.set_index("start_ts")

    later = START_TS + UNRESOLVED_OFFSET
    assert (later - WIN_T0) // 300 > TOUCH_WINDOWS
    assert bets.loc[WIN_T0, "mid"] == bets.loc[later, "mid"]
    assert bets.loc[WIN_T0, "dir"] == bets.loc[later, "dir"]
    assert bets.loc[later, "first_touch"]


@pytest.mark.parametrize(
    ("gap_windows", "first"), [(1, False), (TOUCH_WINDOWS - 1, False), (TOUCH_WINDOWS, True)]
)
def test_record_touch_is_open_at_the_edge_of_the_touch_span(gap_windows, first):
    decision = backtest._Decision(1, ["5m"], "signal", mid=4131.0)
    touches = defaultdict(list)
    span_s = TOUCH_WINDOWS * 300
    backtest._record_touch(touches, decision, 1000, span_s)

    result = backtest._record_touch(touches, decision, 1000 + gap_windows * 300, span_s)

    assert result is first


@pytest.fixture
def clipped_warmup(monkeypatch):
    # A trend or volatility gate asks for days of warm-up; the synthetic cache holds one
    # month, so the loads start no earlier than it does.
    real = backtest.load_1m

    def load(symbol, start_ts, end_ts, cache_dir):
        return real(symbol, max(start_ts, MONTH_START_TS), end_ts, cache_dir)

    monkeypatch.setattr(backtest, "load_1m", load)


@pytest.mark.parametrize(
    ("gates", "expected"),
    [
        ({"min_strength": 2.0}, dict(bets=2, gated=1)),  # LOSS is 7/9, NO_PRICE 7/3
        ({"min_strength": 3.0}, dict(bets=1, gated=2)),  # only WIN, 28/9
        ({"min_strength": 5.0}, dict(gated=3)),
        ({"min_strength": STRENGTH_LOSS}, dict(bets=3)),  # at the bar passes
        ({"first_touch_only": True}, dict(bets=2, gated=1)),  # NO_PRICE repeats WIN's level
        ({"vol_filter": "low"}, dict(gated=3)),  # too little history: unknown
        ({"vol_filter": "high"}, dict(gated=3)),
        ({"trend_filter": "with"}, dict(gated=3)),  # too little history: flat
        ({"trend_filter": "against"}, dict(gated=3)),
        ({"min_strength": 2.0, "first_touch_only": True}, dict(bets=1, gated=2)),
    ],
)
def test_gates_count_what_they_drop_after_the_filters_and_before_the_price(
    tmp_path, settings, clipped_warmup, gates, expected
):
    s = dataclasses.replace(settings, fill="next_quote", **gates)

    result = run_backtest(s, tmp_path)

    assert result.counts == counts_of(windows=4, signals=3, unresolved=1, **expected)
    counts = result.counts
    assert counts["signals"] == sum(counts[outcome] for outcome in SIGNAL_OUTCOMES)
    assert sum(counts[outcome] for outcome in OUTCOMES) == counts["windows"]


def test_a_filtered_signal_is_counted_filtered_not_gated(tmp_path, settings, clipped_warmup):
    s = dataclasses.replace(settings, hours=frozenset(), vol_filter="low", min_strength=9.0)

    result = run_backtest(s, tmp_path)

    assert result.counts["filtered"] == 3
    assert result.counts["gated"] == 0


def test_min_strength_and_first_touch_only_pass_a_signal_without_a_mid(tmp_path, smt_settings):
    expected = run_backtest(smt_settings, tmp_path)
    s = dataclasses.replace(smt_settings, min_strength=100.0, first_touch_only=True)

    result = run_backtest(s, tmp_path)

    assert len(expected.bets) > 0
    assert result.counts["gated"] == 0
    pd.testing.assert_frame_equal(result.bets, expected.bets)


def test_gates_off_leave_the_bets_unchanged(tmp_path, settings):
    off = dataclasses.replace(
        settings, trend_filter="off", vol_filter="off", min_strength=0.0, first_touch_only=False
    )

    result = run_backtest(off, tmp_path)

    assert result.counts["gated"] == 0
    assert len(result.bets) == 2


def test_a_gate_gates_on_the_features_at_the_decision(
    tmp_path, settings, clipped_warmup, monkeypatch
):
    class FakeFeatures:
        def __init__(self, candles, duration):
            pass

        def htf_trend(self, decision_ts):
            return 1

        def vol_pct(self, decision_ts):
            return 0.1 if decision_ts < NO_PRICE_T0 else 0.5

    monkeypatch.setattr(backtest, "FeatureSource", FakeFeatures)
    s = dataclasses.replace(settings, fill="next_quote", trend_filter="with", vol_filter="low")

    result = run_backtest(s, tmp_path)

    # WIN is up, with the trend, low vol; NO_PRICE has mid vol; LOSS is down, against the trend
    assert result.counts == counts_of(windows=4, signals=3, unresolved=1, bets=1, gated=2)
    assert list(result.bets["start_ts"]) == [WIN_T0]


@pytest.mark.parametrize(
    "gates", [{}, {"min_strength": 1.0}, {"first_touch_only": True}], ids=str
)
def test_warmup_is_unchanged_without_a_trend_or_volatility_gate(
    tmp_path, settings, monkeypatch, gates
):
    calls = spy_on_load_1m(monkeypatch)
    s = dataclasses.replace(settings, **gates)

    run_backtest(s, tmp_path)

    assert calls == [("BTCUSDT", s.start_ts - 300 * 300, s.end_ts, tmp_path)]


@pytest.mark.parametrize(
    "gates", [{"trend_filter": "with"}, {"vol_filter": "mid"}], ids=str
)
def test_warmup_extends_to_the_features_with_a_trend_or_volatility_gate(
    tmp_path, settings, monkeypatch, gates
):
    calls = spy_on_load_1m(monkeypatch)
    s = dataclasses.replace(settings, **gates)

    run_backtest(s, tmp_path)

    assert calls == [("BTCUSDT", s.start_ts - features_warmup_s("5m"), s.end_ts, tmp_path)]
    assert features_warmup_s("5m") > 300 * 300


def test_the_longer_signal_warmup_wins_over_the_features(tmp_path, settings, monkeypatch):
    calls = spy_on_load_1m(monkeypatch)
    s = dataclasses.replace(settings, tfs=("1h",), trend_filter="with")

    run_backtest(s, tmp_path)

    assert calls[0][1] == s.start_ts - 300 * 3600


def test_features_are_built_once_per_run(tmp_path, settings, clipped_warmup, monkeypatch):
    built = []
    real = backtest.FeatureSource
    monkeypatch.setattr(
        backtest, "FeatureSource", lambda *args: built.append(args) or real(*args)
    )
    s = dataclasses.replace(settings, trend_filter="with", vol_filter="low")

    run_backtest(s, tmp_path)

    assert len(built) == 1


def test_a_bet_without_a_mid_has_nan_strength_and_is_a_first_touch(tmp_path, smt_settings):
    result = run_backtest(smt_settings, tmp_path)

    assert len(result.bets) > 0
    assert result.bets["strength"].isna().all()
    assert result.bets["first_touch"].all()


# --- signals B (SMT) and C (confluence) -------------------------------------------------


def test_mid_signal_results_unchanged(tmp_path):
    s = build_synthetic_cache(tmp_path, correlates=True)

    result = run_backtest(s, tmp_path)

    plan_1_columns = [column for column in BET_COLUMNS if column not in SMT_COLUMNS]
    golden = pd.DataFrame(
        {
            "slug": [slug_for(ASSET, DURATION, WIN_T0), slug_for(ASSET, DURATION, LOSS_T0)],
            "start_ts": [WIN_T0, LOSS_T0],
            "decision_ts": [WIN_T0, LOSS_T0],
            "minute": [0, 0],
            "dir": [1, -1],
            "tfs": ["5m", "5m"],
            "kind": ["RHRL", "RHRL"],
            "mid": [4131.0, 4212.0],
            "strength": [STRENGTH_WIN, STRENGTH_LOSS],
            "first_touch": [True, True],
            "entry": [ENTRY, ENTRY],
            "entry_delay_s": [-30, -20],
            "quote_ts": [WIN_T0 - 30, LOSS_T0 - 20],
            "fill": ["last_quote", "last_quote"],
            "fee_ps": [FEE_PS, FEE_PS],
            "fee_rate": [FEE_RATE, FEE_RATE],
            "fee_exponent": [FEE_EXPONENT, FEE_EXPONENT],
            "outcome": [1, 1],
            "won": [True, False],
            "pnl": [bet_result(10, ENTRY, FEE_PS, True), bet_result(10, ENTRY, FEE_PS, False)],
            "stake": [10.0, 10.0],
            "session": ["NY", "NY"],
            "hour": [9, 10],
            "weekday": [4, 4],
            "regime": ["single-price", "single-price"],
            "fee_regime": ["0.072^1.0", "0.072^1.0"],
            "holdout": [False, True],
        }
    ).astype({column: backtest.BET_DTYPES[column] for column in plan_1_columns})
    pd.testing.assert_frame_equal(result.bets[plan_1_columns], golden)
    assert result.counts == counts_of(windows=4, signals=3, bets=2, no_price=1, unresolved=1)
    bets = result.bets
    assert list(bets["signal"]) == ["mid", "mid"]
    assert list(bets["cycles"]) == list(bets["smt_cycle"]) == ["", ""]
    assert list(bets["overlap"]) == [False, False]
    assert bets[["smt_x1", "smt_y1", "smt_x2", "smt_y2"]].isna().all().all()


def test_mid_signal_ignores_the_correlates_and_the_smt_settings(tmp_path, settings):
    expected = run_backtest(settings, tmp_path)  # the cache has no correlates: none is loaded
    s = dataclasses.replace(
        settings,
        smt=SmtCfg(state="on_chart"),
        smt_tfs=("1m", "15m"),
        smt_rule="all",
        smt_rule_n=2,
        confluence_k=3,
    )

    result = run_backtest(s, tmp_path)

    pd.testing.assert_frame_equal(result.bets, expected.bets)
    assert result.counts == expected.counts


def test_new_bet_columns_have_their_dtypes(tmp_path, smt_settings):
    result = run_backtest(smt_settings, tmp_path)

    dtypes = result.bets.dtypes.astype(str).to_dict()
    assert dtypes["signal"] == dtypes["cycles"] == dtypes["smt_cycle"] == "object"
    assert dtypes["overlap"] == "bool"
    for column in ("smt_x1", "smt_y1", "smt_x2", "smt_y2"):
        assert dtypes[column] == "float64"


def test_smt_signal_bets_down_on_bear_smt(tmp_path, smt_settings):
    result = run_backtest(smt_settings, tmp_path)

    assert result.counts == counts_of(windows=4, signals=1, bets=1, no_signal=2, unresolved=1)
    bet = result.bets.iloc[0]
    assert (bet["start_ts"], bet["decision_ts"], bet["minute"]) == (LOSS_T0, LOSS_T0, 0)
    assert (bet["dir"], bet["signal"], bet["tfs"], bet["cycles"]) == (-1, "smt", "5m", "30M")
    assert bet["smt_cycle"] == "30M"
    assert bet["kind"] is None
    assert math.isnan(bet["mid"])
    assert (bet["smt_x1"], bet["smt_y1"], bet["smt_x2"], bet["smt_y2"]) == SMT_LINE
    assert not bet["overlap"]
    assert bet["entry"] == pytest.approx(ENTRY)  # Down: 1 - 0.505 + 0.01
    assert (bet["outcome"], bet["won"]) == (1, False)
    assert bet["pnl"] == pytest.approx(bet_result(10, ENTRY, FEE_PS, False))


def test_smt_without_the_diverging_correlate_does_not_bet(tmp_path, smt_settings):
    path = one_minute_path(tmp_path, "ETHUSDT")
    eth = pd.read_parquet(path)
    eth["high"] = eth["open"]  # drop ETH's higher high: no correlate diverges any more
    eth.to_parquet(path, index=False)

    result = run_backtest(smt_settings, tmp_path)

    assert result.counts == counts_of(windows=4, no_signal=3, unresolved=1)


@pytest.mark.parametrize(("tol_pct", "bet_t0s"), [(0.2, [LOSS_T0]), (0.5, [])])
def test_smt_tolerance_reaches_the_engine(tmp_path, smt_settings, tol_pct, bet_t0s):
    # ETH's 3300 is 0.30% under the 3310 it fails to take: a divergence only within 0.30%
    s = dataclasses.replace(smt_settings, smt=SmtCfg(cycles=SMT_CYCLES, tol_pct=tol_pct))

    result = run_backtest(s, tmp_path)

    assert list(result.bets["start_ts"]) == bet_t0s


def test_smt_bar_with_a_bull_and_a_bear_smt_counts_conflict(tmp_path, smt_settings):
    # ETH ranges wider in the 30M window before WIN's (14:00 to 14:30) and is flat after it,
    # so the chart's higher high and lower low on WIN's bar both diverge: bull and bear at once
    path = one_minute_path(tmp_path, "ETHUSDT")
    eth = pd.read_parquet(path)
    eth["high"] = eth["open"]
    eth.loc[eth["ts"] == START_TS - 600, ["high", "low"]] = [3310.0, 3290.0]
    eth.to_parquet(path, index=False)

    result = run_backtest(smt_settings, tmp_path)

    # WIN and NO_PRICE read the window with both SMTs forming; LOSS's window has neither
    assert result.counts == counts_of(windows=4, conflict=2, no_signal=1, unresolved=1)


def test_smt_bet_reads_cycles_and_line_from_its_largest_fired_timeframe(tmp_path, smt_settings):
    s = dataclasses.replace(smt_settings, smt_tfs=("5m", "1m"))

    result = run_backtest(s, tmp_path)

    bet = result.bets.iloc[0]  # 1m forms the same SMT, but its line ends on the 15:16 candle
    assert list(result.bets["start_ts"]) == [LOSS_T0]
    assert (bet["tfs"], bet["cycles"]) == ("1m+5m", "30M")
    assert (bet["smt_x1"], bet["smt_y1"], bet["smt_x2"], bet["smt_y2"]) == SMT_LINE


@pytest.mark.parametrize(
    ("overrides", "bet_t0s"),
    [
        ({"smt_rule": "atleast", "smt_rule_n": 2}, []),  # one SMT timeframe is never two
        ({"smt_rule": "atleast", "smt_rule_n": 2, "smt_tfs": ("1m", "5m")}, [LOSS_T0]),
        ({"rule": "atleast", "rule_n": 2}, [LOSS_T0]),  # A's rule is not B's
    ],
)
def test_smt_rule_combines_the_smt_timeframes(tmp_path, smt_settings, overrides, bet_t0s):
    s = dataclasses.replace(smt_settings, **overrides)

    result = run_backtest(s, tmp_path)

    assert list(result.bets["start_ts"]) == bet_t0s


@pytest.mark.parametrize(
    ("mid", "expected"),
    [
        # A: Up on WIN and NO_PRICE, Down on LOSS; B: Down on LOSS only
        (MidReactionCfg(), counts_of(windows=4, signals=1, bets=1, no_signal=2, unresolved=1)),
        # A never fires on an EQ band here, so B alone never bets
        (MidReactionCfg(kinds=frozenset({"EQ"})), counts_of(windows=4, no_signal=3, unresolved=1)),
        # A turned around: Up on LOSS, against B's Down
        (
            MidReactionCfg(direction="continuation"),
            counts_of(windows=4, no_signal=2, conflict=1, unresolved=1),
        ),
    ],
    ids=["agree", "b_alone", "opposite"],
)
def test_confluence_needs_both(tmp_path, smt_settings, mid, expected):
    s = dataclasses.replace(smt_settings, signal="confluence", mid=mid)

    result = run_backtest(s, tmp_path)

    assert result.counts == expected
    assert list(result.bets["start_ts"]) == ([LOSS_T0] if expected["bets"] else [])


def test_confluence_bet_carries_the_details_of_a_and_of_b(tmp_path, smt_settings):
    s = dataclasses.replace(smt_settings, signal="confluence")

    result = run_backtest(s, tmp_path)

    bet = result.bets.iloc[0]
    assert (bet["start_ts"], bet["dir"], bet["signal"]) == (LOSS_T0, -1, "confluence")
    assert bet["tfs"] == "A:5m|B:5m"
    assert (bet["kind"], bet["mid"]) == ("RHRL", 4212.0)
    assert bet["cycles"] == "30M"
    assert (bet["smt_x1"], bet["smt_y1"], bet["smt_x2"], bet["smt_y2"]) == SMT_LINE
    assert not bet["overlap"]


def test_confluence_bet_joins_the_timeframes_of_a_and_of_b(tmp_path, smt_settings):
    s = dataclasses.replace(
        smt_settings, signal="confluence", tfs=("5m", "1m"), smt_tfs=("1m", "5m")
    )

    result = run_backtest(s, tmp_path)

    assert list(result.bets["tfs"]) == ["A:5m|B:1m+5m"]  # A's 1m is silent on LOSS


def test_confluence_k_reads_b_from_an_earlier_window(tmp_path):
    random_walk_cache(tmp_path, WALK_START_TS, WALK_START_TS + 86400, correlates=True)
    s = walk_settings(signal="confluence", smt=SmtCfg(cycles=frozenset({"30M"})))
    same_window = run_backtest(s, tmp_path).bets

    wider = run_backtest(dataclasses.replace(s, confluence_k=2), tmp_path).bets

    kept = wider["start_ts"].isin(same_window["start_ts"])
    assert kept.sum() == len(same_window)
    shared = [column for column in BET_COLUMNS if column != "overlap"]  # more bets came before
    pd.testing.assert_frame_equal(
        wider.loc[kept, shared].reset_index(drop=True), same_window[shared]
    )
    added = wider[~kept]
    assert len(added) > 0
    # B agreed one or two windows back: its bar closed by t0 - 300, so the bar of its
    # extreme opened by t0 - 600
    assert (added["smt_x2"] <= added["start_ts"] - 2 * BAR_S).all()
    assert (added["cycles"] != "").all()
    assert added[["smt_x1", "smt_y1", "smt_x2", "smt_y2"]].notna().all().all()


# Overlap goes by the line's identity in every SMT state: a forming line also fires on the
# consecutive windows of its cycle window, a carried one on those after it, and only a new one
# can never repeat.
@pytest.mark.parametrize(
    ("state", "bet_offsets", "overlap"),
    [
        ("new", [0], [False]),
        # the line forms until its 30M window ends at 15:30
        ("forming", [0, 300, 600], [False, True, True]),
        # and is carried over, protected, after it
        ("carried", [900, 1200], [False, True]),
        ("on_chart", [0, 300, 600, 900, 1200], [False, True, True, True, True]),
    ],
)
def test_overlap_flags_repeat_bets_from_one_line_in_every_state(
    tmp_path, smt_settings, state, bet_offsets, overlap
):
    later = [LOSS_T0 + BAR_S * i for i in range(1, 5)]  # 15:25 to 15:40, past the 15:30 rollover
    extend_flat(tmp_path, until_ts=later[-1])
    add_priced_markets(tmp_path, *later)
    s = dataclasses.replace(
        smt_settings, smt=SmtCfg(cycles=SMT_CYCLES, state=state), end_ts=later[-1] + BAR_S
    )

    result = run_backtest(s, tmp_path)

    bets = result.bets
    assert list(bets["start_ts"] - LOSS_T0) == bet_offsets
    assert list(bets["overlap"]) == overlap
    assert result.counts["overlap"] == sum(overlap)
    assert set(zip(bets["smt_x1"], bets["smt_x2"])) == {(SMT_LINE[0], SMT_LINE[2])}  # one line
    # overlap is a subset of the bets, not an outcome
    assert sum(result.counts[outcome] for outcome in OUTCOMES) == result.counts["windows"]


def test_overlap_tells_the_lines_apart(tmp_path):
    random_walk_cache(tmp_path, WALK_START_TS, WALK_START_TS + 86400, correlates=True)
    s = walk_settings(signal="smt", smt=SmtCfg(cycles=frozenset({"30M"})))

    bets = run_backtest(s, tmp_path).bets

    # a line keeps the start (x1, y1) it was drawn from, so bets with different starts come
    # from different lines, and each line's first bet is not an overlap
    lines = bets[["tfs", "cycles", "smt_x1", "smt_y1"]].drop_duplicates()
    first_bets = int((~bets["overlap"]).sum())
    assert 1 < len(lines) <= first_bets < len(bets)


def test_smt_cycle_is_the_longest_fired_cycle(tmp_path):
    random_walk_cache(tmp_path, WALK_START_TS, WALK_START_TS + 86400, correlates=True)
    s = walk_settings(signal="smt", smt=SmtCfg(cycles=frozenset({"10M", "30M"})))

    bets = run_backtest(s, tmp_path).bets

    assert bets["cycles"].str.contains("+", regex=False).any()  # some bets fire on both
    assert (bets["smt_cycle"] == bets["cycles"].str.split("+").str[-1]).all()


def test_overlap_counts_only_the_lines_that_placed_a_bet(tmp_path, smt_settings):
    later = [LOSS_T0 + BAR_S * i for i in range(1, 3)]
    add_priced_markets(tmp_path, *later)
    prices = load_prices(tmp_path, ASSET, DURATION)
    unpriced = prices[prices["slug"] != slug_for(ASSET, DURATION, LOSS_T0)]
    save_prices(tmp_path, ASSET, DURATION, unpriced.reset_index(drop=True))
    s = dataclasses.replace(smt_settings, end_ts=later[-1] + BAR_S)

    result = run_backtest(s, tmp_path)

    assert result.counts["no_price"] == 1  # the line's first signal, on the LOSS window
    assert list(result.bets["start_ts"]) == later
    assert list(result.bets["overlap"]) == [False, True]


@pytest.mark.parametrize("where", [0.25, 0.75])
@pytest.mark.parametrize(
    "overrides",
    [
        {
            "signal": "smt",
            "smt": SmtCfg(cycles=frozenset({"30M", "SESS"})),
            "smt_tfs": ("5m", "15m"),
        },
        {"signal": "smt", "smt": SmtCfg(cycles=frozenset({"30M"}), state="on_chart")},
        {"signal": "confluence", "smt": SmtCfg(cycles=frozenset({"30M"})), "confluence_k": 2},
    ],
    ids=["smt_forming", "smt_on_chart", "confluence"],
)
def test_smt_lookahead_prefix_invariance(tmp_path, overrides, where):
    random_walk_cache(tmp_path, WALK_START_TS, WALK_START_TS + 86400, correlates=True)
    s = walk_settings(**overrides)
    before = run_backtest(s, tmp_path).bets
    assert len(before) >= 8
    t0 = int(before["start_ts"].iloc[int(len(before) * where)])

    truncate_candles(tmp_path, before_ts=t0)  # the chart and every correlate
    after = run_backtest(s, tmp_path).bets

    # windows after t0 now read missing or partial bars (a 15m bar cut at t0 still closes
    # after it), so only the decisions up to t0 must stand
    assert (after["start_ts"] > t0).sum() < (before["start_ts"] > t0).sum()
    pd.testing.assert_frame_equal(
        decisions(after, t0, SMT_DECISION_FIELDS), decisions(before, t0, SMT_DECISION_FIELDS)
    )


class ScriptedSmtSource:
    # Fires at minute 1 of the windows its script names, {t0: (dir, cycles, line id)}, with a
    # line of that id; silent at every other minute.
    def __init__(self, tf, script):
        self.tf = tf
        self._script = script

    def at(self, decision_ts):
        fired = self._script.get(decision_ts - 60)
        if fired is None:
            return TfReading(0, {"cycles": "", "line": None})
        direction, cycles, line_id = fired
        line = SmtLine(line_id, line_id - 600, 4100.0, line_id, 4200.0)
        return TfReading(direction, {"cycles": cycles, "line": line})


LINE_ID = START_TS + 300  # one id for every line below, so only the rest of the key differs
WINDOWS_PRICED_AT_MINUTE_1 = (WIN_T0, START_TS + NO_PRICE_OFFSET, LOSS_T0)


# The line key is B's largest fired timeframe, the longest fired cycle, the line's id and the
# bet's direction: in each case the second bet differs from the first in one part only, so
# it is a new line, and the third repeats the first.
@pytest.mark.parametrize(
    ("smt_tfs", "fired", "tfs"),
    [
        (
            ("1m", "5m"),
            [("5m", -1, "30M"), ("1m", -1, "30M"), ("5m", -1, "30M")],
            ["5m", "1m", "5m"],
        ),
        (("5m",), [("5m", -1, "10M+30M"), ("5m", -1, "10M"), ("5m", -1, "30M")], ["5m"] * 3),
        (("5m",), [("5m", -1, "30M"), ("5m", 1, "30M"), ("5m", -1, "30M")], ["5m"] * 3),
    ],
    ids=["timeframe", "longest_fired_cycle", "direction"],
)
def test_overlap_key_tells_lines_of_one_id_apart(tmp_path, monkeypatch, smt_tfs, fired, tfs):
    scripts = {tf: {} for tf in smt_tfs}
    for t0, (tf, direction, cycles) in zip(WINDOWS_PRICED_AT_MINUTE_1, fired, strict=True):
        scripts[tf][t0] = (direction, cycles, LINE_ID)
    monkeypatch.setattr(
        backtest,
        "smt_sources",
        lambda s, candles, correlates: [ScriptedSmtSource(tf, scripts[tf]) for tf in s.smt_tfs],
    )
    s = dataclasses.replace(
        build_synthetic_cache(tmp_path, intrabar=True, correlates=True),
        signal="smt",
        smt_tfs=smt_tfs,
    )

    result = run_backtest(s, tmp_path)

    bets = result.bets
    assert list(bets["start_ts"]) == list(WINDOWS_PRICED_AT_MINUTE_1)
    assert list(bets["tfs"]) == tfs
    assert list(bets["overlap"]) == [False, False, True]
    assert result.counts["overlap"] == 1


@pytest.mark.parametrize("signal", ["smt", "confluence"])
@pytest.mark.parametrize("asset", ["btc", "eth", "sol"])
def test_smt_loads_the_chart_and_the_assets_correlates(
    tmp_path, settings, monkeypatch, asset, signal
):
    save_markets(tmp_path, asset, DURATION, markets_frame([synthetic_market(WIN_T0, 1)]))
    calls = spy_on_load_1m(monkeypatch)
    s = dataclasses.replace(settings, asset=asset, signal=signal, smt=SmtCfg(cycles=SMT_CYCLES))

    run_backtest(s, tmp_path)

    assert [call[0] for call in calls] == [backtest.SYMBOLS[asset], *CORRELATES[asset]]


@pytest.mark.parametrize(
    ("overrides", "warmup_s"),
    [
        ({"smt": SmtCfg(cycles=frozenset({"30M"}))}, 300 * 300),  # 2 * 1800 + 86400 = 90000
        ({"smt": SmtCfg(cycles=frozenset({"10M"}))}, 300 * 300),  # 87600, under 300 5m bars
        ({"smt": SmtCfg(cycles=frozenset({"10M", "D"}))}, 3 * 86400),
        ({"smt": SmtCfg()}, 2 * 604800 + 86400),  # the default cycles go up to W
        ({"smt": SmtCfg(cycles=frozenset())}, 300 * 300),
        ({"smt": SmtCfg(cycles=frozenset({"10M"})), "smt_tfs": ("5m", "1h")}, 300 * 3600),
        # smt does not read A's timeframes, confluence does
        ({"smt": SmtCfg(cycles=frozenset({"10M"})), "tfs": ("1h",)}, 300 * 300),
        (
            {"smt": SmtCfg(cycles=frozenset({"10M"})), "tfs": ("1h",), "signal": "confluence"},
            300 * 3600,
        ),
    ],
)
def test_smt_candles_are_loaded_with_the_longer_of_the_bar_and_the_cycle_warmup(
    tmp_path, settings, monkeypatch, overrides, warmup_s
):
    calls = spy_on_load_1m(monkeypatch)
    s = dataclasses.replace(settings, **{"signal": "smt", **overrides})

    run_backtest(s, tmp_path)

    symbols = (SYMBOL, *CORRELATE_SYMBOLS)
    assert calls == [(symbol, s.start_ts - warmup_s, s.end_ts, tmp_path) for symbol in symbols]


def spy_on_load_1m(monkeypatch):
    calls = []

    def fake_load_1m(symbol, start_ts, end_ts, cache_dir):
        calls.append((symbol, start_ts, end_ts, cache_dir))
        return pd.DataFrame(
            {
                "ts": pd.Series(dtype="int64"),
                **{
                    name: pd.Series(dtype="float64")
                    for name in ("open", "high", "low", "close", "volume")
                },
            }
        )

    monkeypatch.setattr(backtest, "load_1m", fake_load_1m)
    return calls


def test_baseline_up_bets_up_on_every_resolved_window_with_a_price(tmp_path, settings):
    s = dataclasses.replace(settings, signal="baseline", baseline="up")

    result = run_backtest(s, tmp_path)

    bets = result.bets
    assert bets["start_ts"].tolist() == [WIN_T0, LOSS_T0]
    assert bets["won"].tolist() == (bets["outcome"] == 1).tolist()
    assert (bets["dir"] == 1).all()
    assert (bets["tfs"] == "baseline:up").all()
    assert (bets["signal"] == "baseline").all()
    assert bets["kind"].isna().all()
    assert bets["mid"].isna().all()
    assert (bets["cycles"].fillna("") == "").all()
    assert bets[["smt_x1", "smt_y1", "smt_x2", "smt_y2"]].isna().all().all()


@pytest.mark.parametrize(("kind", "dir_"), [("up", 1), ("down", -1)])
def test_baseline_outcome_counts_sum_to_the_signals(tmp_path, settings, kind, dir_):
    s = dataclasses.replace(settings, signal="baseline", baseline=kind)

    result = run_backtest(s, tmp_path)

    counts = result.counts
    assert counts == counts_of(windows=4, signals=3, bets=2, no_price=1, unresolved=1)
    assert counts["signals"] == sum(counts[outcome] for outcome in SIGNAL_OUTCOMES)
    assert sum(counts[outcome] for outcome in OUTCOMES) == counts["windows"]
    assert (result.bets["dir"] == dir_).all()


@pytest.mark.parametrize("kind", ["momentum", "mean_reversion", "drift"])
def test_baseline_without_candles_counts_no_data(tmp_path, settings, kind):
    s = dataclasses.replace(settings, signal="baseline", baseline=kind)
    path = one_minute_path(tmp_path)
    candles = pd.read_parquet(path)
    candles[candles["ts"] < 0].to_parquet(path, index=False)

    counts = run_backtest(s, tmp_path).counts

    assert counts == counts_of(windows=4, no_data=3, unresolved=1)
    assert counts["signals"] == 0


# --- the trend and volatility gates against the diagnostics' features ---------------------------

# The gated run loads the features' warm-up (7 days of 5m bars) before start_ts, more than the
# finder cache's 26 h: starting 3 days in keeps that load inside the cached month.
FINDER_GATE_START_TS = finder_cache.START_TS + 3 * 86_400


@pytest.fixture(scope="module")
def finder_mid(tmp_path_factory):
    cache = tmp_path_factory.mktemp("finder_gates")
    finder_cache.build_finder_cache(cache)
    s = BacktestSettings(
        asset=finder_cache.ASSET,
        duration=finder_cache.DURATION,
        start_ts=FINDER_GATE_START_TS,
        end_ts=finder_cache.END_TS,
        signal="mid",
    )
    ungated = run_backtest(s, cache)
    return s, cache, ungated, add_features(ungated.bets, s, cache)


@pytest.mark.parametrize(
    ("gate", "column", "value"),
    [("trend_filter", "trend_rel", "with"), ("vol_filter", "vol_bucket", "high")],
)
def test_real_features_gate_exactly_the_bets_the_diagnostics_label_otherwise(
    finder_mid, gate, column, value
):
    s, cache, ungated, featured = finder_mid

    gated = run_backtest(dataclasses.replace(s, **{gate: value}), cache)

    keep = featured[column] == value
    assert 0 < keep.sum() < len(featured), "the gate must pass some bets and stop others"
    assert gated.bets["slug"].tolist() == featured.loc[keep, "slug"].tolist()
    assert gated.bets.equals(ungated.bets[keep.to_numpy()].reset_index(drop=True))
    assert gated.counts["gated"] == (~keep).sum()
    assert gated.counts["bets"] == keep.sum()
    assert gated.counts["bets"] + gated.counts["gated"] == ungated.counts["bets"]
    assert gated.counts["signals"] == ungated.counts["signals"]
    assert sum(gated.counts[outcome] for outcome in OUTCOMES) == gated.counts["windows"]
