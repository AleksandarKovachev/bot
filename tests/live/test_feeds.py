import pytest
import requests

from po3bt.live.feeds import BinanceFeed, Candle, FeedError, MetaTrader5Feed, OandaFeed


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no JSON")
        return self._payload


class FakeSession:
    """Answers get() with the queued responses (or raises queued exceptions), recording calls."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": dict(params or {}), "headers": headers})
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def oanda_candle(ts, close, complete=True):
    mid = {"o": str(close - 1), "h": str(close + 2), "l": str(close - 2), "c": str(close)}
    return {"time": f"{ts}.000000000", "mid": mid, "complete": complete}


def kline(ts, close):
    prices = [str(close - 1), str(close + 2), str(close - 2), str(close)]
    return [ts * 1000, *prices, "1.0", ts * 1000 + 59999]


def test_oanda_candles_parse_mid_prices_and_unix_times():
    payload = {"candles": [oanda_candle(1800000000, 100.0), oanda_candle(1800000060, 101.0, False)]}
    session = FakeSession(FakeResponse(payload=payload))
    feed = OandaFeed("secret-token", session=session, sleep=lambda s: None)

    candles = feed.candles("XAU_USD", 60, 2)

    assert candles == [
        Candle(1800000000, 99.0, 102.0, 98.0, 100.0, True),
        Candle(1800000060, 100.0, 103.0, 99.0, 101.0, False),
    ]
    call = session.calls[0]
    assert call["url"] == "https://api-fxpractice.oanda.com/v3/instruments/XAU_USD/candles"
    assert call["params"] == {"granularity": "M1", "price": "M", "count": 2}
    assert call["headers"]["Accept-Datetime-Format"] == "UNIX"


def test_oanda_history_pages_backwards_without_repeating_a_bar():
    pages = [
        [oanda_candle(1800000000 + 60 * m, 100.0 + m) for m in range(3, 6)],
        [oanda_candle(1800000000 + 60 * m, 100.0 + m) for m in range(0, 4)],  # 3 again: "to"
    ]
    session = FakeSession(*(FakeResponse(payload={"candles": page}) for page in pages))
    feed = OandaFeed("t", session=session, sleep=lambda s: None)

    candles = feed.history("XAU_USD", 60, 6)

    assert [c.ts for c in candles] == [1800000000 + 60 * m for m in range(6)]
    assert session.calls[1]["params"]["to"] == str(1800000000 + 180)


def test_oanda_between_pages_forwards_and_cuts_at_the_end():
    start = 1800000000
    pages = [
        [oanda_candle(start + 60 * m, 100.0 + m) for m in range(0, 3)],
        [oanda_candle(start + 60 * m, 100.0 + m) for m in range(3, 6)],  # 5 is past the end
    ]
    session = FakeSession(*(FakeResponse(payload={"candles": page}) for page in pages))
    feed = OandaFeed("t", session=session, sleep=lambda s: None)
    feed.MAX_COUNT = 3

    candles = feed.between("XAU_USD", 60, start, start + 300)

    assert [c.ts for c in candles] == [start + 60 * m for m in range(5)]
    assert [call["params"]["from"] for call in session.calls] == [str(start), str(start + 180)]
    assert session.calls[0]["params"]["count"] == 3


def test_oanda_between_stops_when_a_page_has_nothing_in_range():
    start = 1800000000
    later = {"candles": [oanda_candle(start + 3600, 100.0)]}
    session = FakeSession(FakeResponse(payload=later))
    feed = OandaFeed("t", session=session, sleep=lambda s: None)

    candles = feed.between("XAU_USD", 60, start, start + 600)

    assert candles == [] and len(session.calls) == 1


def test_oanda_retries_throttling_then_raises_without_the_token():
    sleeps = []
    session = FakeSession(FakeResponse(429), FakeResponse(503), FakeResponse(401, text="bad token"))
    feed = OandaFeed("secret-token", session=session, sleep=sleeps.append)

    with pytest.raises(FeedError) as error:
        feed.candles("XAU_USD", 60, 1)

    assert sleeps == [1, 2]
    assert "HTTP 401" in str(error.value)
    assert "secret-token" not in str(error.value)


def test_oanda_network_error_becomes_feed_error():
    session = FakeSession(*(requests.ConnectionError("down") for _ in range(3)))
    feed = OandaFeed("t", session=session, sleep=lambda s: None)

    with pytest.raises(FeedError, match="network error"):
        feed.recent("XAU_USD", 60)


def test_oanda_rejects_an_unknown_timeframe_and_env():
    with pytest.raises(ValueError, match="no 180 s"):
        OandaFeed("t", session=FakeSession()).candles("XAU_USD", 180, 1)
    with pytest.raises(ValueError, match="env"):
        OandaFeed("t", env="demo")


def test_binance_candles_mark_the_forming_bar_incomplete():
    payload = [kline(1800000000, 100.0), kline(1800000060, 101.0)]
    session = FakeSession(FakeResponse(payload=payload))
    feed = BinanceFeed(session=session, sleep=lambda s: None, clock=lambda: 1800000100)

    candles = feed.candles("BTCUSDT", 60, 2, to_ts=1800000120)

    assert candles == [
        Candle(1800000000, 99.0, 102.0, 98.0, 100.0, True),
        Candle(1800000060, 100.0, 103.0, 99.0, 101.0, False),
    ]
    assert session.calls[0]["params"] == {
        "symbol": "BTCUSDT", "interval": "1m", "limit": 2, "endTime": 1800000120 * 1000 - 1,
    }  # fmt: skip


def test_binance_history_pages_back_by_end_time():
    pages = [
        [kline(1800000000 + 60 * m, 1.0) for m in range(2, 4)],
        [kline(1800000000 + 60 * m, 1.0) for m in range(2)],
    ]
    session = FakeSession(*(FakeResponse(payload=page) for page in pages))
    feed = BinanceFeed(session=session, sleep=lambda s: None, clock=lambda: 1900000000)

    candles = feed.history("BTCUSDT", 60, 4)

    assert [c.ts for c in candles] == [1800000000 + 60 * m for m in range(4)]
    assert session.calls[1]["params"]["endTime"] == (1800000000 + 120) * 1000 - 1


def test_binance_bad_payload_becomes_feed_error():
    session = FakeSession(FakeResponse(payload=[["x"]]))

    with pytest.raises(FeedError, match="unexpected kline payload"):
        BinanceFeed(session=session).candles("BTCUSDT", 60, 1)


class FakeMt5:
    """The MetaTrader5 module's calls the feed makes, with server-clock bar times."""

    TIMEFRAME_M1 = 1

    def __init__(self, rows):
        self.rows = rows
        self.ranges = []

    def initialize(self, **kwargs):
        return True

    def symbol_info(self, symbol):
        return type("Info", (), {"name": symbol})()

    def symbol_select(self, symbol, enable):
        return True

    def copy_rates_from_pos(self, symbol, timeframe, start, count):
        return self.rows[-count:]

    def copy_rates_range(self, symbol, timeframe, start, end):
        self.ranges.append((int(start.timestamp()), int(end.timestamp())))
        return self.rows


def server_row(server_ts, price=100.0):
    return {"time": server_ts, "open": price, "high": price, "low": price, "close": price,
            "tick_volume": 5}  # fmt: skip


# The NY cash open, 09:30 NY, on the Vantage server clock (New York + 7 h) shown as UTC.
SERVER_1630_WINTER = 1_796_142_600  # 2026-12-01 16:30 "UTC" = 09:30 EST = 14:30 UTC
UTC_1430_WINTER = SERVER_1630_WINTER - 2 * 3600
SERVER_1630_SUMMER = 1_788_280_200  # 2026-09-01 16:30 "UTC" = 09:30 EDT = 13:30 UTC
UTC_1330_SUMMER = SERVER_1630_SUMMER - 3 * 3600


def test_mt5_bar_times_on_the_new_york_plus_7_server_clock_become_utc():
    mt5 = FakeMt5([server_row(SERVER_1630_WINTER), server_row(SERVER_1630_SUMMER)])
    feed = MetaTrader5Feed(mt5_module=mt5, clock=lambda: 2_000_000_000)

    candles = feed.recent("NAS100ft", 60, 2)

    assert sorted(c.ts for c in candles) == [UTC_1330_SUMMER, UTC_1430_WINTER]
    assert all(c.complete for c in candles) and candles[0].volume == 5.0


def test_mt5_between_asks_the_server_range_and_keeps_utc_bars_inside_it():
    mt5 = FakeMt5([server_row(SERVER_1630_WINTER), server_row(SERVER_1630_WINTER + 60)])
    feed = MetaTrader5Feed(mt5_module=mt5, clock=lambda: 2_000_000_000)

    candles = feed.between("NAS100ft", 60, UTC_1430_WINTER, UTC_1430_WINTER + 60)

    assert [c.ts for c in candles] == [UTC_1430_WINTER]
    assert mt5.ranges == [(SERVER_1630_WINTER, SERVER_1630_WINTER + 60)]


def test_mt5_a_utc_server_clock_is_left_alone_and_a_bad_clock_is_refused():
    mt5 = FakeMt5([server_row(SERVER_1630_WINTER)])
    utc_feed = MetaTrader5Feed(mt5_module=mt5, clock=lambda: 2_000_000_000, server_clock="utc")

    assert [c.ts for c in utc_feed.recent("NAS100ft", 60, 1)] == [SERVER_1630_WINTER]
    with pytest.raises(ValueError, match="server_clock"):
        MetaTrader5Feed(mt5_module=mt5, server_clock="gmt+2")
