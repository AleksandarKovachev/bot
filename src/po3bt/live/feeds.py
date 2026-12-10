"""Live candle feeds: OANDA v20, Binance spot, and MetaTrader 5.

Both give closed and forming candles of one symbol at one timeframe, oldest first, with the bar
open in unix seconds. history() pages backwards for the warm-up, recent() polls the last few.
A feed raises FeedError for anything the engine should survive (network, HTTP, bad payload).
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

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
    volume: float = 1.0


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


class MetaTrader5Feed:
    """Bars from the currently logged-in MetaTrader 5 desktop terminal (Windows)."""

    name = "mt5"
    TIMEFRAME_NAMES = {
        60: "TIMEFRAME_M1",
        300: "TIMEFRAME_M5",
        900: "TIMEFRAME_M15",
        1800: "TIMEFRAME_M30",
        3600: "TIMEFRAME_H1",
        14400: "TIMEFRAME_H4",
        86400: "TIMEFRAME_D1",
    }

    def __init__(
        self,
        terminal_path: str | None = None,
        mt5_module=None,
        clock: Callable[[], float] = time.time,
    ):
        if mt5_module is None:
            try:
                import MetaTrader5 as mt5_module
            except ImportError:
                raise FeedError(
                    "MetaTrader 5 feed needs the optional Windows package; run uv sync --extra mt5"
                ) from None
        self._mt5 = mt5_module
        self._clock = clock
        self._selected: set[str] = set()
        self._resolved: dict[str, str] = {}
        kwargs = {"path": terminal_path} if terminal_path else {}
        try:
            initialized = self._mt5.initialize(**kwargs)
        except Exception as exc:
            raise FeedError(f"MetaTrader 5 initialize failed: {type(exc).__name__}") from None
        if not initialized:
            raise FeedError(f"MetaTrader 5 initialize failed: {self._last_error()}")

    def _last_error(self) -> str:
        try:
            code, message = self._mt5.last_error()
            return f"{code}: {message}"
        except Exception:
            return "unknown terminal error"

    def _timeframe(self, tf_secs: int) -> int:
        name = self.TIMEFRAME_NAMES.get(tf_secs)
        if name is None:
            raise ValueError(
                f"MetaTrader 5 has no {tf_secs} s candles, expected one of "
                f"{list(self.TIMEFRAME_NAMES)}"
            )
        return getattr(self._mt5, name)

    def _select_symbol(self, symbol: str) -> str:
        actual = self._resolved.get(symbol)
        if actual is None:
            try:
                info = self._mt5.symbol_info(symbol)
                if info is not None:
                    actual = info.name
                else:
                    available = self._mt5.symbols_get()
                    matches = [
                        item.name for item in (available or ())
                        if item.name.casefold() == symbol.casefold()
                    ]
                    actual = matches[0] if len(matches) == 1 else None
            except Exception as exc:
                raise FeedError(f"MetaTrader 5 symbol lookup failed: {type(exc).__name__}") from None
            if actual is None:
                raise FeedError(
                    f"MetaTrader 5 cannot find {symbol!r}; check the exact broker symbol and login"
                )
            self._resolved[symbol] = actual
        if actual in self._selected:
            return actual
        try:
            selected = self._mt5.symbol_select(actual, True)
        except Exception as exc:
            raise FeedError(f"MetaTrader 5 symbol selection failed: {type(exc).__name__}") from None
        if not selected:
            raise FeedError(
                f"MetaTrader 5 cannot select {actual!r}; check the exact broker symbol and login "
                f"({self._last_error()})"
            )
        self._selected.add(actual)
        return actual

    def candles(
        self, symbol: str, tf_secs: int, count: int, to_ts: int | None = None
    ) -> list[Candle]:
        actual = self._select_symbol(symbol)
        timeframe = self._timeframe(tf_secs)
        try:
            if to_ts is None:
                rates = self._mt5.copy_rates_from_pos(actual, timeframe, 0, count)
            else:
                # MT5 treats the date as inclusive; subtract one second to keep history pages
                # strictly before the prior page's first candle.
                end = datetime.fromtimestamp(to_ts - 1, tz=timezone.utc)
                rates = self._mt5.copy_rates_from(actual, timeframe, end, count)
        except Exception as exc:
            raise FeedError(f"MetaTrader 5 candles failed: {type(exc).__name__}") from None
        if rates is None:
            raise FeedError(f"MetaTrader 5 returned no rates for {actual}: {self._last_error()}")
        now = self._clock()
        try:
            ordered = sorted(rates, key=lambda row: int(row["time"]))
            return [
                Candle(
                    int(row["time"]),
                    float(row["open"]),
                    float(row["high"]),
                    float(row["low"]),
                    float(row["close"]),
                    int(row["time"]) + tf_secs <= now,
                    float(row["tick_volume"]),
                )
                for row in ordered
            ]
        except (IndexError, KeyError, TypeError, ValueError):
            raise FeedError("MetaTrader 5 returned an unexpected candle payload") from None

    def history(self, symbol: str, tf_secs: int, bars: int) -> list[Candle]:
        return self.candles(symbol, tf_secs, bars)

    def recent(self, symbol: str, tf_secs: int, count: int = 10) -> list[Candle]:
        return self.candles(symbol, tf_secs, count)

    def between(self, symbol: str, tf_secs: int, start_ts: int, end_ts: int) -> list[Candle]:
        """The candles opening in [start_ts, end_ts), using UTC timestamps."""
        if start_ts >= end_ts:
            return []
        actual = self._select_symbol(symbol)
        timeframe = self._timeframe(tf_secs)
        start = datetime.fromtimestamp(start_ts, tz=timezone.utc)
        # MT5's range query includes its end date; filter below to keep it exclusive.
        end = datetime.fromtimestamp(end_ts, tz=timezone.utc)
        try:
            rates = self._mt5.copy_rates_range(actual, timeframe, start, end)
        except Exception as exc:
            raise FeedError(f"MetaTrader 5 candles failed: {type(exc).__name__}") from None
        if rates is None:
            raise FeedError(f"MetaTrader 5 returned no rates for {actual}: {self._last_error()}")
        now = self._clock()
        try:
            ordered = sorted(rates, key=lambda row: int(row["time"]))
            return [
                Candle(
                    int(row["time"]),
                    float(row["open"]),
                    float(row["high"]),
                    float(row["low"]),
                    float(row["close"]),
                    int(row["time"]) + tf_secs <= now,
                    float(row["tick_volume"]),
                )
                for row in ordered
                if start_ts <= int(row["time"]) < end_ts
            ]
        except (IndexError, KeyError, TypeError, ValueError):
            raise FeedError("MetaTrader 5 returned an unexpected candle payload") from None
