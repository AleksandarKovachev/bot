from datetime import datetime

from po3bt.live.config import Correlate, Instrument
from po3bt.live.feeds import Candle
from po3bt.live.levels import level_report
from po3bt.timeutil import NY

SILVER = Instrument("oanda", "XAG_USD", "Silver", "AG", "metal", 0.0001,
                    (Correlate("XAU_USD", "AU"),))  # fmt: skip


def oanda_day(year, month, day):
    # An OANDA daily candle opens at 17:00 NY on the evening before its date.
    return int(datetime(year, month, day, 17, 0, tzinfo=NY).timestamp()) - 86400


class QuarterFeed:
    """One daily candle in the middle month of each quarter, Q1-25 to Q4-26."""

    def __init__(self, highs):
        self.highs = highs
        self.calls = []

    def history(self, symbol, tf_secs, bars):
        self.calls.append((symbol, tf_secs))
        days = [oanda_day(2025 + i // 4, 2 + 3 * (i % 4), 16) for i in range(8)]
        return [Candle(ts, 0.0, high, 10.0 + i, 0.0, True)
                for i, (ts, high) in enumerate(zip(days, self.highs[symbol]))]  # fmt: skip


def test_the_report_lists_the_quarter_smt_and_marks_what_recent_shows():
    feed = QuarterFeed({"XAG_USD": [40.0, 42.0, 50.0, 48.0, 44.0, 45.0, 46.0, 49.0],
                        "XAU_USD": [3000.0, 3200.0, 3800.0, 3700.0, 3600.0, 3650.0, 3750.0,
                                    3900.0]})  # fmt: skip
    asof = oanda_day(2026, 12, 10)

    lines = level_report(SILVER, feed, asof)

    assert lines[0] == "Silver (XAG_USD) vs AU XAU_USD"
    smt = [line for line in lines if "Q3-25" in line and "SMT " in line]
    assert len(smt) == 1 and "AU took it, the chart did not" in smt[0]
    assert smt[0].endswith("[Recent]") and "50.0000" in smt[0]
    assert set(feed.calls) == {("XAG_USD", 86400), ("XAU_USD", 86400)}


def test_the_report_shows_an_almost_smt():
    feed = QuarterFeed({"XAG_USD": [30.0, 31.0, 50.0, 32.0, 33.0, 34.0, 35.0, 46.0],
                        "XAU_USD": [3000.0, 3010.0, 3800.0, 3020.0, 3030.0, 3040.0, 3050.0,
                                    3790.0]})  # fmt: skip

    lines = level_report(SILVER, feed, oanda_day(2026, 12, 10), near_pct=0.5)

    # One candle per quarter: the August 2025 month high is the same level, merged like a label.
    assert [line for line in lines if line.lstrip().startswith("SMT?")] == [
        "  SMT?  Q3-25+Aug 25 high      50.0000  AU within 0.5 % this period, the chart not"]


def test_an_instrument_without_correlates_reports_no_levels():
    lone = Instrument("oanda", "EUR_USD", "EUR/USD", "EU", "forex", 0.00001)

    assert level_report(lone, QuarterFeed({}), 0) == ["EUR/USD (EUR_USD) vs no correlate"]
