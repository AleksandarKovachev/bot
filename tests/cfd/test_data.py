import pandas as pd

from po3bt.cfd.data import (
    DAY_S,
    UTC_MARKER,
    load_mt5_1m,
    load_oanda_1m,
    migrate_mt5_cache,
)
from po3bt.live.feeds import Candle

DAY = 1_800_000_000 // DAY_S * DAY_S


class FakeOanda:
    """between() over a fixed set of 1m candles, counting the calls."""

    def __init__(self, candles):
        self.candles = candles
        self.calls = []

    def between(self, symbol, tf_secs, start_ts, end_ts):
        self.calls.append((symbol, start_ts, end_ts))
        return [c for c in self.candles if start_ts <= c.ts < end_ts]


def minute(ts, close, complete=True):
    return Candle(ts, close, close + 1, close - 1, close, complete)


def test_complete_days_are_cached_and_the_current_day_is_fetched_again(tmp_path):
    day_one = [minute(DAY + 60 * m, 100.0 + m) for m in range(3)]
    day_two = [minute(DAY + DAY_S + 60 * m, 200.0 + m, complete=m < 2) for m in range(3)]
    feed = FakeOanda(day_one + day_two)
    now = DAY + DAY_S + 600  # inside the second day

    first = load_oanda_1m(feed, "XAU_USD", DAY, DAY + 2 * DAY_S, tmp_path, now)
    second = load_oanda_1m(feed, "XAU_USD", DAY, DAY + 2 * DAY_S, tmp_path, now)

    assert first["ts"].tolist() == [DAY, DAY + 60, DAY + 120, DAY + DAY_S, DAY + DAY_S + 60]
    assert first.equals(second)
    # Day one came from the cache the second time; the current day is fetched both times.
    assert [call[1] for call in feed.calls] == [DAY, DAY + DAY_S, DAY + DAY_S]
    assert (tmp_path / "oanda" / "XAU_USD").is_dir()


def test_the_range_is_cut_to_start_and_end(tmp_path):
    feed = FakeOanda([minute(DAY + 60 * m, 1.0) for m in range(10)])

    frame = load_oanda_1m(feed, "XAU_USD", DAY + 120, DAY + 300, tmp_path, now=DAY + 2 * DAY_S)

    assert frame["ts"].tolist() == [DAY + 120, DAY + 180, DAY + 240]


def server_bars(*server_ts):
    return pd.DataFrame({"ts": list(server_ts), "open": 1.0, "high": 1.0, "low": 1.0,
                         "close": 1.0, "volume": 5.0}).astype({"ts": "int64"})  # fmt: skip


# Vantage server clock = New York + 7 h, shown as UTC. December: UTC = server - 2 h.
DEC_1 = 1_796_083_200  # 2026-12-01 00:00 UTC


def test_an_mt5_cache_on_the_server_clock_is_rewritten_into_utc_days_once(tmp_path):
    symbol_dir = tmp_path / "vantage" / "NAS100ft"
    symbol_dir.mkdir(parents=True)
    first_day = server_bars(DEC_1 + 3600, DEC_1 + 16 * 3600 + 1800)
    first_day.to_parquet(symbol_dir / "2026-12-01.parquet")
    server_bars(DEC_1 + DAY_S + 59_400).to_parquet(symbol_dir / "2026-12-02.parquet")

    moved = migrate_mt5_cache(tmp_path / "vantage")
    again = migrate_mt5_cache(tmp_path / "vantage")

    assert (moved, again) == (1, 0)
    files = sorted(p.name for p in symbol_dir.glob("*.parquet"))
    # 01:00 server = 23:00 UTC on Nov 30; 16:30 server = 14:30 UTC (the NY cash open). Dec 2,
    # the last UTC day, is dropped: its last hours were on a server day never fetched.
    assert files == ["2026-11-30.parquet", "2026-12-01.parquet"]
    assert pd.read_parquet(symbol_dir / "2026-11-30.parquet")["ts"].tolist() == [DEC_1 - 3600]
    assert pd.read_parquet(symbol_dir / "2026-12-01.parquet")["ts"].tolist() == [
        DEC_1 + 14 * 3600 + 1800]
    assert (tmp_path / "vantage" / UTC_MARKER).exists() and (symbol_dir / UTC_MARKER).exists()


def test_load_mt5_1m_reads_a_migrated_cache(tmp_path):
    symbol_dir = tmp_path / "vantage" / "NAS100ft"
    symbol_dir.mkdir(parents=True)
    server_bars(DEC_1 + 16 * 3600 + 1800).to_parquet(symbol_dir / "2026-12-01.parquet")
    server_bars(DEC_1 + 2 * DAY_S).to_parquet(symbol_dir / "2026-12-03.parquet")

    frame = load_mt5_1m(FakeOanda([]), "NAS100ft", DEC_1, DEC_1 + DAY_S, tmp_path,
                        now=DEC_1 + 10 * DAY_S)  # fmt: skip

    assert frame["ts"].tolist() == [DEC_1 + 14 * 3600 + 1800]
