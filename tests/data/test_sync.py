import copy
import json
import os
import random
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

from po3bt.data import store, sync
from po3bt.data.polymarket import (
    WINDOW_S,
    FetchError,
    PermanentFetchError,
    parse_event,
    slug_for,
    window_starts,
)
from po3bt.data.sync import (
    SyncReport,
    TradesReport,
    main,
    sync_binance,
    sync_polymarket,
    sync_trades,
)

from po3bt.stats.features import warmup_s

FIXTURE = Path(__file__).parent.parent / "fixtures" / "event_btc_5m_closed.json"

START = 1792575000  # 2026-10-21 09:30Z, a multiple of 300
FIVE_MIN = 300
HOUR = 3600
NY_DAY_START = 1793505600  # 2026-11-01 00:00 EDT, the fall-back day (25 hours)
NY_DAY_END = 1793595600  # 2026-11-02 00:00 EST


def iso(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_event(slug, start_ts, length_s, resolved=True):
    event = copy.deepcopy(json.loads(FIXTURE.read_text())[0])
    event["slug"] = slug
    market = event["markets"][0]
    market["conditionId"] = f"0x{slug}"
    market["clobTokenIds"] = json.dumps([f"up-{slug}", f"down-{slug}"])
    market["eventStartTime"] = iso(start_ts)
    market["endDate"] = iso(start_ts + length_s)
    market["closed"] = resolved
    market["outcomePrices"] = json.dumps(["1", "0"] if resolved else ["0.5", "0.5"])
    return event


class FakeClient:
    """Serves canned events and prices; records every call.

    A slug in fail_once raises FetchError on its first fetch, one in refuse raises
    PermanentFetchError on every fetch.
    """

    def __init__(self, events, price_value=0.5, fail_once=(), refuse=()):
        self.events = events
        self.price_value = price_value
        self.fail_once = set(fail_once)
        self.refuse = set(refuse)
        self.event_calls = []
        self.price_calls = []

    def fetch_event(self, slug):
        self.event_calls.append(slug)
        if slug in self.fail_once:
            self.fail_once.discard(slug)
            raise FetchError(f"boom {slug}")
        if slug in self.refuse:
            raise PermanentFetchError(f"HTTP 404 {slug}")
        return self.events.get(slug)

    def fetch_prices(self, up_token, start_ts, end_ts):
        self.price_calls.append((up_token, start_ts, end_ts))
        return [(start_ts + 60, self.price_value), (start_ts + 120, self.price_value + 0.1)]


def five_minute_events(count=3, resolved=True):
    starts = [START + FIVE_MIN * i for i in range(count)]
    return starts, {
        slug_for("btc", "5m", ts): make_event(slug_for("btc", "5m", ts), ts, FIVE_MIN, resolved)
        for ts in starts
    }


def run_sync(client, tmp_path, starts, duration="5m", end_ts=None, **kwargs):
    return sync_polymarket(
        "btc",
        duration,
        starts[0],
        end_ts if end_ts is not None else starts[-1] + 1,
        tmp_path,
        client,
        **kwargs,
    )


def test_second_sync_skips_stored_resolved_markets(tmp_path):
    starts, events = five_minute_events(3)
    client = FakeClient(events)

    first = run_sync(client, tmp_path, starts)
    calls_after_first = len(client.event_calls)
    second = run_sync(client, tmp_path, starts)

    assert first == SyncReport(fetched=3, skipped_existing=0, missing=0, unresolved=0, malformed=0)
    assert second == SyncReport(fetched=0, skipped_existing=3, missing=0, unresolved=0, malformed=0)
    assert len(client.event_calls) == calls_after_first
    markets = store.load_markets(tmp_path, "btc", "5m")
    assert sorted(markets.slug) == sorted(events)
    assert markets.slug.is_unique


def test_store_columns_and_paths(tmp_path):
    starts, events = five_minute_events(2)

    run_sync(FakeClient(events), tmp_path, starts)

    assert store.markets_path(tmp_path, "btc", "5m") == (
        tmp_path / "polymarket" / "btc_5m" / "markets.parquet"
    )
    assert store.prices_path(tmp_path, "btc", "5m") == (
        tmp_path / "polymarket" / "btc_5m" / "prices.parquet"
    )
    markets = store.load_markets(tmp_path, "btc", "5m")
    assert list(markets.columns) == [
        "slug", "condition_id", "up_token", "start_ts", "end_ts", "outcome",
        "price_to_beat", "final_price", "fee_rate", "fee_exponent", "fees_enabled", "fee_known",
    ]  # fmt: skip
    slug = slug_for("btc", "5m", START)
    first = markets.set_index("slug").loc[slug]
    assert first.up_token == f"up-{slug}"
    assert (first.start_ts, first.end_ts, first.outcome) == (START, START + FIVE_MIN, 1)
    assert first.fee_rate == 0.07 and bool(first.fees_enabled) and bool(first.fee_known)
    prices = store.load_prices(tmp_path, "btc", "5m")
    assert list(prices.columns) == ["slug", "t", "p_up"]
    assert len(prices) == 4


def test_prices_are_fetched_around_the_window(tmp_path):
    starts, events = five_minute_events(2)
    client = FakeClient(events)

    run_sync(client, tmp_path, starts)

    slug = slug_for("btc", "5m", START)
    assert (f"up-{slug}", START - 300, START + FIVE_MIN + 60) in client.price_calls


def test_missing_event_is_counted_and_not_stored(tmp_path):
    starts, events = five_minute_events(3)
    gone = slug_for("btc", "5m", starts[1])
    events[gone] = None

    report = run_sync(FakeClient(events), tmp_path, starts)

    assert (report.fetched, report.missing) == (2, 1)
    assert gone not in set(store.load_markets(tmp_path, "btc", "5m").slug)
    assert gone not in set(store.load_prices(tmp_path, "btc", "5m").slug)


def test_event_without_markets_is_counted_missing(tmp_path):
    starts, events = five_minute_events(2)
    events[slug_for("btc", "5m", starts[0])]["markets"] = []

    report = run_sync(FakeClient(events), tmp_path, starts)

    assert (report.fetched, report.missing, report.malformed) == (1, 1, 0)


def test_malformed_event_is_skipped_and_counted(tmp_path):
    starts, events = five_minute_events(3)
    bad = slug_for("btc", "5m", starts[1])
    del events[bad]["markets"][0]["conditionId"]

    report = run_sync(FakeClient(events), tmp_path, starts)

    assert (report.fetched, report.malformed, report.missing) == (2, 1, 0)
    assert bad not in set(store.load_markets(tmp_path, "btc", "5m").slug)


def test_fetch_error_aborts_after_flush_and_rerun_resumes_without_duplicates(tmp_path):
    starts, events = five_minute_events(3)
    failing = slug_for("btc", "5m", starts[1])
    client = FakeClient(events, fail_once=[failing])

    with pytest.raises(FetchError):
        run_sync(client, tmp_path, starts)

    stored = store.load_markets(tmp_path, "btc", "5m")
    assert list(stored.slug) == [slug_for("btc", "5m", starts[0])]
    report = run_sync(client, tmp_path, starts)

    assert (report.fetched, report.skipped_existing) == (2, 1)
    markets = store.load_markets(tmp_path, "btc", "5m")
    prices = store.load_prices(tmp_path, "btc", "5m")
    assert sorted(markets.slug) == sorted(events)
    assert markets.slug.is_unique
    assert not prices.duplicated(subset=["slug", "t"]).any()
    assert len(prices) == 6


def test_fetch_error_in_prices_stores_nothing_for_that_market(tmp_path):
    starts, events = five_minute_events(2)

    class PriceFailsClient(FakeClient):
        def fetch_prices(self, up_token, start_ts, end_ts):
            if start_ts + 300 == starts[1]:
                raise FetchError("prices down")
            return super().fetch_prices(up_token, start_ts, end_ts)

    with pytest.raises(FetchError):
        run_sync(PriceFailsClient(events), tmp_path, starts)

    assert list(store.load_markets(tmp_path, "btc", "5m").slug) == [slug_for("btc", "5m", START)]
    assert set(store.load_prices(tmp_path, "btc", "5m").slug) == {slug_for("btc", "5m", START)}


def test_permanent_fetch_error_skips_the_slug_and_the_rerun_retries_it(tmp_path):
    starts, events = five_minute_events(3)
    refused = slug_for("btc", "5m", starts[1])

    report = run_sync(FakeClient(events, refuse=[refused]), tmp_path, starts)

    assert report == SyncReport(fetched=2, skipped_existing=0, missing=0, unresolved=0, failed=1)
    assert refused not in set(store.load_markets(tmp_path, "btc", "5m").slug)
    assert refused not in set(store.load_prices(tmp_path, "btc", "5m").slug)
    client = FakeClient(events)
    rerun = run_sync(client, tmp_path, starts)
    assert client.event_calls == [refused]
    assert (rerun.fetched, rerun.skipped_existing, rerun.failed) == (1, 2, 0)


def test_permanent_fetch_error_in_prices_is_failed_and_stores_nothing_for_that_market(tmp_path):
    starts, events = five_minute_events(3)

    class PricesRefusedClient(FakeClient):
        def fetch_prices(self, up_token, start_ts, end_ts):
            if start_ts + 300 == starts[1]:
                raise PermanentFetchError("prices body without a history list")
            return super().fetch_prices(up_token, start_ts, end_ts)

    report = run_sync(PricesRefusedClient(events), tmp_path, starts)

    refused = slug_for("btc", "5m", starts[1])
    assert (report.fetched, report.failed) == (2, 1)
    assert refused not in set(store.load_markets(tmp_path, "btc", "5m").slug)
    assert refused not in set(store.load_prices(tmp_path, "btc", "5m").slug)


def without_fee_schedule(event):
    del event["markets"][0]["feeSchedule"]
    return event


def fee_free(event):
    event["markets"][0]["feesEnabled"] = False
    return event


def test_markets_charging_fees_without_a_schedule_are_stored_as_fee_unknown(tmp_path):
    starts, events = five_minute_events(3)
    unknown = [slug_for("btc", "5m", ts) for ts in starts[:2]]
    for slug in unknown:
        without_fee_schedule(events[slug])

    report = run_sync(FakeClient(events), tmp_path, starts)

    assert (report.fetched, report.fee_unknown, report.fee_suspect) == (3, 2, 0)
    stored = store.load_markets(tmp_path, "btc", "5m").set_index("slug")
    assert list(stored.loc[unknown, "fee_known"]) == [False, False]
    assert stored.loc[unknown, ["fee_rate", "fee_exponent"]].isna().all().all()
    assert bool(stored.loc[slug_for("btc", "5m", starts[2]), "fee_known"])


@pytest.mark.parametrize(
    "duration, launch_ts", [("15m", 1767571200), ("5m", 1770854400), ("1h", 1772755200)]
)
def test_fee_free_markets_from_the_durations_fee_launch_on_are_fee_suspect(
    tmp_path, duration, launch_ts
):
    step = WINDOW_S[duration]
    starts = [launch_ts - step, launch_ts, launch_ts + step]
    events = {}
    for ts in starts:
        slug = slug_for("btc", duration, ts)
        events[slug] = fee_free(make_event(slug, ts, step))

    report = run_sync(FakeClient(events), tmp_path, starts, duration=duration)

    assert (report.fetched, report.fee_suspect, report.fee_unknown) == (3, 2, 0)


def test_markets_charging_fees_after_the_launch_are_not_fee_suspect(tmp_path):
    starts, events = five_minute_events(3)

    report = run_sync(FakeClient(events), tmp_path, starts)

    assert (report.fetched, report.fee_suspect, report.fee_unknown) == (3, 0, 0)


def test_unresolved_stored_market_is_refetched_and_replaced(tmp_path):
    starts, unresolved_events = five_minute_events(3, resolved=False)
    first = run_sync(FakeClient(unresolved_events, price_value=0.5), tmp_path, starts)
    assert (first.fetched, first.unresolved) == (3, 3)
    assert set(store.load_markets(tmp_path, "btc", "5m").outcome) == {-1}

    _, resolved_events = five_minute_events(3, resolved=True)
    client = FakeClient(resolved_events, price_value=0.9)
    second = run_sync(client, tmp_path, starts)

    assert second == SyncReport(fetched=3, skipped_existing=0, missing=0, unresolved=0, malformed=0)
    markets = store.load_markets(tmp_path, "btc", "5m")
    prices = store.load_prices(tmp_path, "btc", "5m")
    assert markets.slug.is_unique and set(markets.outcome) == {1}
    assert not prices.duplicated(subset=["slug", "t"]).any()
    assert len(prices) == 6 and prices.p_up.min() == 0.9


def test_mixed_resolved_and_unresolved_only_refetches_the_unresolved(tmp_path):
    starts, events = five_minute_events(3)
    late = slug_for("btc", "5m", starts[2])
    events[late] = make_event(late, starts[2], FIVE_MIN, resolved=False)
    run_sync(FakeClient(events), tmp_path, starts)
    events[late] = make_event(late, starts[2], FIVE_MIN, resolved=True)
    client = FakeClient(events)

    report = run_sync(client, tmp_path, starts)

    assert (report.fetched, report.skipped_existing) == (1, 2)
    assert client.event_calls == [late]
    assert set(store.load_markets(tmp_path, "btc", "5m").outcome) == {1}


def test_dst_repeated_hour_is_fetched_and_stored_once(tmp_path):
    starts = window_starts("1h", NY_DAY_START, NY_DAY_END)
    assert len(starts) == 25 and len({slug_for("btc", "1h", ts) for ts in starts}) == 24
    events = {
        slug_for("btc", "1h", ts): make_event(slug_for("btc", "1h", ts), ts, HOUR) for ts in starts
    }
    client = FakeClient(events)

    report = sync_polymarket("btc", "1h", NY_DAY_START, NY_DAY_END, tmp_path, client)

    assert (report.fetched, report.missing) == (24, 0)
    assert len(client.event_calls) == 24 and len(set(client.event_calls)) == 24
    assert store.load_markets(tmp_path, "btc", "1h").slug.is_unique


def test_batches_flush_every_batch_size_slugs(tmp_path, monkeypatch):
    monkeypatch.setattr(sync, "BATCH_SIZE", 2)
    starts, events = five_minute_events(5)
    flushed = []
    real_save = store.save_markets

    def spy(cache_dir, asset, duration, frame):
        flushed.append(len(frame))
        real_save(cache_dir, asset, duration, frame)

    monkeypatch.setattr(store, "save_markets", spy)

    run_sync(FakeClient(events), tmp_path, starts)

    assert flushed == [2, 4, 5]


def test_progress_is_reported_after_each_batch_is_stored(tmp_path, monkeypatch):
    monkeypatch.setattr(sync, "BATCH_SIZE", 2)
    starts, events = five_minute_events(5)
    seen = []

    def progress(done, total):
        seen.append((done, total, len(store.load_markets(tmp_path, "btc", "5m"))))

    run_sync(FakeClient(events), tmp_path, starts, progress=progress)

    assert seen == [(2, 5, 2), (4, 5, 4), (5, 5, 5)]


def test_progress_counts_only_the_slugs_left_to_fetch(tmp_path):
    starts, events = five_minute_events(3)
    run_sync(FakeClient(events), tmp_path, starts[:1])
    seen = []

    run_sync(FakeClient(events), tmp_path, starts, progress=lambda *call: seen.append(call))

    assert seen == [(2, 2)]


def test_progress_reports_done_when_every_slug_is_already_stored(tmp_path):
    starts, events = five_minute_events(3)
    run_sync(FakeClient(events), tmp_path, starts)
    seen = []

    run_sync(FakeClient(events), tmp_path, starts, progress=lambda *call: seen.append(call))

    assert seen == [(0, 0)]


class SlowClient(FakeClient):
    """A FakeClient whose every call takes a random few milliseconds, from any thread."""

    def __init__(self, events, seed, **kwargs):
        super().__init__(events, **kwargs)
        self._random = random.Random(seed)
        self._lock = threading.Lock()

    def _pause(self):
        with self._lock:
            delay = self._random.uniform(0, 0.004)
        time.sleep(delay)

    def fetch_event(self, slug):
        self._pause()
        return super().fetch_event(slug)

    def fetch_prices(self, up_token, start_ts, end_ts):
        self._pause()
        return super().fetch_prices(up_token, start_ts, end_ts)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_concurrent_fetches_store_every_slug_once_with_its_own_prices(tmp_path, monkeypatch, seed):
    monkeypatch.setattr(sync, "BATCH_SIZE", 7)
    starts, events = five_minute_events(60)
    slugs = [slug_for("btc", "5m", ts) for ts in starts]
    events[slugs[10]] = None
    del events[slugs[20]]["markets"][0]["conditionId"]
    client = SlowClient(events, seed, refuse=[slugs[30]])
    seen = []

    report = run_sync(client, tmp_path, starts, progress=lambda *call: seen.append(call))

    assert report == SyncReport(
        fetched=57, skipped_existing=0, missing=1, unresolved=0, malformed=1, failed=1
    )
    assert sorted(client.event_calls) == sorted(slugs)
    stored = [slug for slug in slugs if slug not in (slugs[10], slugs[20], slugs[30])]
    markets = store.load_markets(tmp_path, "btc", "5m")
    assert list(markets.slug) == stored
    prices = store.load_prices(tmp_path, "btc", "5m")
    assert len(prices) == 2 * 57 and not prices.duplicated(subset=["slug", "t"]).any()
    first_point = prices.groupby("slug")["t"].min()
    expected_first = markets.set_index("slug")["start_ts"] - 300 + 60
    pd.testing.assert_series_equal(
        first_point.sort_index(), expected_first.sort_index(), check_names=False
    )
    dones = [done for done, _ in seen]
    assert dones == sorted(set(dones)) and dones[-1] == 60
    assert {total for _, total in seen} == {60}


def test_eight_workers_fetch_at_once_by_default(tmp_path):
    starts, events = five_minute_events(16)
    first_eight = {slug_for("btc", "5m", ts) for ts in starts[:8]}
    barrier = threading.Barrier(8, timeout=10)

    class GatheringClient(FakeClient):
        def fetch_event(self, slug):
            if slug in first_eight:
                barrier.wait()  # breaks after 10 s unless 8 fetches are in flight together
            return super().fetch_event(slug)

    report = run_sync(GatheringClient(events), tmp_path, starts)

    assert report.fetched == 16


def test_flush_leaves_no_temp_files(tmp_path):
    starts, events = five_minute_events(2)

    run_sync(FakeClient(events), tmp_path, starts)

    directory = store.markets_path(tmp_path, "btc", "5m").parent
    assert sorted(path.name for path in directory.iterdir()) == ["markets.parquet", "prices.parquet"]


def synced_markets_file(tmp_path):
    starts, events = five_minute_events(2)
    run_sync(FakeClient(events), tmp_path, starts)
    path = store.markets_path(tmp_path, "btc", "5m")
    return path, path.read_bytes()


def directory_listing(path):
    return sorted(entry.name for entry in path.parent.iterdir())


def test_crash_mid_write_keeps_the_previous_file_and_removes_the_partial(tmp_path, monkeypatch):
    path, before = synced_markets_file(tmp_path)

    def write_half_then_crash(self, target, *args, **kwargs):
        Path(target).write_bytes(b"PAR1 half a file")
        raise OSError("disk full")

    monkeypatch.setattr(pd.DataFrame, "to_parquet", write_half_then_crash)
    with pytest.raises(OSError):
        store.save_markets(tmp_path, "btc", "5m", store.load_markets(tmp_path, "btc", "5m").head(1))

    assert path.read_bytes() == before
    assert directory_listing(path) == ["markets.parquet", "prices.parquet"]
    assert len(store.load_markets(tmp_path, "btc", "5m")) == 2


def test_failed_replace_keeps_the_previous_file_and_removes_the_temp(tmp_path, monkeypatch):
    path, before = synced_markets_file(tmp_path)

    def refuse(source, destination):
        raise OSError("file is locked")

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(OSError):
        store.save_markets(tmp_path, "btc", "5m", store.load_markets(tmp_path, "btc", "5m").head(1))

    assert path.read_bytes() == before
    assert directory_listing(path) == ["markets.parquet", "prices.parquet"]


def read_prices_until_stopped(cache_dir, ready, stop, reads):
    # a reader process, as a Run or a finder worker is: it opens prices.parquet over and over
    while not stop.is_set():
        try:
            store.load_prices(Path(cache_dir), "btc", "5m")
            with reads.get_lock():
                reads.value += 1
        except Exception:  # a read during a replace may be refused; the writer is under test
            pass
        ready.set()
        time.sleep(0.02)


def test_save_survives_readers_holding_the_file_open(tmp_path):
    import multiprocessing

    frames = [
        store.prices_frame((f"slug-{i % 500}", i, (i + version) % 100 / 100) for i in range(100_000))
        for version in range(2)
    ]
    store.save_prices(tmp_path, "btc", "5m", frames[0])
    context = multiprocessing.get_context("spawn")
    ready, stop = context.Event(), context.Event()
    reads = context.Value("i", 0)
    readers = [
        context.Process(target=read_prices_until_stopped, args=(str(tmp_path), ready, stop, reads))
        for _ in range(2)
    ]
    try:
        for reader in readers:
            reader.start()
        assert ready.wait(120)
        before = reads.value

        for flush in range(20):
            store.save_prices(tmp_path, "btc", "5m", frames[(flush + 1) % 2])

        during = reads.value - before
    finally:
        stop.set()
        for reader in readers:
            if reader.pid is not None:
                reader.join(60)
            if reader.is_alive():
                reader.terminate()
                reader.join()

    assert during > 0  # the readers were reading while the 20 flushes replaced the file
    pd.testing.assert_frame_equal(store.load_prices(tmp_path, "btc", "5m"), frames[0])
    assert list(store.prices_path(tmp_path, "btc", "5m").parent.glob("*.tmp")) == []


def fail_once(monkeypatch, save_name):
    real_save = getattr(store, save_name)
    crashed = []

    def crash_first_call(*args, **kwargs):
        if not crashed:
            crashed.append(True)
            raise OSError(f"{save_name} crashed")
        return real_save(*args, **kwargs)

    monkeypatch.setattr(store, save_name, crash_first_call)


def test_crash_saving_prices_never_leaves_a_market_without_its_prices(tmp_path, monkeypatch):
    starts, events = five_minute_events(3)
    fail_once(monkeypatch, "save_prices")

    with pytest.raises(OSError):
        run_sync(FakeClient(events), tmp_path, starts)

    assert store.load_markets(tmp_path, "btc", "5m").empty
    report = run_sync(FakeClient(events), tmp_path, starts)
    markets = store.load_markets(tmp_path, "btc", "5m")
    prices = store.load_prices(tmp_path, "btc", "5m")
    assert (report.fetched, report.skipped_existing) == (3, 0)
    assert sorted(markets.slug) == sorted(events) and markets.slug.is_unique
    assert len(prices) == 6 and not prices.duplicated(subset=["slug", "t"]).any()


def test_crash_saving_markets_after_prices_is_repaired_by_the_rerun(tmp_path, monkeypatch):
    starts, events = five_minute_events(3)
    fail_once(monkeypatch, "save_markets")

    with pytest.raises(OSError):
        run_sync(FakeClient(events), tmp_path, starts)

    assert store.load_markets(tmp_path, "btc", "5m").empty
    report = run_sync(FakeClient(events), tmp_path, starts)
    markets = store.load_markets(tmp_path, "btc", "5m")
    prices = store.load_prices(tmp_path, "btc", "5m")
    assert (report.fetched, report.skipped_existing) == (3, 0)
    assert sorted(markets.slug) == sorted(events) and markets.slug.is_unique
    assert len(prices) == 6 and not prices.duplicated(subset=["slug", "t"]).any()


def test_load_of_unsynced_cache_is_empty_with_columns(tmp_path):
    markets = store.load_markets(tmp_path, "btc", "5m")
    prices = store.load_prices(tmp_path, "btc", "5m")

    assert markets.empty and "slug" in markets.columns and "outcome" in markets.columns
    assert prices.empty and list(prices.columns) == ["slug", "t", "p_up"]


def test_load_of_a_cache_without_fee_known_asks_to_delete_it_and_resync(tmp_path):
    starts, events = five_minute_events(2)
    run_sync(FakeClient(events), tmp_path, starts)
    path = store.markets_path(tmp_path, "btc", "5m")
    pd.read_parquet(path).drop(columns="fee_known").to_parquet(path, index=False)

    with pytest.raises(ValueError, match="older version") as excinfo:
        store.load_markets(tmp_path, "btc", "5m")

    assert f"delete {tmp_path / 'polymarket'} and re-sync" in str(excinfo.value)


def test_sync_binance_loads_each_symbol_for_the_range(tmp_path, monkeypatch):
    calls = []

    def fake_load(symbol, start_ts, end_ts, cache_dir):
        calls.append((symbol, start_ts, end_ts, cache_dir))
        return pd.DataFrame({"ts": range(len(symbol))})

    monkeypatch.setattr(sync, "load_1m", fake_load)

    counts = sync_binance("eth", 100, 200, tmp_path)

    assert [call[0] for call in calls] == ["ETHUSDT", "BTCUSDT", "SOLUSDT"]
    assert all(call[1:] == (100, 200, tmp_path) for call in calls)
    assert counts == {"ETHUSDT": 7, "BTCUSDT": 7, "SOLUSDT": 7}


@pytest.mark.parametrize(
    ("asset", "symbols"),
    [
        ("btc", ["BTCUSDT", "ETHUSDT", "SOLUSDT", "ADAUSDT"]),
        ("eth", ["ETHUSDT", "BTCUSDT", "SOLUSDT"]),
        ("sol", ["SOLUSDT", "BTCUSDT", "ETHUSDT"]),
    ],
)
def test_binance_symbols_per_asset(asset, symbols):
    assert sync.binance_symbols(asset) == symbols


def test_cli_syncs_polymarket_and_binance_and_prints_the_report(tmp_path, monkeypatch, capsys):
    seen = {}

    def fake_sync_polymarket(asset, duration, start_ts, end_ts, cache_dir, client, progress):
        seen["polymarket"] = (asset, duration, start_ts, end_ts, cache_dir)
        progress(250, 288)
        progress(288, 288)
        return SyncReport(fetched=288, skipped_existing=0, missing=1, unresolved=0, malformed=2)

    def fake_sync_binance(asset, start_ts, end_ts, cache_dir):
        seen["binance"] = (asset, start_ts, end_ts, cache_dir)
        return {"BTCUSDT": 1440, "ETHUSDT": 1439}

    monkeypatch.setattr(sync, "sync_polymarket", fake_sync_polymarket)
    monkeypatch.setattr(sync, "sync_binance", fake_sync_binance)
    monkeypatch.setattr(sync, "PolymarketClient", lambda: object())

    code = main(
        [
            "--asset", "btc", "--duration", "5m",
            "--start", "2026-10-20", "--end", "2026-10-21",
            "--cache-dir", str(tmp_path),
        ]
    )  # fmt: skip

    captured = capsys.readouterr()
    out = captured.out
    day_start = int(datetime(2026, 10, 20, tzinfo=timezone.utc).timestamp())
    assert code == 0
    assert seen["polymarket"] == ("btc", "5m", day_start, day_start + 86400, tmp_path)
    assert seen["binance"] == ("btc", day_start - warmup_s("5m"), day_start + 86400, tmp_path)
    assert "fetched 250/288" in out and "fetched 288/288" in out
    assert out.index("fetched 288/288") < out.index("fetched=288")
    assert "fetched=288" in out and "malformed=2" in out
    assert "failed=0" in out and "fee_unknown=0" in out and "fee_suspect=0" in out
    assert "WARNING" not in captured.err
    assert "BTCUSDT" in out and "1440" in out and "ETHUSDT" in out


@pytest.mark.parametrize(
    "counts, named",
    [
        ({"fee_unknown": 3}, ["3 markets charge fees but have no usable feeSchedule"]),
        ({"fee_suspect": 2}, ["2 markets are marked fee-free"]),
        (
            {"fee_unknown": 1, "fee_suspect": 4},
            ["1 markets charge fees", "4 markets are marked fee-free"],
        ),
        ({"failed": 5}, ["5 slugs were refused by the API"]),
    ],
)
def test_cli_warns_about_failed_slugs_and_unknown_or_suspect_fees(tmp_path, monkeypatch, capsys, counts, named):
    report = SyncReport(fetched=10, skipped_existing=0, missing=0, unresolved=0, **counts)
    monkeypatch.setattr(sync, "sync_polymarket", lambda *args, **kwargs: report)
    monkeypatch.setattr(sync, "sync_binance", lambda *args: {})
    monkeypatch.setattr(sync, "PolymarketClient", lambda: object())

    code = main(
        ["--asset", "btc", "--duration", "5m", "--start", "2026-10-20", "--end", "2026-10-21",
         "--cache-dir", str(tmp_path)]
    )  # fmt: skip

    err = capsys.readouterr().err
    assert code == 0
    assert "WARNING" in err
    assert all(text in err for text in named)


def test_cli_cache_dir_defaults_to_env_then_data(monkeypatch, tmp_path):
    monkeypatch.setenv("PO3BT_CACHE", str(tmp_path / "env-cache"))
    assert sync.default_cache_dir() == tmp_path / "env-cache"

    monkeypatch.delenv("PO3BT_CACHE")
    assert sync.default_cache_dir() == Path("data")


def test_cli_fetch_error_returns_nonzero(tmp_path, monkeypatch, capsys):
    def failing(*args, **kwargs):
        raise FetchError("retries exhausted")

    monkeypatch.setattr(sync, "sync_polymarket", failing)
    monkeypatch.setattr(sync, "PolymarketClient", lambda: object())

    code = main(
        ["--asset", "btc", "--duration", "5m", "--start", "2026-10-20", "--end", "2026-10-21",
         "--cache-dir", str(tmp_path)]
    )  # fmt: skip

    assert code == 1
    assert "retries exhausted" in capsys.readouterr().err


def test_cli_rejects_an_empty_range(tmp_path):
    with pytest.raises(SystemExit):
        main(
            ["--asset", "btc", "--duration", "5m", "--start", "2026-10-21", "--end", "2026-10-21",
             "--cache-dir", str(tmp_path)]
        )  # fmt: skip


def test_cli_syncs_every_asset_duration_pair_in_order(tmp_path, monkeypatch):
    seen = []

    def fake_sync_polymarket(asset, duration, start_ts, end_ts, cache_dir, client, progress):
        seen.append(("pm", asset, duration))
        return SyncReport(fetched=1, skipped_existing=0, missing=0, unresolved=0)

    def fake_sync_binance(asset, start_ts, end_ts, cache_dir):
        seen.append(("bn", asset))
        return {}

    monkeypatch.setattr(sync, "sync_polymarket", fake_sync_polymarket)
    monkeypatch.setattr(sync, "sync_binance", fake_sync_binance)
    monkeypatch.setattr(sync, "PolymarketClient", lambda: object())

    code = main(
        ["--asset", "btc", "eth", "--duration", "5m", "15m", "--start", "2026-10-20",
         "--end", "2026-10-21", "--cache-dir", str(tmp_path)]
    )  # fmt: skip

    assert code == 0
    assert [entry for entry in seen if entry[0] == "pm"] == [
        ("pm", "btc", "5m"), ("pm", "btc", "15m"), ("pm", "eth", "5m"), ("pm", "eth", "15m"),
    ]  # fmt: skip
    assert [entry for entry in seen if entry[0] == "bn"] == [("bn", "btc"), ("bn", "eth")]


def test_sync_cli_reports_to_the_job_file(tmp_path, monkeypatch):
    job = tmp_path / "job.json"
    job.write_text(json.dumps({
        "id": "j", "kind": "sync", "argv": [], "state": "running", "done": 0, "total": 0,
        "message": "", "pid": 1, "started": "2026-01-01T00:00:00Z", "finished": None,
        "error": None, "lock": None,
    }))  # fmt: skip
    seen = []

    def fake_sync_polymarket(asset, duration, start_ts, end_ts, cache_dir, client, progress):
        progress(250, 288)
        seen.append(json.loads(job.read_text()))
        progress(288, 288)
        return SyncReport(fetched=288, skipped_existing=0, missing=0, unresolved=0)

    monkeypatch.setattr(sync, "sync_polymarket", fake_sync_polymarket)
    monkeypatch.setattr(sync, "sync_binance", lambda *args: {})
    monkeypatch.setattr(sync, "PolymarketClient", lambda: object())
    args = ["--asset", "btc", "--duration", "5m", "--start", "2026-10-20", "--end", "2026-10-21",
            "--cache-dir", str(tmp_path), "--job-file", str(job)]  # fmt: skip

    code = main(args)

    assert code == 0
    assert (seen[0]["done"], seen[0]["total"]) == (250, 288)
    assert seen[0]["message"] == "btc 5m: 250/288 slugs"
    final = json.loads(job.read_text())
    assert final["state"] == "done"
    assert final["done"] == 288

    def failing(*args, **kwargs):
        raise FetchError("retries exhausted")

    monkeypatch.setattr(sync, "sync_polymarket", failing)

    assert main(args) == 1
    failed = json.loads(job.read_text())
    assert failed["state"] == "failed"
    assert "retries exhausted" in failed["error"]


JOB_VALUES = {
    "id": "j", "kind": "sync", "argv": [], "state": "running", "done": 0, "total": 0,
    "message": "", "pid": 1, "started": "2026-01-01T00:00:00Z", "finished": None,
    "error": None, "lock": None,
}  # fmt: skip
SYNC_ARGS = ["--asset", "btc", "--duration", "5m", "--start", "2026-10-20", "--end", "2026-10-21"]


@pytest.mark.parametrize("phase", ["polymarket", "binance"])
def test_sync_cli_fails_the_job_with_any_other_error_and_exits_2(tmp_path, monkeypatch, capsys, phase):
    job = tmp_path / "job.json"
    job.write_text(json.dumps(JOB_VALUES))

    def locked(*args, **kwargs):
        raise PermissionError("[WinError 5] Access is denied: 'prices.parquet'")

    fine = SyncReport(fetched=1, skipped_existing=0, missing=0, unresolved=0)
    monkeypatch.setattr(
        sync, "sync_polymarket", locked if phase == "polymarket" else lambda *a, **k: fine
    )
    monkeypatch.setattr(sync, "sync_binance", locked if phase == "binance" else lambda *a: {})
    monkeypatch.setattr(sync, "PolymarketClient", lambda: object())

    code = main([*SYNC_ARGS, "--cache-dir", str(tmp_path), "--job-file", str(job)])

    final = json.loads(job.read_text())
    assert code == 2
    assert final["state"] == "failed"
    assert final["error"] == "PermissionError: [WinError 5] Access is denied: 'prices.parquet'"
    assert "PermissionError: [WinError 5]" in capsys.readouterr().err


def test_sync_cli_reports_the_binance_phase_before_it_starts(tmp_path, monkeypatch):
    job = tmp_path / "job.json"
    job.write_text(json.dumps(JOB_VALUES))
    seen = []

    def fake_sync_binance(*args):
        seen.append(json.loads(job.read_text())["message"])
        return {}

    monkeypatch.setattr(
        sync,
        "sync_polymarket",
        lambda *a, **k: SyncReport(fetched=1, skipped_existing=0, missing=0, unresolved=0),
    )
    monkeypatch.setattr(sync, "sync_binance", fake_sync_binance)
    monkeypatch.setattr(sync, "PolymarketClient", lambda: object())

    assert main([*SYNC_ARGS, "--cache-dir", str(tmp_path), "--job-file", str(job)]) == 0
    assert seen == ["btc: Binance 1m candles"]


def test_sync_cli_downloads_the_longest_warm_up_of_its_durations(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(
        sync,
        "sync_polymarket",
        lambda *a, **k: SyncReport(fetched=1, skipped_existing=0, missing=0, unresolved=0),
    )
    monkeypatch.setattr(sync, "sync_binance", lambda asset, start, end, cache: seen.append(start) or {})
    monkeypatch.setattr(sync, "PolymarketClient", lambda: object())
    args = ["--asset", "btc", "--duration", "5m", "1h", "--start", "2026-10-20",
            "--end", "2026-10-21", "--cache-dir", str(tmp_path)]  # fmt: skip

    assert main(args) == 0

    day_start = int(datetime(2026, 10, 20, tzinfo=timezone.utc).timestamp())
    assert seen == [day_start - warmup_s("1h")]
    assert warmup_s("1h") > warmup_s("5m")


def test_a_job_file_that_cannot_be_written_does_not_stop_the_sync(tmp_path, monkeypatch, capsys):
    from po3bt import jobs

    job = tmp_path / "job.json"
    job.write_text(json.dumps(JOB_VALUES))

    def fake_sync_polymarket(asset, duration, start_ts, end_ts, cache_dir, client, progress):
        progress(1, 2)
        return SyncReport(fetched=2, skipped_existing=0, missing=0, unresolved=0)

    def locked(path, values):
        raise PermissionError("[WinError 5] Access is denied: 'job.json'")

    monkeypatch.setattr(sync, "sync_polymarket", fake_sync_polymarket)
    monkeypatch.setattr(sync, "sync_binance", lambda *args: {"BTCUSDT": 1})
    monkeypatch.setattr(sync, "PolymarketClient", lambda: object())
    monkeypatch.setattr(jobs, "_write", locked)

    code = main([*SYNC_ARGS, "--cache-dir", str(tmp_path), "--job-file", str(job)])

    captured = capsys.readouterr()
    assert code == 0
    assert "BTCUSDT: 1" in captured.out
    assert "could not update the job file" in captured.err


@pytest.mark.parametrize("where", ["sync", "slugs file"])
def test_sync_trades_cli_fails_the_job_with_any_other_error_and_exits_2(tmp_path, monkeypatch, where):
    from po3bt.data import sync_trades as cli

    job = tmp_path / "job.json"
    job.write_text(json.dumps(JOB_VALUES))
    slugs_file = tmp_path / "slugs.txt"
    if where == "sync":
        slugs_file.write_text("a\n")

    def locked(*args, **kwargs):
        raise PermissionError("[WinError 5] Access is denied: 'trades.parquet'")

    monkeypatch.setattr(cli, "sync_trades", locked)
    monkeypatch.setattr(cli, "PolymarketClient", lambda: object())
    args = ["--asset", "btc", "--duration", "5m", "--slugs-file", str(slugs_file),
            "--cache-dir", str(tmp_path), "--job-file", str(job)]  # fmt: skip

    code = cli.main(args)

    final = json.loads(job.read_text())
    assert code == 2
    assert final["state"] == "failed"
    name = "PermissionError" if where == "sync" else "FileNotFoundError"
    assert final["error"].startswith(f"{name}: ")


def test_sync_trades_cli_reports_to_the_job_file(tmp_path, monkeypatch):
    from po3bt.data import sync_trades as cli

    job = tmp_path / "job.json"
    job.write_text(json.dumps({
        "id": "j", "kind": "sync", "argv": [], "state": "running", "done": 0, "total": 0,
        "message": "", "pid": 1, "started": "2026-01-01T00:00:00Z", "finished": None,
        "error": None, "lock": None,
    }))  # fmt: skip
    slugs_file = tmp_path / "slugs.txt"
    slugs_file.write_text("a\nb\n")

    def fake_sync_trades(asset, duration, slugs, cache_dir, client, progress):
        progress(2, 2)
        return TradesReport(fetched=2, skipped_existing=0, missing=0, failed=0)

    monkeypatch.setattr(cli, "sync_trades", fake_sync_trades)
    monkeypatch.setattr(cli, "PolymarketClient", lambda: object())
    args = ["--asset", "btc", "--duration", "5m", "--slugs-file", str(slugs_file),
            "--cache-dir", str(tmp_path), "--job-file", str(job)]  # fmt: skip

    assert cli.main(args) == 0
    final = json.loads(job.read_text())
    assert (final["state"], final["done"], final["message"]) == ("done", 2, "btc 5m: 2/2 slugs")

    def failing(*args, **kwargs):
        raise FetchError("retries exhausted")

    monkeypatch.setattr(cli, "sync_trades", failing)

    assert cli.main(args) == 1
    assert json.loads(job.read_text())["state"] == "failed"


# sync_trades


class FakeTradesClient:
    def __init__(self, trades, refuse=(), abort=()):
        self.trades = trades
        self.refuse = set(refuse)
        self.abort = set(abort)
        self.calls = []

    def fetch_trades(self, condition_id, since_ts, page_size=500):
        self.calls.append((condition_id, since_ts))
        if condition_id in self.refuse:
            raise PermanentFetchError("HTTP 400")
        if condition_id in self.abort:
            raise FetchError("retries exhausted")
        return self.trades[condition_id]


def store_markets(tmp_path, slugs):
    markets = [
        parse_event(make_event(slug, START + FIVE_MIN * i, FIVE_MIN))
        for i, slug in enumerate(slugs)
    ]
    store.save_markets(tmp_path, "btc", "5m", store.markets_frame(markets))
    return markets


def test_sync_trades_counts_and_stores(tmp_path):
    slugs = [slug_for("btc", "5m", START + FIVE_MIN * i) for i in range(3)]
    done, fetched, refused = store_markets(tmp_path, slugs)
    store.save_trade_slugs(tmp_path, "btc", "5m", {done.slug})
    client = FakeTradesClient(
        {
            fetched.condition_id: [
                (fetched.start_ts - 100, 1, "BUY", 0.5, 2.0),
                (fetched.end_ts, 0, "SELL", 0.4, 3.0),
                (fetched.end_ts + 1, 1, "BUY", 0.6, 4.0),
            ]
        },
        refuse={refused.condition_id},
    )

    report = sync_trades(
        "btc", "5m", [done.slug, "unknown", fetched.slug, refused.slug], tmp_path, client
    )

    assert report == TradesReport(fetched=1, skipped_existing=1, missing=1, failed=1)
    assert (fetched.condition_id, fetched.start_ts - 120) in client.calls
    stored = store.load_trades(tmp_path, "btc", "5m")
    assert stored["slug"].tolist() == [fetched.slug, fetched.slug]
    assert stored["t"].tolist() == [fetched.start_ts - 100, fetched.end_ts]
    assert store.load_trade_slugs(tmp_path, "btc", "5m") == {done.slug, fetched.slug}


def test_sync_trades_replaces_a_slugs_trades_and_flushes_before_aborting(tmp_path):
    slugs = [slug_for("btc", "5m", START + FIVE_MIN * i) for i in range(2)]
    first, second = store_markets(tmp_path, slugs)
    ok = {first.condition_id: [(first.start_ts, 1, "BUY", 0.5, 1.0)]}
    sync_trades("btc", "5m", [first.slug], tmp_path, FakeTradesClient(ok))
    ok[first.condition_id] = [(first.start_ts + 5, 0, "SELL", 0.4, 2.0)]
    store.save_trade_slugs(tmp_path, "btc", "5m", set())
    client = FakeTradesClient(ok, abort={second.condition_id})

    with pytest.raises(FetchError):
        sync_trades("btc", "5m", [first.slug, second.slug], tmp_path, client, workers=1)

    stored = store.load_trades(tmp_path, "btc", "5m")
    assert stored["t"].tolist() == [first.start_ts + 5]
    assert store.load_trade_slugs(tmp_path, "btc", "5m") == {first.slug}


def test_launch_job_writes_the_slugs_and_starts_the_trades_cli(tmp_path, monkeypatch):
    from po3bt import jobs
    from po3bt.data import sync_trades as cli

    started = []
    monkeypatch.setattr(jobs, "start_job", lambda *args, **kwargs: started.append((args, kwargs)))

    cli.launch_job("eth", "15m", ["b", "a"], tmp_path / "cache", tmp_path / "jobs")

    ((kind, argv, jobs_dir), kwargs) = started[0]
    slugs_file = Path(argv[argv.index("--slugs-file") + 1])
    assert (kind, jobs_dir, kwargs) == ("trades", tmp_path / "jobs", {"lock": "trades-eth-15m"})
    assert argv == [
        "-m", "po3bt.data.sync_trades", "--asset", "eth", "--duration", "15m",
        "--slugs-file", str(slugs_file), "--cache-dir", str(tmp_path / "cache"),
    ]  # fmt: skip
    assert slugs_file.parent == tmp_path / "jobs"
    assert slugs_file.read_text().splitlines() == ["b", "a"]

    def busy(*args, **kwargs):
        raise jobs.JobBusy("trades-eth-15m")

    monkeypatch.setattr(jobs, "start_job", busy)
    with pytest.raises(jobs.JobBusy):
        cli.launch_job("eth", "15m", ["c"], tmp_path / "cache", tmp_path / "jobs")
    assert list((tmp_path / "jobs").glob("*-slugs.txt")) == [slugs_file]


def test_launch_job_refuses_while_a_finder_of_the_market_runs(tmp_path, monkeypatch):
    from po3bt import jobs
    from po3bt.data import sync_trades as cli

    started = []
    monkeypatch.setattr(jobs, "start_job", lambda *args, **kwargs: started.append(args))
    finder = jobs.JobState(
        id="f", kind="finder", argv=[], state=jobs.RUNNING, done=0, total=0, message="", pid=1,
        started="", finished=None, error=None, lock="finder-eth-15m",
    )  # fmt: skip
    monkeypatch.setattr(jobs, "list_jobs", lambda jobs_dir: [finder])

    with pytest.raises(cli.FinderRunning):
        cli.launch_job("eth", "15m", ["a"], tmp_path / "cache", tmp_path / "jobs")

    assert started == []
    assert list((tmp_path / "jobs").glob("*-slugs.txt")) == []
    cli.launch_job("eth", "5m", ["a"], tmp_path / "cache", tmp_path / "jobs")  # another market
    assert len(started) == 1
