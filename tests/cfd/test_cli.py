import json

import po3bt.cfd.__main__ as cli


def config(**over):
    return {
        "symbol": "XAU_USD", "kind": "metal", "mintick": 0.001,
        "correlates": [{"symbol": "XAG_USD"}], "start": "2026-10-19", "end": "2026-11-30",
        "holdout_weeks": 2, "cost": 0.1, "cycles": ["30M", "90M", "AM/PM", "SESS", "D"],
        "grid": {"tf_sets": [["5m"], ["5m", "15m"]], "rules": ["any", "all"],
                 "bias_tfs": [None, "5m", "1h"]},
        **over,
    }  # fmt: skip


def test_strategies_of_skips_all_on_one_tf_and_biases_not_above_the_signals():
    strategies = cli.strategies_of(config())

    keys = [s.key() for s in strategies]
    assert len(keys) == 6
    assert not any(s.rule == "all" and len(s.tfs) == 1 for s in strategies)
    assert {s.bias_tf for s in strategies} == {None, "1h"}
    assert all(s.trade.cost == 0.1 and s.trade.max_hold_s == 4 * 3600 for s in strategies)


def test_main_needs_the_oanda_token(tmp_path, monkeypatch, capsys):
    path = tmp_path / "cfd.json"
    path.write_text(json.dumps(config()), encoding="utf-8")
    monkeypatch.delenv("OANDA_TOKEN", raising=False)

    code = cli.main(["--config", str(path)])

    assert code == 2 and "OANDA_TOKEN" in capsys.readouterr().err


def test_main_prints_and_writes_the_report(tmp_path, monkeypatch, capsys, market_1m):
    chart, corr = market_1m
    by_symbol = {"XAU_USD": chart, "XAG_USD": corr}
    monkeypatch.setenv("OANDA_TOKEN", "t")
    monkeypatch.setattr(cli, "load_oanda_1m", lambda feed, symbol, *rest: by_symbol[symbol])
    path = tmp_path / "cfd.json"
    path.write_text(json.dumps(config()), encoding="utf-8")
    out = tmp_path / "out"

    code = cli.main(["--config", str(path), "--out", str(out)])

    assert code == 0
    printed = capsys.readouterr().out
    assert "walk-forward out-of-sample" in printed and "6 candidates tried" in printed
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert report["final_pick"] in printed
    assert (out / "candidates.csv").is_file() and (out / "oos_trades.csv").is_file()


def test_main_reports_a_feed_error(tmp_path, monkeypatch, capsys):
    def failing(*args):
        raise cli.FeedError("OANDA 401 on XAU_USD")

    monkeypatch.setenv("OANDA_TOKEN", "t")
    monkeypatch.setattr(cli, "load_oanda_1m", failing)
    path = tmp_path / "cfd.json"
    path.write_text(json.dumps(config()), encoding="utf-8")

    code = cli.main(["--config", str(path)])

    assert code == 2 and "feed: OANDA 401" in capsys.readouterr().err


def test_checklist_mode_prints_the_funnel_and_writes_the_setups(
    tmp_path, monkeypatch, capsys, market_1m
):
    chart, corr = market_1m
    by_symbol = {"XAU_USD": chart, "XAG_USD": corr}
    monkeypatch.setenv("OANDA_TOKEN", "t")
    monkeypatch.setattr(cli, "load_oanda_1m", lambda feed, symbol, *rest: by_symbol[symbol])
    loose = {"tf": "5m", "premium": False, "order_flow": False, "confirm": ["csd", "mss"]}
    path = tmp_path / "cfd.json"
    path.write_text(json.dumps(config(mode="checklist", checklist=loose)), encoding="utf-8")
    out = tmp_path / "out"

    code = cli.main(["--config", str(path), "--out", str(out)])

    assert code == 0
    printed = capsys.readouterr().out
    assert "90-minute setup funnel" in printed and "-- by label --" in printed
    assert (out / "setups.csv").is_file()
