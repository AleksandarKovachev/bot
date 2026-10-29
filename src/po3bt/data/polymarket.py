import json
import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

import requests

from po3bt.timeutil import NY

GAMMA_URL = "https://gamma-api.polymarket.com/events"
CLOB_URL = "https://clob.polymarket.com/prices-history"
DATA_API_URL = "https://data-api.polymarket.com/trades"
TRADES_PAGE = 500

REQUEST_TIMEOUT_S = 30
USER_AGENT = "po3bt/0.1 (+polymarket backtester)"
BACKOFF_S = (1, 2, 4, 8, 16)  # waits before retry 1..5; the first attempt is not delayed
RETRYABLE_ERRORS = (
    requests.exceptions.Timeout,
    requests.exceptions.ConnectionError,
    requests.exceptions.ChunkedEncodingError,  # connection dropped while reading the body
    requests.exceptions.ContentDecodingError,
)

LONG_NAMES = {
    "btc": "bitcoin",
    "eth": "ethereum",
    "sol": "solana",
    "xrp": "xrp",
    "doge": "dogecoin",
}
WINDOW_S = {"5m": 300, "15m": 900, "1h": 3600}
MONTHS = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)  # fmt: skip


class FetchError(Exception):
    """A Polymarket request failed for good: a non-retryable status or retries exhausted."""


class PermanentFetchError(FetchError):
    """A request retrying cannot fix: a 4xx other than 429, or a 200 with an unexpected body."""


class MalformedEvent(ValueError):
    """A Gamma event that does not have the structure of an Up/Down market."""


@dataclass(frozen=True)
class Market:
    slug: str
    condition_id: str
    up_token: str
    start_ts: int
    end_ts: int
    outcome: int  # 1 Up, 0 Down, -1 unresolved
    price_to_beat: float | None
    final_price: float | None
    fee_rate: float | None  # None when fee_known is False
    fee_exponent: float | None
    fees_enabled: bool
    fee_known: bool  # False when fees are not disabled but the feeSchedule is missing or unusable


def window_seconds(duration: str) -> int:
    try:
        return WINDOW_S[duration]
    except KeyError:
        raise ValueError(f"unknown duration: {duration!r}") from None


def slug_for(asset: str, duration: str, start_ts: int) -> str:
    """Slug of the market of `asset` and `duration` whose window opens at `start_ts`.

    Hourly slugs carry the New York local hour, so the repeated 1am of the fall-back
    day yields the same slug twice.
    """
    if asset not in LONG_NAMES:
        raise ValueError(f"unknown asset: {asset!r}")
    window_seconds(duration)
    if duration != "1h":
        return f"{asset}-updown-{duration}-{start_ts}"
    local = datetime.fromtimestamp(start_ts, tz=NY)
    hour = local.hour % 12 or 12
    meridiem = "am" if local.hour < 12 else "pm"
    month = MONTHS[local.month - 1]
    return f"{LONG_NAMES[asset]}-up-or-down-{month}-{local.day}-{local.year}-{hour}{meridiem}-et"


def window_starts(duration: str, start_ts: int, end_ts: int) -> list[int]:
    """Window open times: the multiples of the window length in [start_ts, end_ts).

    New York offsets are whole hours, so every UTC top-of-hour is a New York top-of-hour
    and the hourly grid needs no timezone handling.
    """
    step = window_seconds(duration)
    first = -(-start_ts // step) * step
    return list(range(first, end_ts, step))


def _parse_iso_z(value: str) -> int:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError(f"timestamp without a timezone: {value!r}")
    return int(parsed.timestamp())


def _required_text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a non-empty string, got {value!r}")
    return value


def _optional_float(value: object) -> float | None:
    return None if value is None else float(value)


def _fee_number(value: object) -> float | None:
    # a finite number or decimal string ("0.04"), else None; true and false are not numbers
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _fees(market: dict) -> tuple[float | None, float | None, bool, bool]:
    # (fee_rate, fee_exponent, fees_enabled, fee_known). Only feesEnabled false is fee-free;
    # true or null charges the feeSchedule, and without one that has a numeric rate and
    # exponent the fee is unknown, never zero.
    flag = market.get("feesEnabled")
    if flag is not None and not isinstance(flag, bool):
        raise ValueError(f"feesEnabled must be true, false or null, got {flag!r}")
    if flag is False:
        return 0.0, 0.0, False, True
    schedule = market.get("feeSchedule")
    rate = exponent = None
    if schedule:
        rate = _fee_number(schedule.get("rate"))
        exponent = _fee_number(schedule.get("exponent"))
    if rate is None or exponent is None:
        return None, None, False, False
    return rate, exponent, True, True


def _outcome(market: dict, up_index: int) -> int:
    """1 Up, 0 Down, -1 for anything that is not a closed market with prices exactly 1 and 0."""
    if market.get("closed") is not True:
        return -1
    try:
        prices = [float(price) for price in json.loads(market["outcomePrices"])]
    except (KeyError, TypeError, ValueError):
        return -1
    if len(prices) != 2:
        return -1
    up, down = prices[up_index], prices[1 - up_index]
    if (up, down) == (1.0, 0.0):
        return 1
    if (up, down) == (0.0, 1.0):
        return 0
    return -1


def _build_market(event: dict, market: dict) -> Market:
    outcomes = json.loads(market["outcomes"])
    if sorted(outcomes) != ["Down", "Up"]:
        raise ValueError(f"not an Up/Down market: outcomes={outcomes!r}")
    up_index = outcomes.index("Up")
    metadata = event.get("eventMetadata") or {}
    fee_rate, fee_exponent, fees_enabled, fee_known = _fees(market)
    return Market(
        slug=_required_text(event["slug"], "slug"),
        condition_id=_required_text(market["conditionId"], "conditionId"),
        up_token=_required_text(json.loads(market["clobTokenIds"])[up_index], "up token"),
        start_ts=_parse_iso_z(market["eventStartTime"]),
        end_ts=_parse_iso_z(market["endDate"]),
        outcome=_outcome(market, up_index),
        price_to_beat=_optional_float(metadata.get("priceToBeat")),
        final_price=_optional_float(metadata.get("finalPrice")),
        fee_rate=fee_rate,
        fee_exponent=fee_exponent,
        fees_enabled=fees_enabled,
        fee_known=fee_known,
    )


def parse_event(event: dict) -> Market | None:
    """Build a Market from a Gamma event, or None when the event has no markets.

    An unresolved or oddly priced market gets outcome -1. An event whose structure cannot
    be read (missing or unparseable fields, no Up/Down outcomes) raises MalformedEvent,
    so a caller can skip and count it.
    """
    slug = event.get("slug")
    try:
        markets = event.get("markets") or []
        if not markets:
            return None
        return _build_market(event, markets[0])
    except (AttributeError, KeyError, IndexError, TypeError, ValueError) as exc:
        raise MalformedEvent(f"malformed event {slug!r}: {exc!r}") from exc


_TRADE_OUTCOMES = {"Up": 1, "Down": 0}


def _parse_trade(item: object, condition_id: str) -> tuple[int, int, str, float, float]:
    try:
        return (
            int(item["timestamp"]),
            _TRADE_OUTCOMES[item["outcome"]],
            str(item["side"]),
            float(item["price"]),
            float(item["size"]),
        )
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise PermanentFetchError(f"trades of {condition_id!r}: unreadable trade") from exc


class _TokenBucket:
    """Spaces requests at least 1/rate seconds apart.

    It holds at most one token, so an idle spell never banks a burst above the rate.
    """

    def __init__(
        self, rate: float, clock: Callable[[], float], sleep: Callable[[float], None]
    ) -> None:
        self._rate = rate
        self._clock = clock
        self._sleep = sleep
        self._tokens = 1.0
        self._last = clock()
        self._lock = threading.Lock()

    def acquire(self) -> None:
        with self._lock:
            now = self._clock()
            self._tokens = min(1.0, self._tokens + (now - self._last) * self._rate)
            self._last = now
            if self._tokens < 1.0:
                self._sleep((1.0 - self._tokens) / self._rate)
                self._tokens = 0.0
                self._last = self._clock()
            else:
                self._tokens -= 1.0


class PolymarketClient:
    def __init__(
        self,
        session: requests.Session | None = None,
        max_rps_gamma: float = 35,  # 70% of the documented 500 req/10s
        max_rps_clob: float = 70,  # 70% of 1000 req/10s
        max_rps_data: float = 10,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._session = session if session is not None else requests.Session()
        self._sleep = sleep
        self._gamma_bucket = _TokenBucket(max_rps_gamma, clock, sleep)
        self._clob_bucket = _TokenBucket(max_rps_clob, clock, sleep)
        self._data_bucket = _TokenBucket(max_rps_data, clock, sleep)

    def fetch_event(self, slug: str) -> dict | None:
        """The Gamma event with this slug, or None when no such event exists."""
        events = self._get_json(self._gamma_bucket, GAMMA_URL, {"slug": slug})
        if not isinstance(events, list) or (events and not isinstance(events[0], dict)):
            raise PermanentFetchError(f"events for {slug!r}: expected a list of events")
        return events[0] if events else None

    def fetch_prices(self, up_token: str, start_ts: int, end_ts: int) -> list[tuple[int, float]]:
        """The Up token's price points (unix seconds, price) in [start_ts, end_ts]."""
        params = {"market": up_token, "startTs": start_ts, "endTs": end_ts, "fidelity": 1}
        payload = self._get_json(self._clob_bucket, CLOB_URL, params)
        history = payload.get("history") if isinstance(payload, dict) else None
        if not isinstance(history, list):
            raise PermanentFetchError(f"prices of {up_token!r}: expected a history list")
        try:
            return [(int(point["t"]), float(point["p"])) for point in history]
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise PermanentFetchError(f"prices of {up_token!r}: unreadable point") from exc

    def fetch_trades(
        self, condition_id: str, since_ts: int, page_size: int = TRADES_PAGE
    ) -> list[tuple[int, int, str, float, float]]:
        """The taker trades (t, outcome 1 Up / 0 Down, side, price, size) with t >= since_ts.

        The Data API lists trades newest first, so pages are read until one is empty, short, or
        reaches back before since_ts. The result is sorted by t.
        """
        trades: list[tuple[int, int, str, float, float]] = []
        offset = 0
        while True:
            params = {
                "market": condition_id,
                "takerOnly": "true",
                "limit": page_size,
                "offset": offset,
            }
            page = self._get_json(self._data_bucket, DATA_API_URL, params)
            if not isinstance(page, list):
                raise PermanentFetchError(f"trades of {condition_id!r}: expected a list")
            rows = [_parse_trade(item, condition_id) for item in page]
            trades.extend(row for row in rows if row[0] >= since_ts)
            if len(rows) < page_size or min(row[0] for row in rows) < since_ts:
                break
            offset += page_size
        return sorted(trades, key=lambda row: row[0])

    def _get_json(self, bucket: _TokenBucket, url: str, params: dict) -> object:
        """GET url and decode the JSON body, retrying 429, 5xx and RETRYABLE_ERRORS.

        Waits BACKOFF_S between attempts, then raises FetchError once they are used up.
        Any other 4xx, or a body that is not JSON, raises PermanentFetchError at once.
        """
        reason = ""
        cause: Exception | None = None
        for delay in (None, *BACKOFF_S):
            if delay is not None:
                self._sleep(delay)
            bucket.acquire()
            try:
                response = self._session.get(
                    url,
                    params=params,
                    headers={"User-Agent": USER_AGENT},
                    timeout=REQUEST_TIMEOUT_S,
                )
            except RETRYABLE_ERRORS as exc:
                reason, cause = f"{type(exc).__name__}: {exc}", exc
                continue
            status = response.status_code
            if status == 429 or status >= 500:
                reason, cause = f"HTTP {status}", None
                continue
            if status >= 400:
                raise PermanentFetchError(f"GET {url} {params} failed: HTTP {status}")
            try:
                return response.json()
            except ValueError as exc:
                raise PermanentFetchError(f"GET {url} {params} returned invalid JSON") from exc
        attempts = len(BACKOFF_S) + 1
        message = f"GET {url} {params} failed after {attempts} attempts: {reason}"
        raise FetchError(message) from cause
