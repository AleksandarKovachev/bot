import math
from collections import defaultdict
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypeVar

import pandas as pd

from po3bt.data.bars import TF_SECONDS, resample
from po3bt.data.binance import load_1m
from po3bt.data.polymarket import WINDOW_S, slug_for, window_starts
from po3bt.data.store import (
    TRADE_COLUMNS,
    load_markets,
    load_prices,
    load_trade_slugs,
    load_trades,
)
from po3bt.indicator.cycles import CYCLE_SPAN_S
from po3bt.indicator.smt import CORRELATES, smt_series
from po3bt.settings import BacktestSettings
from po3bt.signals.baseline import baseline_dir
from po3bt.signals.combine import decide_arrays, prepare
from po3bt.signals.confluence import confluence_decide
from po3bt.signals.intrabar import TfReading
from po3bt.signals.mid_reaction import mid_reaction_series
from po3bt.signals.smt_signal import smt_signal_series
from po3bt.sim.fees import (
    Fill,
    bet_result,
    fee_per_share,
    last_quote_fill,
    next_quote_fill,
    trades_fill,
)
from po3bt.sim.forming import MINUTE_SECS
from po3bt.sim.intrabar import (
    first_confluence,
    first_signal,
    max_minute_for,
    mid_reaction_sources,
    smt_sources,
)
from po3bt.sim.memo import SeriesMemo
from po3bt.stats.features import (
    TOUCH_WINDOWS,
    FeatureSource,
    trend_rel,
    vol_bucket,
    warmup_s,
)
from po3bt.timeutil import ny_hour, ny_weekday, regime_of, session_of

T = TypeVar("T")

SYMBOLS = {
    "btc": "BTCUSDT",
    "eth": "ETHUSDT",
    "sol": "SOLUSDT",
    "xrp": "XRPUSDT",
    "doge": "DOGEUSDT",
}
WARMUP_BARS = 300  # bars of the longest timeframe loaded before start_ts so the ATR has settled
DAY_S = 86400

COUNT_KEYS = (
    "expected", "missing", "windows", "signals", "bets", "no_signal", "conflict", "no_data",
    "no_price", "no_fill", "no_trades", "above_cap", "unresolved", "fee_unknown", "filtered",
    "gated", "overlap",
)  # fmt: skip
NOT_A_SIGNAL = {"none": "no_signal", "conflict": "conflict", "no_data": "no_data"}

BET_DTYPES = {
    "slug": "object", "start_ts": "int64", "decision_ts": "int64", "minute": "int64",
    "dir": "int64", "signal": "object", "tfs": "object", "kind": "object", "mid": "float64",
    "strength": "float64", "first_touch": "bool", "cycles": "object", "smt_cycle": "object",
    "overlap": "bool", "smt_x1": "float64", "smt_y1": "float64", "smt_x2": "float64",
    "smt_y2": "float64", "entry": "float64", "entry_delay_s": "int64", "quote_ts": "int64",
    "fill": "object", "fee_ps": "float64", "fee_rate": "float64", "fee_exponent": "float64",
    "outcome": "int64", "won": "bool", "pnl": "float64", "stake": "float64",
    "session": "object", "hour": "int64", "weekday": "int64", "regime": "object",
    "fee_regime": "object", "holdout": "bool",
}  # fmt: skip

QUOTE_CAP = 0.99  # the most a quote fill pays per share; s.price_cap then skips a bet above it
MAX_QUOTE_AGE_S = 120  # last_quote: the oldest quote before the decision it still takes

# The signals that read B, the SMT of the chart against its correlates.
_SMT_SIGNALS = frozenset({"smt", "confluence"})
# The frame columns a bet reads off the bar of A's largest fired timeframe, and of B's.
_MID_DETAIL = ("kind", "mid", "strength")
_SMT_DETAIL = ("cycles", "line_id", "x1", "y1", "x2", "y2")


@dataclass(frozen=True)
class BacktestResult:
    bets: pd.DataFrame
    counts: dict[str, int]


@dataclass(frozen=True)
class _SmtBar:
    # The bar of B's largest fired timeframe behind a bet: its fired cycles ("+"-joined in
    # cycle order) and the line of the longest of them, (x1, y1, x2, y2) with x the open ts
    # of a bar; line_id is -1 when there is no line.
    tf: str
    cycles: str
    line_id: int
    line: tuple[float, float, float, float]

    @property
    def cycle(self) -> str:
        # the longest fired cycle, whose line is drawn; "" without B
        return self.cycles.split("+")[-1]


_NO_SMT = _SmtBar(tf="", cycles="", line_id=-1, line=(math.nan,) * 4)  # a bet B had no part in


@dataclass(frozen=True)
class _Decision:
    dir: int
    fired: list[str]
    reason: str
    minute: int = 0
    kind: str | None = None
    mid: float = math.nan
    strength: float = math.nan
    b_fired: list[str] | None = None  # confluence only: B's timeframes, while fired has A's
    smt: _SmtBar = _NO_SMT

    @property
    def tfs(self) -> str:
        if self.b_fired is None:
            return "+".join(self.fired)
        return f"A:{'+'.join(self.fired)}|B:{'+'.join(self.b_fired)}"

    @property
    def line_key(self) -> tuple[str, str, int, int] | None:
        # The SMT line's identity within a run: (B's timeframe, longest fired cycle, line id,
        # dir). A bull and a bear line created on one bar of a cycle share an id, so the bet's
        # direction tells them apart.
        if self.smt.line_id < 0:
            return None
        return self.smt.tf, self.smt.cycle, self.smt.line_id, self.dir


def run_backtest(
    s: BacktestSettings, cache_dir: Path, memo: SeriesMemo | None = None
) -> BacktestResult:
    """Place one fixed-stake bet per market window that opens in [start_ts, end_ts).

    s.signal picks what a window bets on. "mid" is signal A, the PO3 mid reaction on s.tfs
    combined by s.rule and s.rule_n. "smt" is signal B, the SMT of the chart against the
    asset's correlates (CORRELATES) in s.smt, on s.smt_tfs combined by s.smt_rule and
    s.smt_rule_n. "confluence" is signal C: A at t0 and B in the same direction, at t0 or
    at one of the s.confluence_k windows before it. A signal that reads B also loads the
    correlates, and its warm-up covers two windows of its longest cycle plus a day.
    "baseline" bets by s.baseline alone (signals/baseline.py) from the chart's 1m candles
    with ts < t0, looking back s.baseline_n windows; it is after-close only.

    In mode "after_close" a window opening at t0 is decided at decision_ts = t0 from
    timeframe bars that closed at or before t0, which hold only 1m candles with ts < t0.
    Nothing from the window itself is read for the decision.

    In mode "intrabar" the window itself is replayed minute by minute: at minute k = 1..N,
    N = max_minute_for(s), every timeframe is read on its bar forming at t0 + 60k, built
    from the 1m candles with ts < t0 + 60k, the correlates' as well as the chart's. The
    first minute whose combined signal fires bets on this window, decided at decision_ts =
    t0 + 60k. Every signal can be read so: for confluence A and B must fire the same way at
    that same minute, so s.confluence_k applies to "after_close" only.

    Either way a decision reads nothing from its decision time on, so it has no lookahead,
    and the bet is then priced by s.fill (PRICERS), the same way in both modes:
    "next_quote" buys at the first quote in [decision_ts + s.latency_s, that + s.max_wait_s];
    "trades" walks the window's real buys of the bet's side in [decision_ts + s.latency_s,
    that + s.fill_window_s] until s.stake is spent, at their own prices; and "last_quote"
    buys at the last quote at or before decision_ts, at most MAX_QUOTE_AGE_S old, a price
    from before the decision kept only as the optimistic baseline. A quote fill adds
    s.premium and pays at most QUOTE_CAP. Fees are charged at the fill price.

    A bet records that decision_ts, the minute (0 after close), its fill, quote_ts (the
    second of the quote or of the last trade that priced it) and entry_delay_s = quote_ts -
    decision_ts, negative only under "last_quote"; and the market's fee_rate and
    fee_exponent (0 and 1 when it charges no fee). The filters, the holdout and the New York
    context go by t0. It also records its signal; kind, mid and strength from A's largest
    fired timeframe (None and NaN without A; strength is the close's distance past the mid in
    half-band widths); first_touch, whether no earlier signal on its (mid, dir) level fired
    within TOUCH_WINDOWS windows before the decision (always True without A), counting
    every signal, including those the filters, the gates, the pricing or an unresolved or
    fee-unknown window dropped; and from B's the fired cycles, the longest of them as
    smt_cycle and its SMT line as smt_x1, smt_y1, smt_x2, smt_y2 ("" and NaN without B), as
    they stood at the decision. tfs joins the fired timeframes with "+", for
    confluence reads "A:<A's tfs>|B:<B's tfs>", and for a baseline "baseline:<kind>".

    windows counts the stored markets of the range, and each ends in exactly one of the counts:
    unresolved, fee_unknown, no_signal, conflict, no_data, filtered, gated, no_price,
    no_fill, no_trades, above_cap or bets. signals counts the windows that had a signal, so it
    equals bets + filtered + gated + no_price + no_fill + no_trades + above_cap. A quote
    fill without a quote in time is no_price; under "trades" a window whose trades were never synced is
    no_trades, and one whose buys fall short of the stake no_fill; a fill above s.price_cap
    is above_cap. A fill at or after the market's end_ts, on a price that has all but
    settled, is none: no_price for a quote fill, no_fill for trades (whose stake needed a
    trade from end_ts on). expected counts the range's market slugs (the repeated 1h slug of
    the DST fall-back day once), and missing = expected - windows are the ones not stored.
    A decision is a conflict when its timeframes disagree, or when one timeframe's own bar
    fired both ways (A reacting to bands on both sides, B with a bull and a bear SMT). An
    intrabar window without a signal is a conflict if any of its minutes conflicted, else
    no_data if none of them had data, else no_signal.

    overlap counts the bets, a subset of bets and not an outcome, whose SMT line (B's
    largest fired timeframe, the longest fired cycle, the line's id and the bet's direction,
    since a bull and a bear line created on one bar share an id) already triggered an
    earlier bet of the run; such a bet is flagged overlap. This goes by the line in every
    SMT state and mode: a forming line fires on the windows of its cycle window, a carried
    one on the windows after it, and only a new one never repeats. Bets from one line are
    not independent. A bet without B never overlaps.

    memo, when given, caches the candles, bars and per-timeframe series across calls (see
    _Series for the keys); the result is the same with or without it. Its values are shared,
    so nothing here mutates them.
    """
    _check_supported(s)
    markets = load_markets(cache_dir, s.asset, s.duration)
    in_range = markets[(markets["start_ts"] >= s.start_ts) & (markets["start_ts"] < s.end_ts)]
    windows = in_range.sort_values("start_ts", kind="stable").to_dict("records")
    counts = dict.fromkeys(COUNT_KEYS, 0)
    starts = window_starts(s.duration, s.start_ts, s.end_ts)
    counts["expected"] = len({slug_for(s.asset, s.duration, ts) for ts in starts})
    counts["windows"] = len(windows)
    counts["missing"] = counts["expected"] - counts["windows"]
    rows: list[dict] = []
    triggered: set[tuple[str, str, int, int]] = set()  # the SMT lines that placed a bet so far
    touches: defaultdict[tuple[float, int], list[int]] = defaultdict(list)  # (mid, dir) -> ts
    touch_span_s = TOUCH_WINDOWS * WINDOW_S[s.duration]

    if windows:
        series = _Series(s, cache_dir, memo)
        chart, correlates = _load_candles(s, series)
        decide = DECIDERS[s.mode](s, chart, correlates, series)
        features = FeatureSource(chart, s.duration) if _needs_features(s) else None
        price = PRICERS[s.fill](s, cache_dir, {window["slug"] for window in windows})
        holdout_from = s.start_ts + (1 - s.holdout_frac) * (s.end_ts - s.start_ts)

        for window in windows:
            t0 = window["start_ts"]
            # every window's decision is read, so a signal on an unresolved or fee-unknown
            # window still counts as a touch; it reads only candles before the decision
            decision = decide(t0)
            decision_ts = t0 + MINUTE_SECS * decision.minute
            if decision.reason == "signal":
                first_touch = _record_touch(touches, decision, decision_ts, touch_span_s)
            if window["outcome"] not in (0, 1):
                counts["unresolved"] += 1
                continue
            if not window["fee_known"]:
                counts["fee_unknown"] += 1
                continue
            if decision.reason != "signal":
                counts[NOT_A_SIGNAL[decision.reason]] += 1
                continue
            counts["signals"] += 1

            session = session_of(t0) or "none"
            hour = ny_hour(t0)
            weekday = ny_weekday(t0)
            if not _allowed(s, session, hour, weekday):
                counts["filtered"] += 1
                continue
            if _gated(s, decision, first_touch, features, decision_ts):
                counts["gated"] += 1
                continue

            fill = price(window["slug"], decision_ts, decision.dir, window["end_ts"])
            if not isinstance(fill, Fill):
                counts[fill] += 1
                continue
            entry = fill.price
            if entry > s.price_cap:
                counts["above_cap"] += 1
                continue

            counts["bets"] += 1
            overlap = _overlaps(decision.line_key, triggered)
            counts["overlap"] += overlap
            fee_rate, fee_exponent = _fee_schedule(window)
            fee_ps = fee_per_share(entry, fee_rate, fee_exponent, window["fees_enabled"])
            won = (decision.dir == 1 and window["outcome"] == 1) or (
                decision.dir == -1 and window["outcome"] == 0
            )
            x1, y1, x2, y2 = decision.smt.line
            rows.append(
                {
                    "slug": window["slug"],
                    "start_ts": t0,
                    "decision_ts": decision_ts,
                    "minute": decision.minute,
                    "dir": decision.dir,
                    "signal": s.signal,
                    "tfs": decision.tfs,
                    "kind": decision.kind,
                    "mid": decision.mid,
                    "strength": decision.strength,
                    "first_touch": first_touch,
                    "cycles": decision.smt.cycles,
                    "smt_cycle": decision.smt.cycle,
                    "overlap": overlap,
                    "smt_x1": x1,
                    "smt_y1": y1,
                    "smt_x2": x2,
                    "smt_y2": y2,
                    "entry": entry,
                    "entry_delay_s": fill.quote_ts - decision_ts,
                    "quote_ts": fill.quote_ts,
                    "fill": s.fill,
                    "fee_ps": fee_ps,
                    "fee_rate": fee_rate,
                    "fee_exponent": fee_exponent,
                    "outcome": window["outcome"],
                    "won": won,
                    "pnl": bet_result(s.stake, entry, fee_ps, won),
                    "stake": s.stake,
                    "session": session,
                    "hour": hour,
                    "weekday": weekday,
                    "regime": regime_of(t0, s.duration),
                    "fee_regime": _fee_regime(window),
                    "holdout": t0 >= holdout_from,
                }
            )

    bets = pd.DataFrame(rows, columns=list(BET_DTYPES)).astype(BET_DTYPES)
    return BacktestResult(bets, counts)


class _TfBars:
    # One signal's per-timeframe frames: the (close_ts, dir) arrays decide_arrays reads, and
    # the detail columns of the bar a timeframe reads at a decision time.
    def __init__(self, frames: dict[str, pd.DataFrame], detail: tuple[str, ...]):
        self.arrays = prepare(frames)
        self._detail = {
            tf: [frame[column].tolist() for column in detail] for tf, frame in frames.items()
        }

    def detail(self, tf: str, decision_ts: int) -> list:
        bar = int(self.arrays[tf][0].searchsorted(decision_ts, side="right")) - 1
        return [values[bar] for values in self._detail[tf]]


def _after_close(
    s: BacktestSettings,
    candles: pd.DataFrame,
    correlates: Sequence[pd.DataFrame],
    series: "_Series",
) -> Callable[[int], _Decision]:
    return _AFTER_CLOSE_SIGNALS[s.signal](s, candles, correlates, series)


def _mid_after_close(
    s: BacktestSettings,
    candles: pd.DataFrame,
    correlates: Sequence[pd.DataFrame],
    series: "_Series",
) -> Callable[[int], _Decision]:
    a = _TfBars(series.mid_frames(), _MID_DETAIL)
    window_secs = WINDOW_S[s.duration]

    def decide(t0: int) -> _Decision:
        direction, fired, reason = decide_arrays(a.arrays, t0, window_secs, s.rule, s.rule_n)
        if reason != "signal":
            return _Decision(direction, fired, reason)
        kind, mid, strength = a.detail(fired[-1], t0)
        return _Decision(direction, fired, reason, kind=kind, mid=mid, strength=strength)

    return decide


def _smt_after_close(
    s: BacktestSettings,
    candles: pd.DataFrame,
    correlates: Sequence[pd.DataFrame],
    series: "_Series",
) -> Callable[[int], _Decision]:
    b = _TfBars(series.smt_frames(), _SMT_DETAIL)
    window_secs = WINDOW_S[s.duration]

    def decide(t0: int) -> _Decision:
        direction, fired, reason = decide_arrays(
            b.arrays, t0, window_secs, s.smt_rule, s.smt_rule_n
        )
        if reason != "signal":
            return _Decision(direction, fired, reason)
        return _Decision(direction, fired, reason, smt=_smt_bar(b, fired[-1], t0))

    return decide


def _confluence_after_close(
    s: BacktestSettings,
    candles: pd.DataFrame,
    correlates: Sequence[pd.DataFrame],
    series: "_Series",
) -> Callable[[int], _Decision]:
    a = _TfBars(series.mid_frames(), _MID_DETAIL)
    b = _TfBars(series.smt_frames(), _SMT_DETAIL)
    window_secs = WINDOW_S[s.duration]

    def decide(t0: int) -> _Decision:
        direction, a_fired, b_fired, reason, b_ts = confluence_decide(
            a.arrays,
            b.arrays,
            t0,
            window_secs,
            s.rule,
            s.rule_n,
            s.smt_rule,
            s.smt_rule_n,
            s.confluence_k,
        )
        if reason != "signal":
            return _Decision(direction, a_fired, reason)
        kind, mid, strength = a.detail(a_fired[-1], t0)
        smt = _smt_bar(b, b_fired[-1], b_ts)  # B's bar where it agreed, up to k windows back
        return _Decision(
            direction,
            a_fired,
            reason,
            kind=kind,
            mid=mid,
            strength=strength,
            b_fired=b_fired,
            smt=smt,
        )

    return decide


def _baseline_after_close(
    s: BacktestSettings,
    candles: pd.DataFrame,
    correlates: Sequence[pd.DataFrame],
    series: "_Series",
) -> Callable[[int], _Decision]:
    # the chart's 1m candles as arrays; baseline_dir reads only those before t0
    ts, open_, high, low, close = (
        candles[column].to_numpy() for column in ("ts", "open", "high", "low", "close")
    )
    window_secs = WINDOW_S[s.duration]

    def decide(t0: int) -> _Decision:
        direction, reason = baseline_dir(
            ts, open_, high, low, close, t0, window_secs, s.baseline, s.baseline_n
        )
        return _Decision(direction, [f"baseline:{s.baseline}"], reason)

    return decide


# the after-close decision of each signal
_AFTER_CLOSE_SIGNALS = {
    "mid": _mid_after_close,
    "smt": _smt_after_close,
    "confluence": _confluence_after_close,
    "baseline": _baseline_after_close,
}


def _intrabar(
    s: BacktestSettings,
    candles: pd.DataFrame,
    correlates: Sequence[pd.DataFrame],
    series: "_Series",
) -> Callable[[int], _Decision]:
    # One set of sources per run: they only read forward, and the windows come in order.
    return _INTRABAR_SIGNALS[s.signal](s, candles, correlates, series)


def _mid_intrabar(
    s: BacktestSettings,
    candles: pd.DataFrame,
    correlates: Sequence[pd.DataFrame],
    series: "_Series",
) -> Callable[[int], _Decision]:
    sources = mid_reaction_sources(s, candles)
    max_minute = max_minute_for(s)

    def decide(t0: int) -> _Decision:
        decision = first_signal(sources, t0, max_minute, s.rule, s.rule_n)
        if decision.reason != "signal":
            return _Decision(decision.dir, decision.fired, decision.reason)
        detail = decision.readings[decision.fired[-1]].detail
        return _Decision(
            decision.dir,
            decision.fired,
            decision.reason,
            decision.minute,
            detail["kind"],
            detail["mid"],
            detail["strength"],
        )

    return decide


def _smt_intrabar(
    s: BacktestSettings,
    candles: pd.DataFrame,
    correlates: Sequence[pd.DataFrame],
    series: "_Series",
) -> Callable[[int], _Decision]:
    sources = smt_sources(s, candles, correlates)
    max_minute = max_minute_for(s)

    def decide(t0: int) -> _Decision:
        decision = first_signal(sources, t0, max_minute, s.smt_rule, s.smt_rule_n)
        if decision.reason != "signal":
            return _Decision(decision.dir, decision.fired, decision.reason)
        largest = decision.fired[-1]
        smt = _smt_reading(largest, decision.readings[largest])
        return _Decision(decision.dir, decision.fired, decision.reason, decision.minute, smt=smt)

    return decide


def _confluence_intrabar(
    s: BacktestSettings,
    candles: pd.DataFrame,
    correlates: Sequence[pd.DataFrame],
    series: "_Series",
) -> Callable[[int], _Decision]:
    # confluence_k is mode 1's: here A and B agree at one minute (first_confluence)
    a_sources = mid_reaction_sources(s, candles)
    b_sources = smt_sources(s, candles, correlates)
    max_minute = max_minute_for(s)

    def decide(t0: int) -> _Decision:
        decision = first_confluence(
            a_sources,
            b_sources,
            t0,
            max_minute,
            s.rule,
            s.rule_n,
            s.smt_rule,
            s.smt_rule_n,
        )
        if decision.reason != "signal":
            return _Decision(decision.dir, decision.fired, decision.reason)
        detail = decision.readings[decision.fired[-1]].detail
        b_largest = decision.b_fired[-1]
        return _Decision(
            decision.dir,
            decision.fired,
            decision.reason,
            decision.minute,
            detail["kind"],
            detail["mid"],
            detail["strength"],
            b_fired=decision.b_fired,
            smt=_smt_reading(b_largest, decision.b_readings[b_largest]),
        )

    return decide


# the intrabar decision of each signal
_INTRABAR_SIGNALS = {
    "mid": _mid_intrabar,
    "smt": _smt_intrabar,
    "confluence": _confluence_intrabar,
}

# each mode builds, once per run, the decision of a window from its open t0
DECIDERS = {"after_close": _after_close, "intrabar": _intrabar}

# The count a signal ends in when its window gives no fill.
NoFill = Literal["no_price", "no_fill", "no_trades"]
# The price of a bet, from (slug, decision_ts, dir, the market's end_ts): its Fill, or the
# count of a window without one. A fill at or after end_ts, on a price that has all but
# settled, is none.
Pricer = Callable[[str, int, int, int], Fill | NoFill]


def _next_quote(s: BacktestSettings, cache_dir: Path, slugs: Collection[str]) -> Pricer:
    # the first quote from decision_ts + s.latency_s on, at most s.max_wait_s after that and
    # before the window ends
    points = _points_by_slug(load_prices(cache_dir, s.asset, s.duration), slugs)

    def price(slug: str, decision_ts: int, direction: int, end_ts: int) -> Fill | NoFill:
        fill = next_quote_fill(
            points.get(slug, []),
            decision_ts,
            direction,
            s.premium,
            QUOTE_CAP,
            s.latency_s,
            s.max_wait_s,
        )
        fill = _before_end(fill, end_ts)
        return "no_price" if fill is None else fill

    return price


def _last_quote(s: BacktestSettings, cache_dir: Path, slugs: Collection[str]) -> Pricer:
    # the last quote at or before decision_ts, at most MAX_QUOTE_AGE_S old: a price from
    # before the decision, so it is optimistic
    points = _points_by_slug(load_prices(cache_dir, s.asset, s.duration), slugs)

    def price(slug: str, decision_ts: int, direction: int, end_ts: int) -> Fill | NoFill:
        fill = last_quote_fill(
            points.get(slug, []), decision_ts, direction, s.premium, QUOTE_CAP, MAX_QUOTE_AGE_S
        )
        fill = _before_end(fill, end_ts)
        return "no_price" if fill is None else fill

    return price


def _trades(s: BacktestSettings, cache_dir: Path, slugs: Collection[str]) -> Pricer:
    # the window's real buys from decision_ts + s.latency_s on, for s.fill_window_s, until
    # s.stake is spent, all before the window ends; only a window whose trades were synced
    # has trades to read
    synced = load_trade_slugs(cache_dir, s.asset, s.duration)
    trades = _trades_by_slug(load_trades(cache_dir, s.asset, s.duration), slugs)

    def price(slug: str, decision_ts: int, direction: int, end_ts: int) -> Fill | NoFill:
        if slug not in synced:
            return "no_trades"
        fill = trades_fill(
            trades.get(slug, []), decision_ts, direction, s.stake, s.latency_s, s.fill_window_s
        )
        fill = _before_end(fill, end_ts)
        return "no_fill" if fill is None else fill

    return price


def _before_end(fill: Fill | None, end_ts: int) -> Fill | None:
    # The fill, or None when it comes at or after the window's end. Its quote_ts is the time
    # of the quote, or of the last trade the stake needed: trades are taken in time order.
    return fill if fill is not None and fill.quote_ts < end_ts else None


# each fill model builds, once per run, the price of a bet on one of the windows in slugs
PRICERS = {"next_quote": _next_quote, "trades": _trades, "last_quote": _last_quote}


def _check_supported(s: BacktestSettings) -> None:
    if s.asset not in SYMBOLS:
        raise ValueError(f"unsupported asset {s.asset!r}, expected one of {list(SYMBOLS)}")
    if s.duration not in WINDOW_S:
        raise ValueError(f"unsupported duration {s.duration!r}, expected one of {list(WINDOW_S)}")
    _check_timeframes(s.tfs, "")
    _check_timeframes(s.smt_tfs, "SMT ")
    correlates = CORRELATES[s.asset]
    if s.signal in _SMT_SIGNALS and s.smt.min_corr > len(correlates):
        raise ValueError(
            f"min_corr {s.smt.min_corr} is more than the {len(correlates)} correlates of "
            f"{s.asset} ({', '.join(correlates)})"
        )


def _check_timeframes(tfs: tuple[str, ...], label: str) -> None:
    if not tfs:
        raise ValueError(f"at least one {label}timeframe is required")
    unknown = [tf for tf in tfs if tf not in TF_SECONDS]
    if unknown:
        raise ValueError(
            f"unsupported {label}timeframes {unknown}, expected from {list(TF_SECONDS)}"
        )


def _load_candles(
    s: BacktestSettings, series: "_Series"
) -> tuple[pd.DataFrame, list[pd.DataFrame]]:
    # The chart, then the correlates in CORRELATES slot order; those only for a signal that
    # reads B, so a mid run loads the chart alone.
    chart, *correlates = (series.candles(symbol) for symbol in candle_symbols(s))
    return chart, correlates


def candle_symbols(s: BacktestSettings) -> tuple[str, ...]:
    """The symbols whose 1m candles a run loads: the chart, then the correlates for B."""
    return (SYMBOLS[s.asset], *(CORRELATES[s.asset] if s.signal in _SMT_SIGNALS else ()))


def loaded_range(s: BacktestSettings) -> tuple[int, int]:
    """The [start, end) of 1m candles a run loads: the warm-up before start_ts, through the close
    of the last window, whose own minutes the intrabar mode reads (end_ts itself whenever
    end_ts is on the window grid).
    """
    window_secs = WINDOW_S[s.duration]
    return s.start_ts - _warmup_s(s), -(-s.end_ts // window_secs) * window_secs


def _warmup_s(s: BacktestSettings) -> int:
    # The signal's warm-up, extended to the features' when a trend or volatility gate is on.
    signal_s = _signal_warmup_s(s)
    return max(signal_s, warmup_s(s.duration)) if _needs_features(s) else signal_s


def _signal_warmup_s(s: BacktestSettings) -> int:
    # WARMUP_BARS of the longest timeframe the signal reads. B also needs the window of its
    # longest cycle and the one before it, plus a day.
    # A baseline reads only its look-back of baseline_n windows.
    if s.signal == "baseline":
        return s.baseline_n * WINDOW_S[s.duration]
    tfs = {"mid": s.tfs, "smt": s.smt_tfs, "confluence": (*s.tfs, *s.smt_tfs)}[s.signal]
    bars_s = WARMUP_BARS * max(TF_SECONDS[tf] for tf in tfs)
    if s.signal not in _SMT_SIGNALS:
        return bars_s
    longest = max((CYCLE_SPAN_S[cycle] for cycle in s.smt.cycles), default=0)
    return max(bars_s, 2 * longest + DAY_S)


class _Series:
    # The per-run source of the candles and of the series built from them, through the memo
    # when there is one. A memo key holds everything the value depends on: the cache dir, the
    # symbol and the loaded range (start, end) of the candles, which the warm-up moves with
    # the signal, then the timeframe and the settings the series is computed with. A memo
    # value is shared between runs, so nothing here mutates one.
    def __init__(self, s: BacktestSettings, cache_dir: Path, memo: SeriesMemo | None):
        self._s = s
        self._cache_dir = cache_dir
        self._memo = memo
        self._start, self._end = loaded_range(s)
        self._loaded: dict[str, pd.DataFrame] = {}

    def _get(self, key: tuple, compute: Callable[[], T]) -> T:
        if self._memo is None:
            return compute()
        return self._memo.get((str(self._cache_dir), *key), compute)

    def candles(self, symbol: str) -> pd.DataFrame:
        if symbol not in self._loaded:  # once per run, with or without a memo
            self._loaded[symbol] = self._get(
                ("candles", symbol, self._start, self._end),
                lambda: load_1m(symbol, self._start, self._end, self._cache_dir),
            )
        return self._loaded[symbol]

    def bars(self, symbol: str, tf: str) -> pd.DataFrame:
        frame = self.candles(symbol)
        return self._get(
            ("bars", symbol, tf, self._start, self._end), lambda: resample(frame, tf)
        )

    def mid_frames(self) -> dict[str, pd.DataFrame]:
        """Per-timeframe reactions of every bar, computed once over the whole loaded range.

        This is safe because a bar closing at or before t0 only contains candles before t0, and
        each bar's reaction depends on that bar and the ones before it.
        """
        s = self._s
        symbol = SYMBOLS[s.asset]
        return {
            tf: self._get(
                ("mid", symbol, tf, self._start, self._end, s.mid, s.po3, s.dr_width),
                lambda tf=tf: mid_reaction_series(
                    self.bars(symbol, tf), TF_SECONDS[tf], s.mid, s.po3, s.dr_width
                ),
            )
            for tf in s.tfs
        }

    def smt_frames(self) -> dict[str, pd.DataFrame]:
        # B's per-timeframe signal of every closed bar, computed once over the whole loaded
        # range for the same reason as mid_frames: the engine steps the bars in order, and a
        # chart bar only reads the correlate bars that opened at or before it. Only smt_series
        # is memoised; smt_signal_series reads the state and rules of s.smt, which differ.
        s = self._s
        chart_symbol = SYMBOLS[s.asset]
        frames = {}
        for tf in s.smt_tfs:
            tf_secs = TF_SECONDS[tf]
            series = self._get(
                ("smt", s.asset, tf, self._start, self._end, s.smt.cycles, s.smt.tol_pct),
                lambda tf=tf, tf_secs=tf_secs: smt_series(
                    self.bars(chart_symbol, tf),
                    [
                        self.bars(symbol, tf)
                        for symbol in CORRELATES[s.asset]
                    ],
                    tf_secs,
                    s.smt.cycles,
                    s.smt.tol_pct,
                ),
            )
            frames[tf] = smt_signal_series(series, tf_secs, s.smt)
        return frames


def _smt_bar(b: _TfBars, tf: str, decision_ts: int) -> _SmtBar:
    cycles, line_id, x1, y1, x2, y2 = b.detail(tf, decision_ts)
    return _SmtBar(tf, cycles, line_id, (x1, y1, x2, y2))


def _smt_reading(tf: str, reading: TfReading) -> _SmtBar:
    # an SmtIntrabar reading as mode 1's _smt_bar gives a closed bar's
    line = reading.detail["line"]
    if line is None:
        return _SmtBar(tf, reading.detail["cycles"], -1, _NO_SMT.line)
    coords = (float(line.x1_ts), float(line.y1), float(line.x2_ts), float(line.y2))
    return _SmtBar(tf, reading.detail["cycles"], line.id_ts, coords)


def _record_touch(
    touches: defaultdict[tuple[float, int], list[int]],
    decision: _Decision,
    decision_ts: int,
    span_s: int,
) -> bool:
    # Whether no earlier signal on this (mid, dir) fired in (decision_ts - span_s,
    # decision_ts); records the signal. A signal without a mid is a first touch.
    if math.isnan(decision.mid):
        return True
    seen = touches[(decision.mid, decision.dir)]
    first = not any(decision_ts - span_s < ts < decision_ts for ts in seen)
    seen.append(decision_ts)
    return first


def _needs_features(s: BacktestSettings) -> bool:
    return s.trend_filter != "off" or s.vol_filter != "off"


def _gated(
    s: BacktestSettings,
    decision: _Decision,
    first_touch: bool,
    features: FeatureSource | None,
    decision_ts: int,
) -> bool:
    # Whether a gate drops the signal: the 1h trend against the bet's direction, the
    # volatility bucket, A's strength below the minimum, or a repeat touch of its level.
    if features is not None and s.trend_filter != "off":
        if trend_rel(features.htf_trend(decision_ts), decision.dir) != s.trend_filter:
            return True  # a flat trend is never "with" or "against"
    if features is not None and s.vol_filter != "off":
        if vol_bucket(features.vol_pct(decision_ts)) != s.vol_filter:
            return True  # an unknown volatility is never a bucket
    if s.min_strength > 0 and decision.strength < s.min_strength:
        return True  # NaN compares False: a signal without A passes
    return s.first_touch_only and not first_touch


def _overlaps(
    key: tuple[str, str, int, int] | None, triggered: set[tuple[str, str, int, int]]
) -> bool:
    # Whether an earlier bet of the run came from this bet's SMT line; records the line.
    if key is None:
        return False
    seen = key in triggered
    triggered.add(key)
    return seen


def _points_by_slug(
    prices: pd.DataFrame, slugs: Collection[str]
) -> defaultdict[str, list[tuple[int, float]]]:
    wanted = prices[prices["slug"].isin(slugs)]
    points = defaultdict(list)
    for slug, t, p_up in zip(
        wanted["slug"].tolist(), wanted["t"].tolist(), wanted["p_up"].tolist()
    ):
        points[slug].append((t, p_up))
    return points


def _trades_by_slug(
    trades: pd.DataFrame, slugs: Collection[str]
) -> defaultdict[str, list[tuple[int, int, str, float, float]]]:
    # each slug's trades as (t, outcome, side, price, size), in stored order
    wanted = trades[trades["slug"].isin(slugs)]
    by_slug = defaultdict(list)
    for slug, *trade in zip(*(wanted[column].tolist() for column in TRADE_COLUMNS)):
        by_slug[slug].append(tuple(trade))
    return by_slug


def _allowed(s: BacktestSettings, session: str, hour: int, weekday: int) -> bool:
    return (
        (s.sessions is None or session in s.sessions)
        and (s.hours is None or hour in s.hours)
        and (s.weekdays is None or weekday in s.weekdays)
    )


def _fee_schedule(window: dict) -> tuple[float, float]:
    # the market's (fee_rate, fee_exponent); (0, 1) when it charges no fee
    if not window["fees_enabled"]:
        return 0.0, 1.0
    return window["fee_rate"], window["fee_exponent"]


def _fee_regime(window: dict) -> str:
    if not window["fees_enabled"]:
        return "none"
    return f"{window['fee_rate']}^{window['fee_exponent']}"
