"""The Year / Quarter / Month level SMTs and almost-SMTs of the configured instruments.

python -m po3bt.live levels prints them from the feeds' daily candles, with the indicator's
defaults (1 year, 8 quarters, 12 months back): every SMT (Show: All) marked [Recent] when the
indicator's default view shows it, and the almost-SMTs it draws dotted ("SMT?"); levels of one
line merge like the indicator's labels ("Q3-25+Aug 25").
"""

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime

import pandas as pd

from po3bt.indicator.htf_levels import (
    LevelSmt,
    NearLevel,
    level_smts,
    merge_levels,
    near_levels,
)
from po3bt.live.config import Instrument
from po3bt.live.engine import fmt_price
from po3bt.live.feeds import Candle
from po3bt.timeutil import NY

DAILY_BARS = 1100  # over 4 years of CFD days, 3 of crypto: 1 year + 8 quarters back fit
LEVELS = (("Y", 1), ("Q", 8), ("M", 12))  # Year first, the indicator's order
DAY_S = 86400


def _frame(candles: Sequence[Candle]) -> pd.DataFrame:
    return pd.DataFrame({"ts": [c.ts for c in candles], "high": [c.high for c in candles],
                         "low": [c.low for c in candles]})  # fmt: skip


def _day(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=NY).strftime("%Y-%m-%d")


def _line_key(s: LevelSmt, mintick: float) -> tuple:
    return (s.side, round(s.level / mintick), s.end_ts, s.who)


def _merge_near(near: Sequence[NearLevel], mintick: float) -> list[NearLevel]:
    merged: list[NearLevel] = []
    for n in near:
        for i, m in enumerate(merged):
            same_line = (m.side, m.end_ts, m.who, m.chart_near) == (
                n.side, n.end_ts, n.who, n.chart_near)  # fmt: skip
            if same_line and abs(m.level - n.level) <= mintick * 0.5:
                merged[i] = replace(m, tag=f"{m.tag}+{n.tag}")
                break
        else:
            merged.append(n)
    return merged


def level_report(
    inst: Instrument, feed, asof_ts: int, near_pct: float = 0.5, bars: int = DAILY_BARS
) -> list[str]:
    """Report lines for one instrument; its daily candles opening before asof_ts count."""
    vs = ", ".join(f"{c.short} {c.symbol}" for c in inst.correlates)
    lines = [f"{inst.label} ({inst.symbol}) vs {vs or 'no correlate'}"]
    if not inst.correlates:
        return lines
    chart = _frame(feed.history(inst.symbol, DAY_S, bars))
    corr = [_frame(feed.history(c.symbol, DAY_S, bars)) for c in inst.correlates]
    shorts = [c.short for c in inst.correlates]
    inverted = [c.inverted for c in inst.correlates]
    crypto = inst.kind == "crypto"

    def price(value: float) -> str:
        return fmt_price(value, inst.mintick)

    every, recent, near = [], [], []
    for period, n_back in LEVELS:
        args = (chart, corr, shorts, asof_ts, period, n_back)
        every += level_smts(*args, crypto, inverted, recent=False)
        recent += level_smts(*args, crypto, inverted, recent=True)
        near += near_levels(*args, near_pct, crypto, inverted)
    # One line per drawn line, as the indicator merges them: "Q3-25+Aug 25".
    shown = {_line_key(s, inst.mintick) for s in merge_levels(recent, inst.mintick)}
    for s in merge_levels(every, inst.mintick):
        who = "+".join(s.who)
        what = f"the chart took it, {who} did not" if s.chart_took else (
            f"{who} took it, the chart did not")  # fmt: skip
        mark = "  [Recent]" if _line_key(s, inst.mintick) in shown else ""
        lines.append(f"  SMT   {s.tag:7} {s.side:4} {price(s.level):>12}  {what}; line to "
                     f"{_day(s.end_ts)} {price(s.end_price)}{mark}")  # fmt: skip
    for n in _merge_near(near, inst.mintick):
        for short, chart_near in zip(n.who, n.chart_near):
            side, other = ("the chart", short) if chart_near else (short, "the chart")
            lines.append(f"  SMT?  {n.tag:7} {n.side:4} {price(n.level):>12}  {side} within "
                         f"{near_pct:g} % this period, {other} not")  # fmt: skip
    if len(lines) == 1:
        lines.append("  none")
    return lines
