from po3bt.cfd.data import DAY_S, load_oanda_1m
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
