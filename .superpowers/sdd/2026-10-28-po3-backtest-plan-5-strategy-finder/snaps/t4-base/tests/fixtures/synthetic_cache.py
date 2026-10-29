"""A tiny deterministic cache for backtest tests: 1m candles, four markets, prices and trades.

Every 5m bar is flat at 4150 except four crafted ones, each read by one market at its open.
With po3=81 the grid is D=81 from dr_low=4131 (RHRL 4131, FCL 4158, EQ 4171.5, FCL 4185,
RHRL 4212), so the crafted bars react as follows (reversal, beyond-mid close):

    bar before the WIN window        5m: +1 on RHRL 4131    1m (last candle): +1 on FCL 4158
    bar before the NO_PRICE window   5m: +1 on RHRL 4131    1m (last candle): -1 on FCL 4158
    bar before the UNRESOLVED window 5m: +1 on RHRL 4131    1m: silent
    bar before the LOSS window       5m: -1 on RHRL 4212    1m: silent

The month is a complete past one (2025-01), so load_1m reads the cached monthly parquet and
never touches the network. The range keeps the warm-up of a 5m-only run (300 bars) inside it.

With intrabar=True the same four markets are kept but each crafted bar moves one bar later,
into the window that read it, so it is that window's own forming bar. Both 5m and 1m then
first fire at minute 2 (SIGNAL_MINUTE), each with the 5m reaction listed above (the 1m one
on its second candle), and the quotes sit inside the windows, around the end of minute 2.

With correlates=True the asset's three correlates (ETH, SOL, ADA) get 1m candles too, over
the same minutes. Each is flat at its level, except one ETH candle in the 30M cycle window
[14:30, 15:00Z) whose high is 10 above it. On the 30M cycle on 5m, the chart's high of that
window, 4162, beats the one before (4150) and so does ETH's: no divergence. In the next
window [15:00, 15:30Z) the bar before the LOSS window takes the chart's previous high with
4213 while ETH stays below its 3310: a bear SMT, new on that bar, forming until the window
ends and on chart (protected) after it. No other 30M SMT forms. The correlates are the same
in the intrabar layout, where the bear SMT moves with the crafted bars to the LOSS window's
own forming bar.

The returned settings price with fill="last_quote" (the last quote at or before the
decision), the pricing the tests' expected numbers were first written for; the quotes after
each decision give fill="next_quote" numbers of its own (see _PRICE_POINTS). With
trades=True the WIN, LOSS and NO_PRICE markets also get taker trades (_TRADES), timed from
each decision, and are marked synced, so fill="trades" prices WIN and LOSS and finds too
little volume on NO_PRICE.
"""

import dataclasses
from pathlib import Path

import pandas as pd

from po3bt.data.polymarket import Market, slug_for
from po3bt.data.store import (
    markets_frame,
    prices_frame,
    save_markets,
    save_prices,
    save_trade_slugs,
    save_trades,
    trades_frame,
)
from po3bt.indicator.smt import CORRELATES
from po3bt.settings import BacktestSettings
from po3bt.signals.mid_reaction import MidReactionCfg
from po3bt.signals.smt_signal import SmtCfg

ASSET = "btc"
DURATION = "5m"
SYMBOL = "BTCUSDT"
CORRELATE_SYMBOLS = CORRELATES[ASSET]  # ("ETHUSDT", "SOLUSDT", "ADAUSDT")
CORRELATE_LEVELS = (3300.0, 200.0, 1.0)

MONTH = "2025-01"
MONTH_START_TS = 1735689600  # 2025-01-01 00:00Z
MONTH_END_TS = 1738368000  # 2025-02-01 00:00Z
START_TS = 1735914600  # 2025-01-03 14:30Z, 09:30 in New York on a Friday

MINUTE_S = 60
BAR_S = 300
SPAN_S = 3600
WARMUP_S = 3600  # 1m candles exist from this long before the range starts
MAX_WARMUP_S = 300 * BAR_S  # what a 5m-only backtest loads before start_ts

WIN_OFFSET = 900
NO_PRICE_OFFSET = 1500
UNRESOLVED_OFFSET = 2100
LOSS_OFFSET = 3000

FEE_RATE = 0.072
FEE_EXPONENT = 1.0

SIGNAL_MINUTE = 2  # with intrabar=True, the minute at which every crafted bar first fires

# With correlates=True: the cycle the returned settings read (its warm-up fits in the month),
# ETH's one higher high, and the bear SMT line (x1, y1, x2, y2) the LOSS window reads.
SMT_CYCLES = frozenset({"30M"})
ETH_BUMP_OFFSET = 600
ETH_BUMP = 10.0
SMT_LINE = (START_TS + 600, 4162.0, START_TS + LOSS_OFFSET - BAR_S, 4213.0)

FLAT_CANDLE = (4150.0, 4150.0, 4150.0, 4150.0)
_UP_CANDLES = [
    (4160.0, 4162.0, 4155.0, 4158.0),
    (4158.0, 4159.0, 4130.0, 4135.0),
    (4135.0, 4140.0, 4134.0, 4138.0),
    (4138.0, 4145.0, 4136.0, 4150.0),
]
_BAR_CANDLES = {
    "up_and_1m_up": [*_UP_CANDLES, (4160.0, 4160.0, 4157.0, 4159.0)],
    "up_and_1m_down": [*_UP_CANDLES, (4150.0, 4159.0, 4149.0, 4152.0)],
    "up": [*_UP_CANDLES, FLAT_CANDLE],
    "down": [
        (4200.0, 4201.0, 4198.0, 4199.0),
        (4199.0, 4213.0, 4199.0, 4205.0),
        (4205.0, 4206.0, 4203.0, 4204.0),
        (4204.0, 4205.0, 4203.0, 4205.0),
        (4205.0, 4205.0, 4205.0, 4205.0),
    ],
}
_BAR_KIND_BY_OFFSET = {
    WIN_OFFSET - BAR_S: "up_and_1m_up",
    NO_PRICE_OFFSET - BAR_S: "up_and_1m_down",
    UNRESOLVED_OFFSET - BAR_S: "up",
    LOSS_OFFSET - BAR_S: "down",
}


def one_minute_path(cache_dir: Path, symbol: str = SYMBOL) -> Path:
    return cache_dir / "binance" / symbol / f"{MONTH}.parquet"


def synthetic_market(start_ts: int, outcome: int) -> Market:
    return Market(
        slug=slug_for(ASSET, DURATION, start_ts),
        condition_id=f"0x{start_ts}",
        up_token=f"token-{start_ts}",
        start_ts=start_ts,
        end_ts=start_ts + BAR_S,
        outcome=outcome,
        price_to_beat=4150.0,
        final_price=None if outcome < 0 else 4160.0,
        fee_rate=FEE_RATE,
        fee_exponent=FEE_EXPONENT,
        fees_enabled=True,
        fee_known=True,
    )


def build_synthetic_cache(
    cache_dir: Path,
    start_ts: int = START_TS,
    intrabar: bool = False,
    correlates: bool = False,
    trades: bool = False,
    smt_minute_trades: bool = False,
) -> BacktestSettings:
    """Write the cache under cache_dir and return the settings that cover it.

    The settings price with fill="last_quote". With the defaults the backtest then finds
    exactly two bets (a winning Up and a losing Down, both at entry 0.505 on quotes 30 s and
    20 s before the decision, entry_delay_s -30 and -20), one signal without a price in the
    last 120 s and one unresolved market. With fill="next_quote" it bets all three signals:
    WIN Up, NO_PRICE Up and LOSS Down at 0.91, 0.51 and 0.91, on the points 30 s, 10 s and
    20 s after the decision. start_ts must be a multiple of 5 minutes.

    intrabar=True writes the intrabar layout instead and returns intrabar settings. The
    backtest then bets the same two windows at minute 2: the Up at 0.56 on a 30 s old quote
    and the Down at 0.61 on a 100 s old one. With fill="next_quote" the Up fills at 0.91 on
    the point 30 s after the decision and the Down at 0.91 on the one 10 s after it, and
    NO_PRICE is bet too, Up at 0.51 on its point 10 s after the decision.

    correlates=True also writes the correlates' candles, and the returned settings read only
    the 30M SMT cycle (SMT_CYCLES). Their signal is still "mid"; with signal "smt" the
    backtest bets Down on the LOSS window only, at entry 0.505, on the line SMT_LINE.

    trades=True also writes the trades of _TRADES and marks WIN, LOSS and NO_PRICE synced.
    With fill="trades" (and the default 2 s latency, 10 s window and $10 stake) WIN fills at
    10 / (10 + 4 / 0.62) on the trade 5 s after its decision and LOSS at 0.30 on the one 4 s
    after it, while NO_PRICE's $2 of Up buys fall short of the stake: no_fill.

    smt_minute_trades=True (with trades and intrabar) adds a Down buy at 0.30 to the LOSS
    window 4 s after the end of minute 1, where the intrabar SMT decides, so that
    fill="trades" fills the smt bet too. The other trades are unchanged.
    """
    if start_ts % BAR_S:
        raise ValueError(f"start_ts must be a multiple of {BAR_S}, got {start_ts}")
    if not (MONTH_START_TS <= start_ts - MAX_WARMUP_S and start_ts + SPAN_S <= MONTH_END_TS):
        raise ValueError(f"start_ts must leave the warm-up and the range inside {MONTH}")

    path = one_minute_path(cache_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    _one_minute_frame(start_ts, intrabar).to_parquet(path, index=False)
    if correlates:
        for symbol, level in zip(CORRELATE_SYMBOLS, CORRELATE_LEVELS, strict=True):
            path = one_minute_path(cache_dir, symbol)
            path.parent.mkdir(parents=True, exist_ok=True)
            bump = ETH_BUMP if symbol == "ETHUSDT" else 0.0
            _correlate_frame(start_ts, level, bump).to_parquet(path, index=False)

    markets = [
        synthetic_market(start_ts + WIN_OFFSET, outcome=1),
        synthetic_market(start_ts + NO_PRICE_OFFSET, outcome=0),
        synthetic_market(start_ts + UNRESOLVED_OFFSET, outcome=-1),
        synthetic_market(start_ts + LOSS_OFFSET, outcome=1),
    ]
    save_markets(cache_dir, ASSET, DURATION, markets_frame(markets))
    price_points = _INTRABAR_PRICE_POINTS if intrabar else _PRICE_POINTS
    save_prices(cache_dir, ASSET, DURATION, prices_frame(_price_rows(start_ts, price_points)))
    if trades:
        decision_s = SIGNAL_MINUTE * MINUTE_S if intrabar else 0
        rows = _trade_rows(start_ts, decision_s)
        if smt_minute_trades and intrabar:
            slug = slug_for(ASSET, DURATION, start_ts + LOSS_OFFSET)
            rows.append((slug, start_ts + LOSS_OFFSET + MINUTE_S + 4, 0, "BUY", 0.30, 100.0))
        save_trades(cache_dir, ASSET, DURATION, trades_frame(rows))
        synced = {slug_for(ASSET, DURATION, start_ts + offset) for offset, _ in _TRADES}
        save_trade_slugs(cache_dir, ASSET, DURATION, synced)

    settings = BacktestSettings(
        asset=ASSET,
        duration=DURATION,
        start_ts=start_ts,
        end_ts=start_ts + SPAN_S,
        tfs=("5m",),
        mid=MidReactionCfg(),
        po3=81,
        fill="last_quote",
    )
    if correlates:
        settings = dataclasses.replace(settings, smt=SmtCfg(cycles=SMT_CYCLES))
    return dataclasses.replace(settings, mode="intrabar") if intrabar else settings


def _one_minute_frame(start_ts: int, intrabar: bool) -> pd.DataFrame:
    shift = BAR_S if intrabar else 0
    kinds = {offset + shift: kind for offset, kind in _BAR_KIND_BY_OFFSET.items()}
    rows = []
    for ts in range(start_ts - WARMUP_S, start_ts + SPAN_S, MINUTE_S):
        bar_offset = (ts - start_ts) // BAR_S * BAR_S
        kind = kinds.get(bar_offset)
        candle = FLAT_CANDLE
        if kind is not None:
            candle = _BAR_CANDLES[kind][(ts - start_ts) % BAR_S // MINUTE_S]
        rows.append((ts, *candle, 1.0))
    return pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])


def _correlate_frame(start_ts: int, level: float, bump: float) -> pd.DataFrame:
    rows = []
    for ts in range(start_ts - WARMUP_S, start_ts + SPAN_S, MINUTE_S):
        high = level + bump if ts == start_ts + ETH_BUMP_OFFSET else level
        rows.append((ts, level, high, level, level, 1.0))
    return pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])


# Up prices around each open, as (seconds from the open, p_up). fill="last_quote" never uses
# the points after the open, and fill="next_quote" uses only those.
_PRICE_POINTS = (
    # last_quote uses the point 30 s before the open: Up at 0.495 + 0.01 premium = 0.505;
    # next_quote the one 30 s after it: Up at 0.90 + 0.01 = 0.91
    (WIN_OFFSET, [(-90, 0.45), (-30, 0.495), (30, 0.90)]),
    # last_quote: the point 20 s before the open, Down at 1 - 0.505 + 0.01 = 0.505;
    # next_quote: the one 20 s after it, Down at 1 - 0.10 + 0.01 = 0.91
    (LOSS_OFFSET, [(-20, 0.505), (20, 0.10)]),
    # the only point before the open is older than the 120 s staleness limit; next_quote
    # buys Up at 0.50 + 0.01 = 0.51 on the point 10 s after the open
    (NO_PRICE_OFFSET, [(-200, 0.50), (10, 0.50)]),
    (UNRESOLVED_OFFSET, [(-20, 0.50)]),
)
# The same windows decided at the end of minute 2 (120 s after the open), with the same use
# of the points before and after it.
_INTRABAR_PRICE_POINTS = (
    # last_quote uses the point 30 s before the decision: Up at 0.55 + 0.01 premium = 0.56;
    # next_quote the one 30 s after it: Up at 0.90 + 0.01 = 0.91
    (WIN_OFFSET, [(-30, 0.495), (90, 0.55), (150, 0.90)]),
    # last_quote: the point 100 s before the decision, Down at 1 - 0.40 + 0.01 = 0.61;
    # next_quote: the one 10 s after it, Down at 1 - 0.10 + 0.01 = 0.91
    (LOSS_OFFSET, [(-20, 0.505), (20, 0.40), (130, 0.10)]),
    # the last point before the decision is 130 s old, over the 120 s staleness limit;
    # next_quote buys Up at 0.50 + 0.01 = 0.51 on the one 10 s after it
    (NO_PRICE_OFFSET, [(-10, 0.50), (130, 0.50)]),
    (UNRESOLVED_OFFSET, [(60, 0.50)]),
)
# Taker trades as (seconds from the decision, outcome 1 Up / 0 Down, side, price, size), the
# decision being the open after close and the end of minute 2 intrabar. With the default 2 s
# latency and 10 s window, fill="trades" walks the buys of the bet's outcome from +2 s to
# +12 s until the $10 stake is spent.
_TRADES = (
    # WIN bets Up: 10 shares at 0.60 ($6), then $4 of the 0.62 ones, 4 / 0.62 shares; the buy
    # at +1 s comes before the latency, the one at -5 s before the decision, and the Down buy
    # and the Up sell are not the bet's
    (
        WIN_OFFSET,
        [
            (1, 1, "BUY", 0.40, 100.0),
            (3, 1, "BUY", 0.60, 10.0),
            (4, 0, "BUY", 0.45, 100.0),
            (4, 1, "SELL", 0.58, 100.0),
            (5, 1, "BUY", 0.62, 20.0),
            (-5, 1, "BUY", 0.10, 1000.0),
        ],
    ),
    # LOSS bets Down: $30 of Down buys at 0.30 cover the stake at once
    (LOSS_OFFSET, [(4, 0, "BUY", 0.30, 100.0)]),
    # NO_PRICE bets Up: $2 of Up buys, too little for the stake
    (NO_PRICE_OFFSET, [(3, 1, "BUY", 0.50, 4.0), (3, 0, "BUY", 0.50, 4.0)]),
)


def _price_rows(
    start_ts: int, price_points: tuple[tuple[int, list[tuple[int, float]]], ...]
) -> list[tuple[str, int, float]]:
    rows = []
    for offset, points in price_points:
        t0 = start_ts + offset
        slug = slug_for(ASSET, DURATION, t0)
        rows.extend((slug, t0 + delta, p_up) for delta, p_up in points)
    return rows


def _trade_rows(
    start_ts: int, decision_s: int
) -> list[tuple[str, int, int, str, float, float]]:
    # each window's trades, timed from its decision decision_s after the open
    rows = []
    for offset, trades in _TRADES:
        t0 = start_ts + offset
        slug = slug_for(ASSET, DURATION, t0)
        rows.extend((slug, t0 + decision_s + delta, *trade) for delta, *trade in trades)
    return rows
