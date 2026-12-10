from pathlib import Path

import pytest

from po3bt.live.config import ConfigError, load_config, parse_config

EXAMPLE = Path(__file__).parents[2] / "config" / "live.example.json"


def instrument(**over):
    return {"feed": "oanda", "symbol": "XAU_USD", "kind": "metal", "mintick": 0.001,
            "correlates": [{"symbol": "XAG_USD", "short": "AG"}], **over}  # fmt: skip


def test_example_config_loads():
    cfg = load_config(EXAMPLE)

    assert cfg.timeframes == ("1m", "5m", "15m", "1h")
    assert cfg.feeds() == {"oanda", "binance"}
    gold = cfg.instruments[0]
    assert (gold.symbol, gold.kind, gold.correlates[0].short) == ("XAU_USD", "metal", "AG")
    assert cfg.alerts["new"] and not cfg.alerts["broken"]


def test_timeframes_are_sorted_and_an_instrument_may_override_them():
    raw = {"timeframes": ["1h", "1m"], "instruments": [instrument(), instrument(timeframes=["4h"])]}

    cfg = parse_config(raw)

    assert cfg.timeframes == ("1m", "1h")
    assert cfg.timeframes_of(cfg.instruments[0]) == ("1m", "1h")
    assert cfg.timeframes_of(cfg.instruments[1]) == ("4h",)


@pytest.mark.parametrize(
    "raw, match",
    [
        ({"instruments": []}, "no instruments"),
        ({"instruments": [instrument(feed="unknown")]}, "feed"),
        ({"instruments": [instrument(kind="stock")]}, "kind"),
        ({"instruments": [instrument(mintick=0)]}, "mintick"),
        ({"instruments": [instrument(correlates=[{"symbol": s} for s in "ABCD"])]}, "at most 3"),
        ({"instruments": [{"feed": "oanda"}]}, "symbol"),
        ({"timeframes": ["2m"], "instruments": [instrument()]}, "timeframes"),
        ({"cycles": ["2M"], "instruments": [instrument()]}, "cycles"),
        ({"alerts": {"loud": True}, "instruments": [instrument()]}, "unknown alert"),
        ({"tolerance_pct": -1, "instruments": [instrument()]}, "tolerance"),
    ],
)
def test_invalid_configs_are_rejected(raw, match):
    with pytest.raises(ConfigError, match=match):
        parse_config(raw)


def test_a_file_that_is_not_json_is_rejected(tmp_path):
    path = tmp_path / "live.json"
    path.write_text("{oops", encoding="utf-8")

    with pytest.raises(ConfigError, match="not valid JSON"):
        load_config(path)


def test_the_example_pairs_wti_with_brent_and_an_inverted_usd_cad():
    cfg = load_config(EXAMPLE)

    wti = next(inst for inst in cfg.instruments if inst.symbol == "WTICO_USD")

    assert [(c.symbol, c.short, c.inverted) for c in wti.correlates] == [
        ("BCO_USD", "BR", False), ("USD_CAD", "UC", True)]
