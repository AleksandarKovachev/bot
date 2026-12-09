import numpy as np
import pandas as pd
import pytest
import requests

from po3bt.indicator.cycles import CYCLES
from po3bt.indicator.smt import CORRELATES
from po3bt.parity import (
    PX_COLUMNS,
    ExportError,
    compare,
    main,
    port_frame_from_candles,
    px_correlates,
    read_tv_export,
)

TICK = 0.01
DAYS = 3
START_TS = 1792368000  # 2026-10-19 00:00Z, a Monday
CHART = "BTCUSDT"
PORT_COLUMNS = ("po3", "dr_low", "dr_range", "form_bear", "form_bull", "chart_bear", "chart_bull")
BIT_COLUMNS = PORT_COLUMNS[3:]
NO_MISMATCH = dict.fromkeys(PORT_COLUMNS, 0)
CI_10M = CYCLES.index("10M")
CLI_OPTIONS = ["--asset", "btc", "--tf", "5m"]

HEADER = ",".join(("time", "open", "high", "low", "close", *PX_COLUMNS, "Volume"))
ROWS = (
    "67010.5,67020.0,67000.25,67015.0,729,66339,729,0,2,2,6,12.5",
    "67015.0,67030.0,67012.0,67028.5,729,66339,729,1,0,3,4,8.0",
    "67028.5,67029.0,66990.0,66995.75,729,66339,729,0,0,1,0,9.25",
)
UNIX_TIMES = ("1792591200", "1792591500", "1792591800")  # 2026-10-21 14:00Z, 14:05Z, 14:10Z
ISO_TIMES = ("2026-10-21T10:00:00-04:00", "2026-10-21T10:05:00-04:00", "2026-10-21T14:10:00Z")
EXPECTED = pd.DataFrame(
    {
        "ts": [1792591200, 1792591500, 1792591800],
        "open": [67010.5, 67015.0, 67028.5],
        "high": [67020.0, 67030.0, 67029.0],
        "low": [67000.25, 67012.0, 66990.0],
        "close": [67015.0, 67028.5, 66995.75],
        "po3": [729.0, 729.0, 729.0],
        "dr_low": [66339.0, 66339.0, 66339.0],
        "dr_range": [729.0, 729.0, 729.0],
        "form_bear": [0, 1, 0],
        "form_bull": [2, 0, 0],
        "chart_bear": [2, 3, 1],
        "chart_bull": [6, 4, 0],
    }
)
# An export without the last PX plot, as when its display leaves the data window.
HEADER_WITHOUT_LAST_PX = HEADER.replace(",PX smt_chart_bull", "")
ROWS_WITHOUT_LAST_PX = tuple(",".join(row.split(",")[:10] + row.split(",")[11:]) for row in ROWS)
# The PX plots are na while the "Parity export" input is off.
ROWS_PARITY_OFF = tuple(
    ",".join(row.split(",")[:4] + ["NaN"] * 7 + row.split(",")[11:]) for row in ROWS
)
ROWS_TEXT_CLOSE = (ROWS[0], ROWS[1].replace(",67028.5,729", ",n/a,729"), ROWS[2])


def export_csv(path, times, rows=ROWS, header=HEADER, encoding="utf-8"):
    lines = [header, *(f"{t},{row}" for t, row in zip(times, rows))] if header else []
    path.write_text("\n".join(lines) + "\n", encoding=encoding)
    return path


def walk_1m(seed=11):
    # Three days of 1m candles for the chart and its correlates, sharing one random factor: they
    # mostly agree and sometimes diverge, so the SMT bits get set.
    rng = np.random.default_rng(seed)
    n = DAYS * 1440
    common = rng.normal(0.0, 0.0006, n)
    ts = START_TS + 60 * np.arange(n, dtype=np.int64)
    frames = {}
    for symbol, base in zip((CHART, *CORRELATES["btc"]), (67000.0, 2500.0, 150.0, 0.5)):
        close = base * np.exp(np.cumsum(common + rng.normal(0.0, 0.0003, n)))
        open_ = np.concatenate([[base], close[:-1]])
        wick = base * np.abs(rng.normal(0.0, 0.0002, (2, n)))
        decimals = 2 if symbol == CHART else 6
        frames[symbol] = pd.DataFrame(
            {
                "ts": ts,
                "open": np.round(open_, decimals),
                "high": np.round(np.maximum(open_, close) + wick[0], decimals),
                "low": np.round(np.minimum(open_, close) - wick[1], decimals),
                "close": np.round(close, decimals),
                "volume": 1.0,
            }
        )
    return frames


def walk_port(candles=None):
    candles = walk_1m() if candles is None else candles
    return port_frame_from_candles(candles[CHART], [candles[s] for s in px_correlates("btc")], "5m")


def write_tv_csv(frame, path):
    # A port frame the way TradingView exports it with UNIX time: prices, then the PX plots.
    frame.rename(columns={"ts": "time", **dict(zip(PORT_COLUMNS, PX_COLUMNS))}).to_csv(
        path, index=False
    )
    return path


def serve_walk(monkeypatch, candles):
    def cached_1m(symbol, start_ts, end_ts, cache_dir):
        frame = candles[symbol]
        return frame[(frame["ts"] >= start_ts) & (frame["ts"] < end_ts)].reset_index(drop=True)

    monkeypatch.setattr("po3bt.parity.load_1m", cached_1m)


def test_px_correlates_are_the_two_auto_slots_of_ict_smt():
    # Pine f_auto: BTC -> ETH / SOL, ETH -> BTC / SOL, SOL -> BTC / ETH.
    assert px_correlates("btc") == ("ETHUSDT", "SOLUSDT")
    assert px_correlates("eth") == ("BTCUSDT", "SOLUSDT")
    assert px_correlates("sol") == ("BTCUSDT", "ETHUSDT")


def test_read_tv_export_accepts_unix_and_iso_time(tmp_path):
    unix_csv = export_csv(tmp_path / "unix.csv", UNIX_TIMES)
    iso_csv = export_csv(tmp_path / "iso.csv", ISO_TIMES)

    unix = read_tv_export(unix_csv)
    iso = read_tv_export(iso_csv)

    pd.testing.assert_frame_equal(unix, EXPECTED)
    pd.testing.assert_frame_equal(iso, EXPECTED)


def test_read_tv_export_skips_a_byte_order_mark(tmp_path):
    csv = export_csv(tmp_path / "bom.csv", UNIX_TIMES, encoding="utf-8-sig")

    frame = read_tv_export(csv)

    pd.testing.assert_frame_equal(frame, EXPECTED)


@pytest.mark.parametrize(
    "header, times, rows, match",
    [
        pytest.param(
            HEADER_WITHOUT_LAST_PX, UNIX_TIMES, ROWS_WITHOUT_LAST_PX, "PX smt_chart_bull",
            id="missing_px_column",
        ),
        pytest.param(HEADER, UNIX_TIMES, ROWS_PARITY_OFF, "Parity export", id="parity_off"),
        pytest.param(
            HEADER, UNIX_TIMES, (ROWS[0], ROWS_PARITY_OFF[1], ROWS[2]), "PX po3",
            id="na_after_start",
        ),
        pytest.param(HEADER, ("monday", *UNIX_TIMES[1:]), ROWS, "time", id="bad_time"),
        pytest.param(HEADER, UNIX_TIMES, ROWS_TEXT_CLOSE, "close", id="text_price"),
        pytest.param(HEADER, (*UNIX_TIMES[:2], UNIX_TIMES[1]), ROWS, "twice", id="duplicate_bar"),
        pytest.param(HEADER, (), (), "no bars", id="no_bars"),
        pytest.param("", (), (), "empty", id="empty_file"),
    ],
)  # fmt: skip
def test_read_tv_export_rejects_an_unusable_export(tmp_path, header, times, rows, match):
    csv = export_csv(tmp_path / "bad.csv", times, rows, header)

    with pytest.raises(ExportError, match=match):
        read_tv_export(csv)


def test_read_tv_export_drops_the_bars_before_the_first_computed_one(tmp_path):
    # An indicator computes only its last "Calculated bars": older bars export no PX values.
    csv = export_csv(tmp_path / "late_start.csv", UNIX_TIMES, (ROWS_PARITY_OFF[0], *ROWS[1:]))

    frame = read_tv_export(csv)

    pd.testing.assert_frame_equal(frame, EXPECTED.iloc[1:].reset_index(drop=True))


def test_compare_round_trip_is_clean():
    port = walk_port()

    report = compare(port.copy(), port, TICK)

    assert report.n == len(port) == DAYS * 288
    assert report.ohlc_mismatch == 0
    assert report.mismatches == NO_MISMATCH
    assert report.first.empty
    assert report.ok and report.passed and not report.last_row_only
    # The walk sets every kind of SMT bit, so the round trip compares something.
    assert (port[list(BIT_COLUMNS)] > 0).any().all()


def test_compare_counts_the_bars_compared_per_cycle():
    port = walk_port()

    report = compare(port.copy(), port, TICK)
    summary = report.summary()

    # The default cycles that run on 5m: 3M needs a chart of at most 2m.
    assert list(report.compared) == ["10M", "30M", "90M", "AM/PM", "SESS", "D", "W"]
    # The 10M bit counts from the export's second 10M rollover, on row 4.
    assert report.compared["10M"] == len(port) - 4
    assert all(report.compared[name] > 0 for name in ("30M", "90M", "AM/PM", "SESS", "D"))
    # Three days hold one Monday rollover, and W needs two.
    assert report.compared["W"] == 0 and report.not_compared == ["W"]
    assert f"10M {len(port) - 4}" in summary and "W 0 (not compared)" in summary
    assert "parity: OK; not compared: W" in summary


def test_compare_flags_one_flipped_bit_and_one_tick_off_level():
    port = walk_port()
    row = len(port) // 2
    tv = port.copy()
    tv.loc[row, "form_bear"] ^= 1 << CI_10M
    # The export opens a 10M window on row 0 and rolls it over on rows 2 and 4, so its first
    # window may hold bars from before the export: the 10M bit counts from row 4 on.
    for early_row in (0, 3, 4):
        tv.loc[early_row, "form_bull"] ^= 1 << CI_10M
    one_tick_off = tv.assign(dr_low=tv["dr_low"] + np.where(tv.index == row, TICK, 0.0))
    two_ticks_off = tv.assign(dr_low=tv["dr_low"] + np.where(tv.index == row, 2 * TICK, 0.0))

    within = compare(one_tick_off, port, TICK)
    beyond = compare(two_ticks_off, port, TICK)

    assert within.mismatches == {**NO_MISMATCH, "form_bear": 1, "form_bull": 1}
    assert beyond.mismatches == {**NO_MISMATCH, "dr_low": 1, "form_bear": 1, "form_bull": 1}
    assert within.ohlc_mismatch == beyond.ohlc_mismatch == 0
    ts, ts_4 = int(port["ts"][row]), int(port["ts"][4])
    assert beyond.first[["column", "ts"]].values.tolist() == [
        ["dr_low", ts],
        ["form_bear", ts],
        ["form_bull", ts_4],
    ]
    assert beyond.first["cycles"].tolist() == ["", "10M", "10M"]
    assert not beyond.passed and not beyond.last_row_only


def test_compare_sorts_the_export_by_time():
    port = walk_port()
    tv = port.copy()
    tv.loc[len(tv) - 1, "chart_bull"] ^= 1 << CI_10M

    report = compare(tv.iloc[::-1], port, TICK)

    assert report.mismatches == {**NO_MISMATCH, "chart_bull": 1}
    assert report.last_row_only


def test_compare_passes_a_mismatch_on_the_last_row_only():
    # TradingView's last bar is still forming when the chart is exported.
    port = walk_port()
    last = len(port) - 1
    forming = port.copy()
    forming.loc[last, "close"] += 5 * TICK
    forming.loc[last, "chart_bull"] ^= 1 << CI_10M
    earlier_too = forming.copy()
    earlier_too.loc[last - 1, "po3"] *= 3

    last_only = compare(forming, port, TICK)
    two_rows = compare(earlier_too, port, TICK)

    assert last_only.ohlc_mismatch == 1
    assert last_only.mismatches == {**NO_MISMATCH, "chart_bull": 1}
    assert last_only.last_row_only and last_only.passed and not last_only.ok
    assert "the last bar was still forming" in last_only.summary()
    assert two_rows.mismatches == {**NO_MISMATCH, "po3": 1, "chart_bull": 1}
    assert not two_rows.last_row_only and not two_rows.passed


def test_cli_exit_codes(tmp_path, monkeypatch, capsys):
    candles = walk_1m()
    serve_walk(monkeypatch, candles)
    port = walk_port(candles)
    flipped = port.copy()
    flipped.loc[len(port) // 2, "chart_bull"] ^= 1 << CI_10M
    forming = port.copy()
    forming.loc[len(port) - 1, "close"] += TICK
    clean_csv = write_tv_csv(port, tmp_path / "btc_5m_clean.csv")
    flipped_csv = write_tv_csv(flipped, tmp_path / "btc_5m_flipped.csv")
    forming_csv = write_tv_csv(forming, tmp_path / "btc_5m_forming.csv")
    options = [*CLI_OPTIONS, "--cache-dir", str(tmp_path)]

    clean_code = main([str(clean_csv), *options])
    clean_out = capsys.readouterr().out
    flipped_code = main([str(flipped_csv), *options])
    flipped_out = capsys.readouterr().out
    forming_code = main([str(forming_csv), *options])
    forming_out = capsys.readouterr().out

    assert clean_code == 0
    assert "parity: OK; not compared: W" in clean_out
    assert flipped_code == 1
    assert "parity: MISMATCH" in flipped_out
    assert "chart_bull: 1" in flipped_out
    assert forming_code == 0
    assert "NOTE: the last bar was still forming" in forming_out


def test_cli_accepts_an_export_with_a_gap(tmp_path, monkeypatch, capsys):
    # A bar missing from the export (a feed gap) leaves the smallest spacing at the timeframe.
    candles = walk_1m()
    serve_walk(monkeypatch, candles)
    port = walk_port(candles)
    gapped = port.drop(index=len(port) // 2)
    csv = write_tv_csv(gapped, tmp_path / "btc_5m_gapped.csv")

    code = main([str(csv), *CLI_OPTIONS, "--cache-dir", str(tmp_path)])
    out = capsys.readouterr().out

    assert code == 0
    assert f"bars compared: {len(port) - 1}" in out
    assert "parity: OK; not compared: W" in out


@pytest.mark.parametrize("case", ["missing_file", "no_px_columns", "wrong_tf", "network_error"])
def test_cli_exits_2_on_unusable_input(case, tmp_path, monkeypatch, capsys):
    candles = walk_1m()
    serve_walk(monkeypatch, candles)
    csv = write_tv_csv(walk_port(candles), tmp_path / "btc_5m_export.csv")
    options = [*CLI_OPTIONS, "--cache-dir", str(tmp_path)]
    expected = {
        "missing_file": "missing.csv",
        "no_px_columns": "PX smt_chart_bull",
        "wrong_tf": "300 s apart",
        "network_error": "Binance is down",
    }[case]
    if case == "missing_file":
        csv = tmp_path / "missing.csv"
    elif case == "no_px_columns":
        csv = export_csv(
            tmp_path / "old.csv", UNIX_TIMES, ROWS_WITHOUT_LAST_PX, HEADER_WITHOUT_LAST_PX
        )
    elif case == "wrong_tf":
        options = ["--asset", "btc", "--tf", "15m", "--cache-dir", str(tmp_path)]
    else:

        def down(symbol, start_ts, end_ts, cache_dir):
            raise requests.ConnectionError("Binance is down")

        monkeypatch.setattr("po3bt.parity.load_1m", down)

    code = main([str(csv), *options])
    captured = capsys.readouterr()

    assert code == 2
    assert expected in captured.err
    assert captured.out == ""


def test_cli_lets_a_port_error_propagate(tmp_path, monkeypatch):
    # A ValueError from the port is a bug in the port, not a bad export.
    candles = walk_1m()
    serve_walk(monkeypatch, candles)
    csv = write_tv_csv(walk_port(candles), tmp_path / "btc_5m_export.csv")

    def broken(*args, **kwargs):
        raise ValueError("port bug")

    monkeypatch.setattr("po3bt.parity.smt_series", broken)

    with pytest.raises(ValueError, match="port bug") as raised:
        main([str(csv), *CLI_OPTIONS, "--cache-dir", str(tmp_path)])

    assert raised.type is ValueError
