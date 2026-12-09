import pytest
import requests

from po3bt.live.feeds import BinanceFeed, Candle, FeedError, OandaFeed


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
