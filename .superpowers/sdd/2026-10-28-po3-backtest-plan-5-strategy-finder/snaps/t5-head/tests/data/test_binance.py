import pandas as pd

from po3bt.data import binance
from po3bt.data.binance import load_1m, parse_kline_lines

US = "1792368000000000,82116.00000000,82133.76000000,82085.88000000,82108.01000000,11.43975000,1792368059999999,939336.78,4266,5.99,491846.51,0"
MS = "1767225600000,93000.0,93010.0,92990.0,93005.0,1.0,1767225659999,0,0,0,0,0"

JAN_2025 = 1735689600  # 2025-01-01 00:00Z


def test_parse_microseconds():
    df = parse_kline_lines([US])
    assert df.ts.iloc[0] == 1792368000 and df.close.iloc[0] == 82108.01


def test_parse_milliseconds():
    assert parse_kline_lines([MS]).ts.iloc[0] == 1767225600


def test_dedup_and_sort():
    df = parse_kline_lines([US, MS, US])
    assert list(df.ts) == [1767225600, 1792368000]


def test_load_1m_filters_range_and_second_call_reads_cache(tmp_path, monkeypatch):
    month_lines = [
        f"{(JAN_2025 + 60 * i) * 1000},1.0,2.0,0.5,1.5,10.0,0,0,0,0,0,0"
        for i in range(10)
    ]
    urls = []

    def fake_download(url):
        urls.append(url)
        return month_lines

    monkeypatch.setattr(binance, "_download_zip_lines", fake_download)
    start_ts, end_ts = JAN_2025 + 120, JAN_2025 + 300

    first = load_1m("BTCUSDT", start_ts, end_ts, tmp_path)
    second = load_1m("BTCUSDT", start_ts, end_ts, tmp_path)

    assert list(first.ts) == [JAN_2025 + 120, JAN_2025 + 180, JAN_2025 + 240]
    assert len(urls) == 1 and "BTCUSDT-1m-2025-01.zip" in urls[0]
    assert (tmp_path / "binance" / "BTCUSDT" / "2025-01.parquet").exists()
    pd.testing.assert_frame_equal(first, second)
