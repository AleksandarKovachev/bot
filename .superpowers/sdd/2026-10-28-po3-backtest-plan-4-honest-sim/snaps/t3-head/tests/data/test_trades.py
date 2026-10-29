import pandas as pd

from po3bt.data import store


def test_trades_store_round_trip_and_synced_slugs(tmp_path):
    rows = [("a", 100, 1, "BUY", 0.55, 24.0), ("a", 101, 0, "SELL", 0.45, 3.5)]

    store.save_trades(tmp_path, "btc", "5m", store.trades_frame(rows))
    store.save_trade_slugs(tmp_path, "btc", "5m", {"a", "b"})

    loaded = store.load_trades(tmp_path, "btc", "5m")
    assert list(loaded.columns) == store.TRADE_COLUMNS
    assert loaded.to_dict("records") == [dict(zip(store.TRADE_COLUMNS, row)) for row in rows]
    assert loaded["t"].dtype == "int64"
    assert loaded["outcome"].dtype == "int64"
    assert loaded["price"].dtype == "float64"
    assert store.load_trade_slugs(tmp_path, "btc", "5m") == {"a", "b"}
    assert (tmp_path / "polymarket" / "btc_5m" / "trades.parquet").exists()
    assert (tmp_path / "polymarket" / "btc_5m" / "trades_synced.parquet").exists()


def test_trades_store_is_empty_when_nothing_is_synced(tmp_path):
    loaded = store.load_trades(tmp_path, "btc", "5m")

    assert isinstance(loaded, pd.DataFrame)
    assert loaded.empty
    assert list(loaded.columns) == store.TRADE_COLUMNS
    assert store.load_trade_slugs(tmp_path, "btc", "5m") == set()


def test_save_empty_trade_slugs_round_trips(tmp_path):
    store.save_trade_slugs(tmp_path, "btc", "5m", set())

    assert store.load_trade_slugs(tmp_path, "btc", "5m") == set()
