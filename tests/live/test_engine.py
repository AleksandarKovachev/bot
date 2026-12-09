from datetime import datetime

from po3bt.live.config import parse_config
from po3bt.live.engine import Engine, fmt_price, format_event, standing_cycles
from po3bt.live.events import SmtEvent
from po3bt.live.feeds import Candle, FeedError
from po3bt.timeutil import NY

T0 = int(datetime(2026, 10, 21, 10, 0, tzinfo=NY).timestamp())  # a 3M window opens here
SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")


def config(tmp_path, **over):
    return parse_config({
        "timeframes": ["1m"], "cycles": ["3M"], "poll_delay_seconds": 0,
        "data_dir": str(tmp_path), "alerts": {"new": True, "gone": True},
        "instruments": [{
            "feed": "binance", "symbol": "BTCUSDT", "label": "Bitcoin", "short": "BTC",
            "kind": "crypto", "mintick": 0.01,
            "correlates": [
                {"symbol": "ETHUSDT", "short": "ETH"}, {"symbol": "SOLUSDT", "short": "SOL"},
            ],
        }],
        **over,
    })  # fmt: skip


def candles(ts, high, corr_high):
    # One 1m bar of the chart and both correlates; flat lows, so only the highs can diverge.
    rows = zip(SYMBOLS, (high, *corr_high), (90.0, 40.0, 60.0))
    return {s: Candle(ts, low, h, low, (h + low) / 2, True) for s, h, low in rows}


WARM = candles(T0 - 60, 1000.0, (1000.0, 1000.0))  # the partial first window, never a reference
WINDOW_A = [
    candles(T0 + 60 * m, h, c)
    for m, h, c in ((0, 98.0, (48.0, 68.0)), (1, 100.0, (50.0, 70.0)), (2, 99.0, (49.0, 69.0)))
]
B0 = candles(T0 + 180, 101.0, (49.0, 71.0))  # higher high, ETH fails its 50: a bearish SMT


class FakeFeed:
    def __init__(self, bars=()):
        self.bars = {s: [] for s in SYMBOLS}
        self.fail = False
        for row in bars:
            self.add(row)

    def add(self, row, only=SYMBOLS):
        for symbol in only:
            self.bars[symbol].append(row[symbol])

    def history(self, symbol, tf_secs, bars):
        return self.bars[symbol][-bars:]

    def recent(self, symbol, tf_secs, count=10):
        if self.fail:
            raise FeedError("feed down")
        return self.bars[symbol][-count:]


class FakeTelegram:
    def __init__(self):
        self.sent = []

    def send(self, text):
        self.sent.append(text)
        return True


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


def make(tmp_path, feed):
    clock = Clock(T0 + 181)

    def sleep(seconds):
        clock.now += seconds

    telegram = FakeTelegram()
    engine = Engine(config(tmp_path), {"binance": feed}, telegram, clock=clock, sleep=sleep)
    return engine, telegram, clock


def test_warm_up_logs_events_but_sends_nothing_and_poll_sends_the_new_smt(tmp_path):
    feed = FakeFeed([WARM, *WINDOW_A])
    engine, telegram, clock = make(tmp_path, feed)
    engine.warm_up()

    feed.add(B0)
    clock.now += 60
    sent = engine.poll()
    again = engine.poll()

    assert sent == 1 and again == 0
    text = telegram.sent[0]
    assert text.startswith("🔴 Bearish SMT · Bitcoin (BTCUSDT) · 1m")
    assert "3M vs ETH" in text
    assert "High 101.00 (ref 100.00" in text
    rows = (tmp_path / "events.csv").read_text(encoding="utf-8").splitlines()
    assert rows[0].startswith("utc,ny,symbol,tf,kind")
    assert ",BTCUSDT,1m,new,bear,3M,ETH," in rows[1]


def test_a_live_correlate_without_the_bar_holds_the_chart_back(tmp_path):
    feed = FakeFeed([WARM, *WINDOW_A])
    engine, telegram, clock = make(tmp_path, feed)
    engine.warm_up()

    feed.add(B0, only=("BTCUSDT", "SOLUSDT"))
    clock.now += 60
    early = engine.poll()
    feed.add(B0, only=("ETHUSDT",))
    clock.now += 60
    late = engine.poll()

    assert early == 0 and late == 1
    assert "3M vs ETH" in telegram.sent[0]


def test_run_forever_reports_repeated_feed_errors(tmp_path):
    feed = FakeFeed([WARM, *WINDOW_A])
    engine, telegram, clock = make(tmp_path, feed)
    feed.fail = True

    engine.run_forever(max_polls=3)

    assert telegram.sent[0].startswith("✅ po3bt live started · BTCUSDT 1m")
    assert telegram.sent[1] == "⚠ po3bt live: data errors (3 in a row): feed down"


def test_format_event_lists_the_other_timeframes(tmp_path):
    feed = FakeFeed([WARM, *WINDOW_A, B0])
    engine, _, _ = make(tmp_path, feed)
    engine.warm_up()
    pipeline = engine.pipelines[0]
    event = SmtEvent("new", "bear", ["3M"], ["ETH"], T0 + 180, T0 + 60, 100.0, T0 + 180, 101.0)

    text = format_event(pipeline.inst, "1m", event, pipeline.last, {"5m": ["10M", "D"], "1h": []})

    assert standing_cycles(pipeline.last, "bear") == ["3M"]
    assert standing_cycles(pipeline.last, "bull") == []
    assert text.splitlines()[-1] == "Also bearish on: 5m 10M+D"


def test_fmt_price_uses_the_ticks_decimals():
    assert fmt_price(2650.1234, 0.001) == "2650.123"
    assert fmt_price(1.084567, 0.00001) == "1.08457"
    assert fmt_price(21500.0, 1.0) == "21500"
