import pandas as pd

from po3bt.indicator.po3 import po3_series
from po3bt.live.config import Correlate, Instrument
from po3bt.live.feeds import Candle
from po3bt.live.pipeline import Pipeline, Series

BASE = 1_800_000_000 // 3600 * 3600


def candle(ts, close, complete=True):
    return Candle(ts, close, close + 1.0, close - 1.0, close, complete)


def test_series_keeps_complete_candles_once_and_carries_the_last_one_forward():
    series = Series()

    added = series.add([candle(BASE, 1.0), candle(BASE + 120, 3.0), candle(BASE + 180, 4.0, False)])
    again = series.add([candle(BASE + 120, 3.5), candle(BASE + 60, 2.0)])

    assert (added, again) == (2, 1)
    assert series.ts == [BASE, BASE + 60, BASE + 120]
    assert series.bars[BASE + 120].close == 3.5  # a re-sent bar replaces the old one
    assert series.value_at(BASE + 150).close == 3.5
    assert series.value_at(BASE - 1) is None


def test_ready_ts_waits_for_a_live_correlate_but_not_for_a_closed_one():
    inst = Instrument("oanda", "XAU_USD", "Gold", "AU", "metal", 0.001,
                      (Correlate("XAG_USD", "AG"),))  # fmt: skip
    pipeline = Pipeline(inst, "1m", 60, frozenset({"3M"}), 0.0)
    chart, corr = Series(), Series()
    chart.add(candle(BASE + 60 * m, 2000.0) for m in range(10))

    corr.add(candle(BASE + 60 * m, 25.0) for m in range(8))  # 2 bars behind: still live
    live = pipeline.ready_ts({"XAU_USD": chart, "XAG_USD": corr})
    lagging = Series()
    lagging.add(candle(BASE + 60 * m, 25.0) for m in range(6))  # 4 bars behind: closed
    closed = pipeline.ready_ts({"XAU_USD": chart, "XAG_USD": lagging})

    assert live == BASE + 60 * 7
    assert closed == BASE + 60 * 9


def test_pipeline_po3_equals_po3_series_on_the_same_bars():
    inst = Instrument("oanda", "EUR_USD", "EUR/USD", "EU", "forex", 0.00001)
    pipeline = Pipeline(inst, "15m", 900, frozenset({"30M"}), 0.0)
    closes = [1.08 + 0.0004 * ((m * 7) % 11 - 5) for m in range(60)]
    bars = [
        Candle(BASE + 900 * m, c, c + 0.0006, c - 0.0007, c, True) for m, c in enumerate(closes)
    ]
    chart = Series()
    chart.add(bars)

    steps = pipeline.process({"EUR_USD": chart})
    frame = pd.DataFrame({"high": [b.high for b in bars], "low": [b.low for b in bars],
                          "close": closes})  # fmt: skip

    assert [s.po3 for s in steps] == po3_series(frame, 900, mintick=0.00001, kind="forex").tolist()
    assert all(s.smt is None and s.events == [] for s in steps)  # no correlates: no SMT
    assert all(s.dr_low - 1e-9 <= s.bar.close < s.dr_low + s.dr_range + 1e-9 for s in steps)
