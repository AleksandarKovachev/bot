import copy
import json
import threading
import time
from pathlib import Path

import pytest
import requests

from po3bt.data.polymarket import (
    DATA_API_URL,
    FetchError,
    MalformedEvent,
    Market,
    PermanentFetchError,
    PolymarketClient,
    parse_event,
    slug_for,
    window_starts,
)

FIXTURE = Path(__file__).parent.parent / "fixtures" / "event_btc_5m_closed.json"
UP_TOKEN = "89615519879498832585230107173071052543664944792928234246121894106990170419252"

NY_DAY_START = 1793505600  # 2026-11-01 00:00 EDT, the fall-back day (25 hours)
NY_DAY_END = 1793595600  # 2026-11-02 00:00 EST
MISSING = object()  # a with_market value that deletes the key


@pytest.fixture
def event():
    return json.loads(FIXTURE.read_text())[0]


def with_market(event, **overrides):
    changed = copy.deepcopy(event)
    market = changed["markets"][0]
    market.update(overrides)
    for key in [key for key, value in overrides.items() if value is MISSING]:
        del market[key]
    return changed


class FakeTime:
    """Injected clock and sleep: sleeping advances the clock instantly."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class FakeSession:
    """Plays back queued responses (or raises queued exceptions) and records the calls."""

    def __init__(self, *outcomes, clock=None):
        self.outcomes = list(outcomes)
        self.calls = []
        self.times = []
        self._clock = clock

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": params, "headers": headers, "timeout": timeout})
        if self._clock is not None:
            self.times.append(self._clock())
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def make_client(session, fake_time, **kwargs):
    return PolymarketClient(session, sleep=fake_time.sleep, clock=fake_time.clock, **kwargs)


# slug_for


def test_slug_for_5m():
    assert slug_for("btc", "5m", 1792575000) == "btc-updown-5m-1792575000"


def test_slug_for_15m_other_asset():
    assert slug_for("sol", "15m", 1792575900) == "sol-updown-15m-1792575900"


def test_slug_for_1h():
    assert slug_for("btc", "1h", 1792576800) == "bitcoin-up-or-down-october-21-2026-6am-et"


@pytest.mark.parametrize(
    "asset, long_name", [("btc", "bitcoin"), ("eth", "ethereum"), ("sol", "solana")]
)
def test_slug_for_1h_long_asset_names(asset, long_name):
    assert slug_for(asset, "1h", 1792576800).startswith(f"{long_name}-up-or-down-")


def test_slug_for_1h_repeated_dst_hour_gives_the_same_slug():
    first_1am = slug_for("btc", "1h", 1793509200)  # 05:00Z, 1am EDT
    second_1am = slug_for("btc", "1h", 1793512800)  # 06:00Z, 1am EST

    assert first_1am == second_1am == "bitcoin-up-or-down-november-1-2026-1am-et"


def test_slug_for_1h_midnight_is_12am():
    assert slug_for("btc", "1h", NY_DAY_START) == "bitcoin-up-or-down-november-1-2026-12am-et"


def test_slug_for_1h_noon_is_12pm_and_day_has_no_leading_zero():
    noon_ny = 1792598400  # 2026-10-21 16:00Z = 12:00 EDT

    assert slug_for("eth", "1h", noon_ny) == "ethereum-up-or-down-october-21-2026-12pm-et"
    assert slug_for("eth", "1h", 1788667200) == "ethereum-up-or-down-september-6-2026-12am-et"


def test_slug_for_1h_afternoon_uses_12_hour_clock():
    assert slug_for("btc", "1h", 1792616400) == "bitcoin-up-or-down-october-21-2026-5pm-et"


def test_slug_for_xrp_5m():
    assert slug_for("xrp", "5m", 1793145300) == "xrp-updown-5m-1793145300"


def test_slug_for_doge_1h_uses_the_dogecoin_long_name():
    assert slug_for("doge", "1h", 1793142000) == "dogecoin-up-or-down-october-27-2026-7pm-et"


def test_slug_for_xrp_1h_uses_the_xrp_long_name():
    assert slug_for("xrp", "1h", 1793142000) == "xrp-up-or-down-october-27-2026-7pm-et"


def test_slug_for_unknown_asset_raises():
    with pytest.raises(ValueError):
        slug_for("ada", "5m", 1792575000)


@pytest.mark.parametrize("duration", ["1m", "4h", ""])
def test_slug_for_unknown_duration_raises(duration):
    with pytest.raises(ValueError):
        slug_for("btc", duration, 1792575000)


# window_starts


def test_window_starts_1h_covers_the_25_hour_dst_day():
    starts = window_starts("1h", NY_DAY_START, NY_DAY_END)

    assert len(starts) == 25
    assert starts[0] == NY_DAY_START
    assert starts[-1] == NY_DAY_END - 3600


def test_window_starts_1h_is_the_utc_top_of_hour_grid_half_open():
    assert window_starts("1h", 3600 * 10 + 1, 3600 * 13) == [3600 * 11, 3600 * 12]
    assert window_starts("1h", 3600 * 10, 3600 * 12) == [3600 * 10, 3600 * 11]


def test_window_starts_5m_rounds_start_up_to_the_grid():
    assert window_starts("5m", 1792575001, 1792575900) == [1792575300, 1792575600]
    assert window_starts("5m", 1792575000, 1792575600) == [1792575000, 1792575300]


def test_window_starts_15m_uses_900_second_grid():
    assert window_starts("15m", 1792575000, 1792577700) == [1792575000, 1792575900, 1792576800]


def test_window_starts_empty_range():
    assert window_starts("5m", 1792575000, 1792575000) == []


def test_window_starts_unknown_duration_raises():
    with pytest.raises(ValueError):
        window_starts("4h", 0, 3600)


# parse_event


def test_parse_event_closed_up_market(event):
    market = parse_event(event)

    assert market == Market(
        slug="btc-updown-5m-1792575000",
        condition_id="0xff5ea189e9cd8861d3cee9fcfd04ddf044a9bdfc8baae0a2b2d6e4bf1fd48cd3",
        up_token=UP_TOKEN,
        start_ts=1792575000,
        end_ts=1792575300,
        outcome=1,
        price_to_beat=83444.39981909789,
        final_price=83500.82281084979,
        fee_rate=0.07,
        fee_exponent=1.0,
        fees_enabled=True,
        fee_known=True,
    )


def test_parse_event_fee_fields(event):
    market = parse_event(event)

    assert market.fee_rate == 0.07
    assert market.fee_exponent == 1


def test_parse_event_outcome_down_when_prices_are_0_then_1(event):
    market = parse_event(with_market(event, outcomePrices='["0", "1"]'))

    assert market.outcome == 0


def test_parse_event_outcome_unresolved_when_prices_are_not_final(event):
    market = parse_event(with_market(event, outcomePrices='["0.5", "0.5"]'))

    assert market.outcome == -1


def test_parse_event_outcome_unresolved_when_market_not_closed(event):
    market = parse_event(with_market(event, closed=False))

    assert market.outcome == -1


def test_parse_event_outcome_unresolved_when_prices_missing(event):
    changed = copy.deepcopy(event)
    del changed["markets"][0]["outcomePrices"]

    assert parse_event(changed).outcome == -1


def test_parse_event_honours_outcome_order_when_down_comes_first(event):
    changed = with_market(
        event,
        outcomes='["Down", "Up"]',
        outcomePrices='["0", "1"]',
        clobTokenIds='["down-token", "up-token"]',
    )

    market = parse_event(changed)

    assert market.outcome == 1
    assert market.up_token == "up-token"


def test_parse_event_start_ts_comes_from_the_event_not_the_slug(event):
    changed = with_market(
        event, eventStartTime="2026-10-21T10:15:00Z", endDate="2026-10-21T11:15:00Z"
    )
    changed["slug"] = "bitcoin-up-or-down-october-21-2026-6am-et"

    market = parse_event(changed)

    assert market.start_ts == 1792577700
    assert market.end_ts == 1792581300


@pytest.mark.parametrize(
    "schedule",
    [{"rate": 0.07, "exponent": 1}, {"rate": None}, MISSING],
    ids=["schedule", "unreadable schedule", "no schedule"],
)
def test_parse_event_fees_disabled_is_a_known_zero_fee(event, schedule):
    market = parse_event(with_market(event, feesEnabled=False, feeSchedule=schedule))

    assert (market.fees_enabled, market.fee_known) == (False, True)
    assert (market.fee_rate, market.fee_exponent) == (0.0, 0.0)


@pytest.mark.parametrize("flag", [True, None, MISSING], ids=["true", "null", "missing"])
def test_parse_event_fees_enabled_or_null_with_a_schedule_charges_the_schedule(event, flag):
    schedule = {"rate": 0.072, "exponent": 2}

    market = parse_event(with_market(event, feesEnabled=flag, feeSchedule=schedule))

    assert (market.fees_enabled, market.fee_known) == (True, True)
    assert (market.fee_rate, market.fee_exponent) == (0.072, 2.0)


@pytest.mark.parametrize("flag", [True, None, MISSING], ids=["true", "null", "missing"])
@pytest.mark.parametrize("schedule", [MISSING, None, {}], ids=["missing", "null", "empty"])
def test_parse_event_fees_not_disabled_without_a_schedule_is_fee_unknown(event, flag, schedule):
    market = parse_event(with_market(event, feesEnabled=flag, feeSchedule=schedule))

    assert (market.fees_enabled, market.fee_known) == (False, False)
    assert (market.fee_rate, market.fee_exponent) == (None, None)


@pytest.mark.parametrize("flag", [True, None], ids=["true", "null"])
@pytest.mark.parametrize(
    "schedule",
    [
        {"exponent": 1},
        {"rate": None, "exponent": 1},
        {"rate": "high", "exponent": 1},
        {"rate": True, "exponent": 1},
        {"rate": [0.07], "exponent": 1},
        {"rate": "nan", "exponent": 1},
        {"rate": 0.07},
        {"rate": 0.07, "exponent": None},
        {"rate": 0.07, "exponent": "steep"},
    ],
    ids=[
        "rate missing", "rate null", "rate text", "rate boolean", "rate list", "rate nan",
        "exponent missing", "exponent null", "exponent text",
    ],
)  # fmt: skip
def test_parse_event_schedule_without_a_numeric_rate_and_exponent_is_fee_unknown(
    event, flag, schedule
):
    market = parse_event(with_market(event, feesEnabled=flag, feeSchedule=schedule))

    assert (market.fees_enabled, market.fee_known) == (False, False)
    assert (market.fee_rate, market.fee_exponent) == (None, None)


def test_parse_event_schedule_rate_may_be_a_decimal_string(event):
    market = parse_event(with_market(event, feeSchedule={"rate": "0.04", "exponent": 1}))

    assert (market.fees_enabled, market.fee_known) == (True, True)
    assert (market.fee_rate, market.fee_exponent) == (0.04, 1.0)


@pytest.mark.parametrize("flag", ["false", "true", 0, 1, [], {}])
def test_parse_event_fees_enabled_other_than_a_boolean_or_null_raises_malformed_event(event, flag):
    with pytest.raises(MalformedEvent):
        parse_event(with_market(event, feesEnabled=flag))


def test_parse_event_missing_metadata_gives_none_prices(event):
    changed = copy.deepcopy(event)
    del changed["eventMetadata"]

    market = parse_event(changed)

    assert market.price_to_beat is None
    assert market.final_price is None


def test_parse_event_partial_metadata(event):
    changed = copy.deepcopy(event)
    del changed["eventMetadata"]["finalPrice"]

    market = parse_event(changed)

    assert market.price_to_beat == 83444.39981909789
    assert market.final_price is None


@pytest.mark.parametrize("markets", [[], None])
def test_parse_event_without_markets_returns_none(event, markets):
    changed = copy.deepcopy(event)
    changed["markets"] = markets

    assert parse_event(changed) is None


@pytest.mark.parametrize(
    "outcome_prices",
    [
        "[]",
        '["1"]',
        '["1", "0", "0"]',
        "",
        "not json",
        "null",
        "5",
        '{"Up": 1}',
        '["a", "b"]',
        '["1", null]',
        '[["1"], "0"]',
        None,
    ],
)
def test_parse_event_malformed_outcome_prices_are_unresolved_not_a_crash(event, outcome_prices):
    market = parse_event(with_market(event, outcomePrices=outcome_prices))

    assert market.outcome == -1


@pytest.mark.parametrize("closed", ["false", "true", 1, None])
def test_parse_event_only_a_real_true_counts_as_closed(event, closed):
    assert parse_event(with_market(event, closed=closed)).outcome == -1


@pytest.mark.parametrize(
    "field", ["conditionId", "clobTokenIds", "eventStartTime", "endDate", "outcomes"]
)
def test_parse_event_none_structural_field_raises_malformed_event(event, field):
    with pytest.raises(MalformedEvent):
        parse_event(with_market(event, **{field: None}))


@pytest.mark.parametrize(
    "field", ["conditionId", "clobTokenIds", "eventStartTime", "endDate", "outcomes"]
)
def test_parse_event_missing_structural_key_raises_malformed_event(event, field):
    changed = copy.deepcopy(event)
    del changed["markets"][0][field]

    with pytest.raises(MalformedEvent):
        parse_event(changed)


@pytest.mark.parametrize(
    "overrides",
    [
        {"outcomes": '["Yes", "No"]'},
        {"outcomes": '["Up"]'},
        {"outcomes": '["Up", "Down", "Flat"]'},
        {"outcomes": "not json"},
        {"clobTokenIds": "not json"},
        {"clobTokenIds": "[]"},
        {"clobTokenIds": '["only-one"]', "outcomes": '["Down", "Up"]'},
        {"eventStartTime": "garbage"},
        {"endDate": ""},
        {"eventStartTime": "2026-10-21T09:30:00"},  # no timezone: never guess local time
    ],
)
def test_parse_event_unparseable_market_raises_malformed_event(event, overrides):
    with pytest.raises(MalformedEvent):
        parse_event(with_market(event, **overrides))


def test_parse_event_unparseable_metadata_raises_malformed_event(event):
    changed = copy.deepcopy(event)
    changed["eventMetadata"]["priceToBeat"] = "x"

    with pytest.raises(MalformedEvent):
        parse_event(changed)


def test_parse_event_event_without_slug_raises_malformed_event(event):
    changed = copy.deepcopy(event)
    del changed["slug"]

    with pytest.raises(MalformedEvent):
        parse_event(changed)


def test_parse_event_market_that_is_not_an_object_raises_malformed_event(event):
    changed = copy.deepcopy(event)
    changed["markets"] = ["oops"]

    with pytest.raises(MalformedEvent):
        parse_event(changed)


def test_malformed_event_is_a_value_error_naming_the_slug_and_cause(event):
    with pytest.raises(MalformedEvent, match="btc-updown-5m-1792575000") as excinfo:
        parse_event(with_market(event, eventStartTime="garbage"))

    assert isinstance(excinfo.value, ValueError)
    assert isinstance(excinfo.value.__cause__, ValueError)


# PolymarketClient: fetch_event / fetch_prices


def test_fetch_event_empty_list_returns_none():
    session = FakeSession(FakeResponse(200, []))

    result = make_client(session, FakeTime()).fetch_event("btc-updown-5m-1792575000")

    assert result is None


def test_fetch_event_returns_the_first_event_and_sends_the_request(event):
    session = FakeSession(FakeResponse(200, [event]))

    result = make_client(session, FakeTime()).fetch_event("btc-updown-5m-1792575000")

    assert result == event
    (call,) = session.calls
    assert call["url"] == "https://gamma-api.polymarket.com/events"
    assert call["params"] == {"slug": "btc-updown-5m-1792575000"}
    assert call["timeout"] == 30
    assert call["headers"]["User-Agent"]


def test_fetch_prices_returns_t_p_tuples():
    payload = {"history": [{"t": 1792575003, "p": 0.51}, {"t": 1792575065, "p": 0.55}]}
    session = FakeSession(FakeResponse(200, payload))

    result = make_client(session, FakeTime()).fetch_prices(UP_TOKEN, 1792575000, 1792575300)

    assert result == [(1792575003, 0.51), (1792575065, 0.55)]
    (call,) = session.calls
    assert call["url"] == "https://clob.polymarket.com/prices-history"
    assert call["params"] == {
        "market": UP_TOKEN,
        "startTs": 1792575000,
        "endTs": 1792575300,
        "fidelity": 1,
    }
    assert call["timeout"] == 30
    assert call["headers"]["User-Agent"]


def test_fetch_prices_empty_history():
    session = FakeSession(FakeResponse(200, {"history": []}))

    assert make_client(session, FakeTime()).fetch_prices(UP_TOKEN, 0, 60) == []


def test_default_session_is_a_requests_session():
    client = PolymarketClient()

    assert isinstance(client._session, requests.Session)


# PolymarketClient: retry and backoff


def test_retries_on_429_and_5xx_then_succeeds(event):
    session = FakeSession(
        FakeResponse(429),
        FakeResponse(503),
        FakeResponse(500),
        FakeResponse(200, [event]),
    )
    fake_time = FakeTime()

    result = make_client(session, fake_time).fetch_event("slug")

    assert result == event
    assert len(session.calls) == 4
    assert fake_time.sleeps == [1, 2, 4]


def test_retries_on_timeout_and_connection_error_then_succeeds():
    session = FakeSession(
        requests.exceptions.ReadTimeout("slow"),
        requests.exceptions.ConnectionError("reset"),
        FakeResponse(200, {"history": [{"t": 1, "p": 0.5}]}),
    )
    fake_time = FakeTime()

    result = make_client(session, fake_time).fetch_prices(UP_TOKEN, 0, 60)

    assert result == [(1, 0.5)]
    assert len(session.calls) == 3
    assert fake_time.sleeps == [1, 2]


BODY_READ_FAILURES = [
    requests.exceptions.ChunkedEncodingError("connection reset while reading the body"),
    requests.exceptions.ContentDecodingError("bad gzip stream"),
]


@pytest.mark.parametrize("dropped", BODY_READ_FAILURES)
def test_body_read_failures_are_retried_then_succeed(dropped, event):
    session = FakeSession(dropped, FakeResponse(200, [event]))
    fake_time = FakeTime()

    result = make_client(session, fake_time).fetch_event("slug")

    assert result == event
    assert len(session.calls) == 2
    assert fake_time.sleeps == [1]


@pytest.mark.parametrize("dropped", BODY_READ_FAILURES)
def test_body_read_failures_exhaust_into_fetch_error_chained_to_the_cause(dropped):
    session = FakeSession(*[dropped for _ in range(6)])
    fake_time = FakeTime()

    with pytest.raises(FetchError) as excinfo:
        make_client(session, fake_time).fetch_prices(UP_TOKEN, 0, 60)

    assert excinfo.value.__cause__ is dropped
    assert len(session.calls) == 6
    assert fake_time.sleeps == [1, 2, 4, 8, 16]


def test_retry_exhaustion_raises_fetch_error_after_the_full_backoff_sequence():
    session = FakeSession(*[FakeResponse(503) for _ in range(6)])
    fake_time = FakeTime()

    with pytest.raises(FetchError):
        make_client(session, fake_time).fetch_event("slug")

    assert len(session.calls) == 6
    assert fake_time.sleeps == [1, 2, 4, 8, 16]


def test_retry_exhaustion_on_timeouts_raises_fetch_error_chained_to_the_cause():
    timeout = requests.exceptions.ConnectTimeout("no route")
    session = FakeSession(*[timeout for _ in range(6)])
    fake_time = FakeTime()

    with pytest.raises(FetchError) as excinfo:
        make_client(session, fake_time).fetch_prices(UP_TOKEN, 0, 60)

    assert excinfo.value.__cause__ is timeout
    assert fake_time.sleeps == [1, 2, 4, 8, 16]


def test_retry_exhaustion_is_not_a_permanent_fetch_error():
    session = FakeSession(*[FakeResponse(429) for _ in range(6)])

    with pytest.raises(FetchError) as excinfo:
        make_client(session, FakeTime()).fetch_event("slug")

    assert not isinstance(excinfo.value, PermanentFetchError)


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_client_errors_raise_permanent_fetch_error_immediately(status):
    session = FakeSession(FakeResponse(status))
    fake_time = FakeTime()

    with pytest.raises(PermanentFetchError) as excinfo:
        make_client(session, fake_time).fetch_event("slug")

    assert isinstance(excinfo.value, FetchError)
    assert len(session.calls) == 1
    assert fake_time.sleeps == []


def test_invalid_json_body_raises_permanent_fetch_error_without_retrying():
    session = FakeSession(FakeResponse(200, ValueError("not json")))
    fake_time = FakeTime()

    with pytest.raises(PermanentFetchError):
        make_client(session, fake_time).fetch_event("slug")

    assert len(session.calls) == 1
    assert fake_time.sleeps == []


@pytest.mark.parametrize("payload", [None, {}, "events", 5, [1], ["event"], [None]])
def test_fetch_event_body_that_is_not_a_list_of_events_raises_permanent_fetch_error(payload):
    session = FakeSession(FakeResponse(200, payload))

    with pytest.raises(PermanentFetchError):
        make_client(session, FakeTime()).fetch_event("slug")

    assert len(session.calls) == 1


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        {},
        {"history": None},
        {"history": {}},
        {"history": "points"},
        {"history": [1]},
        {"history": [[1792575003, 0.51]]},
        {"history": [{"t": 1792575003}]},
        {"history": [{"p": 0.51}]},
        {"history": [{"t": "soon", "p": 0.51}]},
        {"history": [{"t": 1792575003, "p": None}]},
        {"history": [{"t": float("inf"), "p": 0.51}]},
    ],
)
def test_fetch_prices_body_without_a_history_of_points_raises_permanent_fetch_error(payload):
    session = FakeSession(FakeResponse(200, payload))

    with pytest.raises(PermanentFetchError):
        make_client(session, FakeTime()).fetch_prices(UP_TOKEN, 0, 60)

    assert len(session.calls) == 1


# PolymarketClient: rate limiting


def test_gamma_requests_are_throttled_to_max_rps():
    session = FakeSession(*[FakeResponse(200, []) for _ in range(4)])
    fake_time = FakeTime()
    client = make_client(session, fake_time, max_rps_gamma=2)

    for _ in range(4):
        client.fetch_event("slug")

    assert fake_time.sleeps == pytest.approx([0.5, 0.5, 0.5])  # no burst: only the 1st is free
    assert fake_time.now == pytest.approx(1.5)


def test_hosts_have_independent_rate_limits():
    session = FakeSession(
        FakeResponse(200, []),
        FakeResponse(200, {"history": []}),
        FakeResponse(200, []),
        FakeResponse(200, {"history": []}),
    )
    fake_time = FakeTime()
    client = make_client(session, fake_time, max_rps_gamma=1, max_rps_clob=2)

    client.fetch_event("slug")
    client.fetch_prices(UP_TOKEN, 0, 60)
    client.fetch_event("slug")
    client.fetch_prices(UP_TOKEN, 0, 60)

    assert fake_time.sleeps == pytest.approx([1.0])  # only the 2nd gamma call waits


def test_tokens_refill_as_time_passes():
    session = FakeSession(*[FakeResponse(200, []) for _ in range(3)])
    fake_time = FakeTime()
    client = make_client(session, fake_time, max_rps_gamma=1)

    client.fetch_event("slug")
    fake_time.now += 5
    client.fetch_event("slug")
    client.fetch_event("slug")

    assert fake_time.sleeps == pytest.approx([1.0])


@pytest.mark.parametrize("host, window_limit", [("gamma", 500), ("clob", 1000)])
def test_no_10_second_window_exceeds_70_percent_of_the_host_limit(host, window_limit):
    fake_time = FakeTime()
    payload = [] if host == "gamma" else {"history": []}
    session = FakeSession(*[FakeResponse(200, payload)] * (2 * window_limit), clock=fake_time.clock)
    client = make_client(session, fake_time)

    def fetch():
        if host == "gamma":
            client.fetch_event("slug")
        else:
            client.fetch_prices(UP_TOKEN, 0, 60)

    for _ in range(window_limit):  # 14.3 s of back-to-back requests at 70% of the limit
        fetch()
    fake_time.now += 120  # an idle spell must not bank a burst
    for _ in range(window_limit):
        fetch()

    times = session.times
    busiest = max(sum(1 for t in times if start <= t < start + 10 - 1e-6) for start in times)
    assert busiest <= 0.7 * window_limit


def test_threads_sharing_a_client_share_its_rate_limit():
    session = FakeSession(*[FakeResponse(200, []) for _ in range(20)])
    client = PolymarketClient(session, max_rps_gamma=100)

    def fetch_five():
        for _ in range(5):
            client.fetch_event("slug")

    threads = [threading.Thread(target=fetch_five) for _ in range(4)]
    started = time.monotonic()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(session.calls) == 20
    assert time.monotonic() - started >= 19 / 100 - 0.005  # only the first request is free


# fetch_trades


def trade(t, outcome="Up", side="BUY", price=0.5, size=10.0):
    return {"timestamp": t, "outcome": outcome, "side": side, "price": price, "size": size}


def test_fetch_trades_pages_until_older_than_since():
    session = FakeSession(
        FakeResponse(200, [trade(110, "Up"), trade(105, "Down")]),
        FakeResponse(200, [trade(101, "Up"), trade(95, "Up")]),
    )
    client = make_client(session, FakeTime())

    trades = client.fetch_trades("0xcond", 100, page_size=2)

    assert trades == [
        (101, 1, "BUY", 0.5, 10.0),
        (105, 0, "BUY", 0.5, 10.0),
        (110, 1, "BUY", 0.5, 10.0),
    ]
    assert len(session.calls) == 2
    assert [call["params"]["offset"] for call in session.calls] == [0, 2]
    assert all(call["params"]["takerOnly"] == "true" for call in session.calls)
    assert session.calls[0]["params"]["market"] == "0xcond"
    assert session.calls[0]["params"]["limit"] == 2
    assert session.calls[0]["url"] == DATA_API_URL


def test_fetch_trades_stops_on_a_short_or_empty_page():
    short = FakeSession(FakeResponse(200, [trade(110), trade(105), trade(104)]))
    empty = FakeSession(
        FakeResponse(200, [trade(110), trade(105)]),
        FakeResponse(200, []),
    )

    from_short = make_client(short, FakeTime()).fetch_trades("0xc", 0, page_size=5)
    from_empty = make_client(empty, FakeTime()).fetch_trades("0xc", 0, page_size=2)

    assert [row[0] for row in from_short] == [104, 105, 110]
    assert len(short.calls) == 1
    assert [row[0] for row in from_empty] == [105, 110]
    assert len(empty.calls) == 2


@pytest.mark.parametrize("bad", [trade(100, "Maybe"), {"timestamp": 100, "outcome": "Up"}])
def test_fetch_trades_rejects_an_unknown_outcome(bad):
    client = make_client(FakeSession(FakeResponse(200, [bad])), FakeTime())

    with pytest.raises(PermanentFetchError):
        client.fetch_trades("0xc", 0)


def test_fetch_trades_rejects_a_non_list_body():
    client = make_client(FakeSession(FakeResponse(200, {"error": "x"})), FakeTime())

    with pytest.raises(PermanentFetchError):
        client.fetch_trades("0xc", 0)


def test_fetch_trades_deep_offset_refusal_is_permanent():
    session = FakeSession(
        FakeResponse(200, [trade(110), trade(105)]),
        FakeResponse(400, {"error": "offset too deep"}),
    )
    client = make_client(session, FakeTime())

    with pytest.raises(PermanentFetchError):
        client.fetch_trades("0xc", 0, page_size=2)
