"""Live candle feeds: OANDA v20 (CFDs: metals, indices, FX) and Binance spot (crypto).

Both give closed and forming candles of one symbol at one timeframe, oldest first, with the bar
open in unix seconds. history() pages backwards for the warm-up, recent() polls the last few.
A feed raises FeedError for anything the engine should survive (network, HTTP, bad payload).
"""

import time
from collections.abc import Callable
from dataclasses import dataclass

import requests

from po3bt.data.binance import REST_URL as BINANCE_REST_URL

REQUEST_TIMEOUT_S = 20
RETRIES = 3
_RETRY_STATUS = {429, 500, 502, 503, 504}


@dataclass(frozen=True)
class Candle:
    ts: int  # bar open, unix seconds
    open: float
    high: float
    low: float
    close: float
    complete: bool


class FeedError(RuntimeError):
    """A feed could not deliver candles; the message says why, without any credential."""


def _get_json(
    session: requests.Session,
    url: str,
    params: dict,
    headers: dict | None,
    sleep: Callable[[float], None],
) -> object:
    # Retries throttling, server errors and network errors with a 1 s, 2 s back-off.
    for attempt in range(RETRIES):
        last = attempt == RETRIES - 1
        try:
            response = session.get(url, params=params, headers=headers, timeout=REQUEST_TIMEOUT_S)
        except requests.RequestException as exc:
            if last:
                raise FeedError(f"network error for {url}: {type(exc).__name__}") from None
            sleep(2**attempt)
            continue
        if response.status_code in _RETRY_STATUS and not last:
            sleep(2**attempt)
            continue
        if response.status_code != 200:
            raise FeedError(f"HTTP {response.status_code} for {url}: {response.text[:200]}")
        try:
            return response.json()
        except ValueError:
            raise FeedError(f"{url} returned no JSON") from None
    raise FeedError(f"{url}: no response")  # unreachable: the last attempt returns or raises


class OandaFeed:
    """OANDA v20 REST, mid prices. token is a practice (demo) or live API token."""

    name = "oanda"
    HOSTS = {
        "practice": "https://api-fxpractice.oanda.com",
        "live": "https://api-fxtrade.oanda.com",
    }
    GRANULARITY = {
        60: "M1", 300: "M5", 900: "M15", 1800: "M30", 3600: "H1", 14400: "H4", 86400: "D",
    }  # fmt: skip
    MAX_COUNT = 5000

    def __init__(
        self,
        token: str,
        env: str = "practice",
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if env not in self.HOSTS:
            raise ValueError(f"unknown OANDA env {env!r}, expected one of {list(self.HOSTS)}")
        self._base = self.HOSTS[env]
        self._headers = {"Authorization": f"Bearer {token}", "Accept-Datetime-Format": "UNIX"}
        self._session = session or requests.Session()
        self._sleep = sleep

    def _granularity(self, tf_secs: int) -> str:
        if tf_secs not in self.GRANULARITY:
            raise ValueError(
                f"OANDA has no {tf_secs} s candles, expected one of {list(self.GRANULARITY)}"
            )
        return self.GRANULARITY[tf_secs]

    def candles(
        self, symbol: str, tf_secs: int, count: int, to_ts: int | None = None
    ) -> list[Candle]:
        params = {
            "granularity": self._granularity(tf_secs),
            "price": "M",
            "count": min(count, self.MAX_COUNT),
        }
        if to_ts is not None:
            params["to"] = str(to_ts)
        url = f"{self._base}/v3/instruments/{symbol}/candles"
        return self._parse(url, _get_json(self._session, url, params, self._headers, self._sleep))

    @staticmethod
    def _parse(url: str, data) -> list[Candle]:
        out = []
        try:
            for row in data.get("candles", []):
                mid = row.get("mid")
                if not mid:
                    continue
                out.append(
                    Candle(
                        int(float(row["time"])),
                        float(mid["o"]),
                        float(mid["h"]),
                        float(mid["l"]),
                        float(mid["c"]),
                        bool(row.get("complete")),
                    )
                )
        except (AttributeError, KeyError, TypeError, ValueError):
            raise FeedError(f"{url} returned an unexpected candle payload") from None
        return out

    def between(self, symbol: str, tf_secs: int, start_ts: int, end_ts: int) -> list[Candle]:
        """The candles opening in [start_ts, end_ts), paged forwards MAX_COUNT at a time."""
        url = f"{self._base}/v3/instruments/{symbol}/candles"
        out: list[Candle] = []
        cursor = start_ts
        while cursor < end_ts:
            params = {
                "granularity": self._granularity(tf_secs),
                "price": "M",
                "from": str(cursor),
                "count": self.MAX_COUNT,
            }
            data = _get_json(self._session, url, params, self._headers, self._sleep)
            page = self._parse(url, data)
            page = [c for c in page if cursor <= c.ts < end_ts]
            if not page:
                break
            out.extend(page)
            cursor = page[-1].ts + tf_secs
        return out

    def history(self, symbol: str, tf_secs: int, bars: int) -> list[Candle]:
        """The last `bars` candles, paged backwards MAX_COUNT at a time."""
        out: list[Candle] = []
        to_ts = None
        while len(out) < bars:
            page = self.candles(symbol, tf_secs, bars - len(out), to_ts)
            if to_ts is not None:
                page = [c for c in page if c.ts < to_ts]
            if not page:
                break
            out = page + out
            to_ts = page[0].ts
        return out[-bars:]

    def recent(self, symbol: str, tf_secs: int, count: int = 10) -> list[Candle]:
        return self.candles(symbol, tf_secs, count)


class BinanceFeed:
    """Binance spot klines from the public market-data host (no key)."""

    name = "binance"
    INTERVAL = {
        60: "1m",
        180: "3m",
        300: "5m",
        900: "15m",
        1800: "30m",
        3600: "1h",
        14400: "4h",
        86400: "1d",
    }
    MAX_COUNT = 1000

    def __init__(
        self,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
    ):
        self._session = session or requests.Session()
        self._sleep = sleep
        self._clock = clock

    def candles(
        self, symbol: str, tf_secs: int, count: int, to_ts: int | None = None
    ) -> list[Candle]:
        """Up to `count` candles opening before to_ts (all up to now when None)."""
        if tf_secs not in self.INTERVAL:
            raise ValueError(
                f"Binance has no {tf_secs} s klines, expected one of {list(self.INTERVAL)}"
            )
        params = {
            "symbol": symbol,
            "interval": self.INTERVAL[tf_secs],
            "limit": min(count, self.MAX_COUNT),
        }
        if to_ts is not None:
            params["endTime"] = to_ts * 1000 - 1
        data = _get_json(self._session, BINANCE_REST_URL, params, None, self._sleep)
        now = self._clock()
        try:
            return [
                Candle(
                    int(row[0]) // 1000,
                    float(row[1]),
                    float(row[2]),
                    float(row[3]),
                    float(row[4]),
                    int(row[0]) // 1000 + tf_secs <= now,
                )
                for row in data
            ]
        except (IndexError, KeyError, TypeError, ValueError):
            raise FeedError(f"{BINANCE_REST_URL} returned an unexpected kline payload") from None

    def history(self, symbol: str, tf_secs: int, bars: int) -> list[Candle]:
        out: list[Candle] = []
        to_ts = None
        while len(out) < bars:
            page = self.candles(symbol, tf_secs, bars - len(out), to_ts)
            if not page:
                break
            out = page + out
            to_ts = page[0].ts
        return out[-bars:]

    def recent(self, symbol: str, tf_secs: int, count: int = 10) -> list[Candle]:
        return self.candles(symbol, tf_secs, count)
