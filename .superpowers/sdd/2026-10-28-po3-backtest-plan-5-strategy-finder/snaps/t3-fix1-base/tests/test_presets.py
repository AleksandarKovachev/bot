import json
from pathlib import Path

import pytest

from po3bt import presets
from po3bt.presets import (
    STRATEGIES_ENV,
    Preset,
    apply_preset,
    default_dir,
    delete_preset,
    list_presets,
    preset_from_settings,
    save_preset,
)
from po3bt.settings import BacktestSettings

BASE = BacktestSettings(asset="eth", duration="15m", start_ts=100, end_ts=900, holdout_frac=0.5)
BUILTIN_DIR = Path(presets.__file__).resolve().parents[2] / "strategies"
EXPECTED_BUILTINS = {
    "Baseline: Always Up": ("baseline", "up"),
    "Baseline: Always Down": ("baseline", "down"),
    "Baseline: Momentum": ("baseline", "momentum"),
    "Baseline: Mean reversion": ("baseline", "mean_reversion"),
    "Baseline: Pre-start drift": ("baseline", "drift"),
    "Mid reaction (default)": ("mid", "momentum"),
    "SMT (default)": ("smt", "momentum"),
    "Confluence (default)": ("confluence", "momentum"),
}


def user_preset(name="My Strat", **overrides):
    s = BacktestSettings(asset="btc", duration="5m", start_ts=1, end_ts=2, **overrides)
    return preset_from_settings(name, "desc", "user", s)


def with_source(p, source):
    return Preset(p.name, p.description, source, p.created, p.settings)


def test_default_dir_honours_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv(STRATEGIES_ENV, str(tmp_path))

    assert default_dir() == tmp_path


def test_default_dir_falls_back_to_the_repo_strategies(monkeypatch):
    monkeypatch.delenv(STRATEGIES_ENV, raising=False)

    assert default_dir() == BUILTIN_DIR


def test_preset_drops_excluded_keys_and_apply_takes_them_from_base():
    p = user_preset(stake=25.0, signal="smt")

    assert not set(presets.PRESET_EXCLUDED) & set(p.settings)
    applied = apply_preset(p, BASE)
    assert (applied.asset, applied.duration, applied.start_ts, applied.end_ts) == (
        "eth",
        "15m",
        100,
        900,
    )
    assert applied.holdout_frac == 0.5
    assert (applied.stake, applied.signal) == (25.0, "smt")


def test_save_list_and_delete(tmp_path):
    p = user_preset("My Strat: v2!")

    path = save_preset(tmp_path, p)

    assert path == tmp_path / "my-strat-v2.json"
    listed, warnings = list_presets(tmp_path)
    assert listed == [p] and warnings == []
    delete_preset(tmp_path, "My Strat: v2!")
    assert list_presets(tmp_path) == ([], [])


def test_save_overwrites_a_user_preset_of_the_same_name(tmp_path):
    save_preset(tmp_path, user_preset(stake=5.0))
    save_preset(tmp_path, user_preset(stake=7.0))

    listed, _ = list_presets(tmp_path)

    assert [p.settings["stake"] for p in listed] == [7.0]


def test_list_puts_builtins_first_then_sorts_by_name(tmp_path):
    save_preset(tmp_path, user_preset("b"))
    save_preset(tmp_path, user_preset("a"))
    presets.write_preset_file(
        tmp_path / "whatever.json", with_source(user_preset("z builtin"), "builtin")
    )

    listed, _ = list_presets(tmp_path)

    assert [p.name for p in listed] == ["z builtin", "a", "b"]


def test_builtin_refuses_overwrite_and_delete(tmp_path):
    builtin = with_source(user_preset("Core"), "builtin")
    presets.write_preset_file(tmp_path / "core-file.json", builtin)

    with pytest.raises(ValueError):
        save_preset(tmp_path, user_preset("Core"))
    with pytest.raises(ValueError):
        delete_preset(tmp_path, "Core")
    with pytest.raises(ValueError):
        save_preset(tmp_path, builtin)
    assert (tmp_path / "core-file.json").exists()


def test_delete_unknown_name_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        delete_preset(tmp_path, "nope")


def test_corrupt_and_invalid_files_are_skipped_with_warnings(tmp_path):
    save_preset(tmp_path, user_preset("ok"))
    (tmp_path / "corrupt.json").write_text("{not json")
    bad = user_preset("bad")
    (tmp_path / "unknown.json").write_text(
        json.dumps({**bad.__dict__, "settings": {**bad.settings, "bogus_key": 1}})
    )
    (tmp_path / "nokeys.json").write_text("{}")

    listed, warnings = list_presets(tmp_path)

    assert [p.name for p in listed] == ["ok"]
    assert len(warnings) == 3
    assert any("corrupt.json" in w for w in warnings)
    assert any("unknown.json" in w and "bogus_key" in w for w in warnings)


def test_the_builtin_files_load_and_apply():
    listed, warnings = list_presets(BUILTIN_DIR)

    assert warnings == []
    assert {p.name for p in listed} == set(EXPECTED_BUILTINS)
    assert all(p.source == "builtin" for p in listed)
    for p in listed:
        signal, baseline = EXPECTED_BUILTINS[p.name]
        applied = apply_preset(p, BASE)
        assert applied.signal == signal
        assert applied.baseline == baseline
        assert applied.asset == "eth"


def test_save_refuses_a_different_preset_with_the_same_slug(tmp_path):
    save_preset(tmp_path, user_preset("My test"))

    with pytest.raises(ValueError, match="my-test.json already holds preset 'My test'"):
        save_preset(tmp_path, user_preset("my-test"))
    assert [p.name for p in list_presets(tmp_path)[0]] == ["My test"]


def test_save_refuses_a_slug_that_holds_an_unreadable_file(tmp_path):
    (tmp_path / "my-test.json").write_text("{not json")

    with pytest.raises(ValueError, match="already holds"):
        save_preset(tmp_path, user_preset("My test"))


def test_save_never_touches_a_builtin_through_a_matching_slug(tmp_path):
    builtin = with_source(user_preset("Baseline: Always Up"), "builtin")
    presets.write_preset_file(tmp_path / "baseline-up.json", builtin)
    before = (tmp_path / "baseline-up.json").read_text()

    with pytest.raises(ValueError):
        save_preset(tmp_path, user_preset("Baseline Up"))
    assert (tmp_path / "baseline-up.json").read_text() == before


def test_resaving_the_same_user_name_updates_it(tmp_path):
    save_preset(tmp_path, user_preset("My test", stake=5.0))

    path = save_preset(tmp_path, user_preset("My test", stake=9.0))

    assert path.name == "my-test.json"
    assert [p.settings["stake"] for p in list_presets(tmp_path)[0]] == [9.0]


def test_a_user_file_named_like_a_builtin_loses_to_the_builtin(tmp_path):
    presets.write_preset_file(
        tmp_path / "a-user.json", user_preset("Core", stake=1.0)
    )
    presets.write_preset_file(
        tmp_path / "z-builtin.json", with_source(user_preset("Core", stake=2.0), "builtin")
    )

    listed, warnings = list_presets(tmp_path)

    assert [(p.source, p.settings["stake"]) for p in listed] == [("builtin", 2.0)]
    assert len(warnings) == 1 and "a-user.json" in warnings[0]
    with pytest.raises(ValueError):
        delete_preset(tmp_path, "Core")


def test_among_user_files_with_one_name_the_first_by_file_name_wins(tmp_path):
    presets.write_preset_file(tmp_path / "b.json", user_preset("Dup", stake=2.0))
    presets.write_preset_file(tmp_path / "a.json", user_preset("Dup", stake=1.0))

    listed, warnings = list_presets(tmp_path)

    assert [p.settings["stake"] for p in listed] == [1.0]
    assert len(warnings) == 1 and "b.json" in warnings[0]


def write_raw(path, **changes):
    values = {
        "name": "x",
        "description": "d",
        "source": "user",
        "created": "c",
        "settings": user_preset().settings,
    }
    values.update(changes)
    values = {k: v for k, v in values.items() if v is not ...}
    path.write_text(json.dumps(values))


@pytest.mark.parametrize(
    "changes",
    [
        {"settings": {**user_preset().settings, "asset": "btc"}},
        {"source": "bogus"},
        {"settings": ...},
        {"settings": []},
        {"description": 5},
        {"created": 5},
        {"source": ["user"]},
    ],
)
def test_invalid_preset_files_are_skipped_with_a_warning(tmp_path, changes):
    write_raw(tmp_path / "bad.json", **changes)

    listed, warnings = list_presets(tmp_path)

    assert listed == []
    assert len(warnings) == 1 and "bad.json" in warnings[0]
