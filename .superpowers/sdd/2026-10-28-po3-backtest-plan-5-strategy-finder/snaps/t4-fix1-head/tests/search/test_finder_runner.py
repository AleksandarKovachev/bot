import dataclasses
import json

import pandas as pd
import pandas.testing as pdt
import pytest
from fixtures.synthetic_cache import build_synthetic_cache

from po3bt.search import runner
from po3bt.search.runner import bets_cache_dir, group_key, run_configs
from po3bt.sim import backtest


@pytest.fixture
def configs(tmp_path):
    base = build_synthetic_cache(tmp_path / "cache", correlates=True)
    return [
        base,
        dataclasses.replace(base, tfs=("1m",)),
        dataclasses.replace(base, signal="smt"),
        dataclasses.replace(
            base, signal="smt", smt=dataclasses.replace(base.smt, state="on_chart")
        ),
    ]


def spy_on_backtests(monkeypatch):
    calls = []
    real = backtest.run_backtest

    def spy(s, cache_dir, memo=None):
        calls.append(s.settings_hash())
        return real(s, cache_dir, memo)

    monkeypatch.setattr(runner, "run_backtest", spy)
    return calls


def test_bets_cache_dir_is_keyed_by_the_asset_duration_and_stamp(tmp_path):
    a = bets_cache_dir(tmp_path, "btc", "5m", (1, 2, 3, 4))
    b = bets_cache_dir(tmp_path, "btc", "5m", (1, 2, 3, 5))

    assert a.parent == tmp_path / "search" / "cache"
    assert a.name.startswith("btc_5m_")
    assert a != b


def test_group_key_ignores_the_state_and_fill(configs):
    a, _, c, d = configs

    assert group_key(c) == group_key(d)
    assert group_key(a) != group_key(c)
    assert group_key(dataclasses.replace(c, fill="trades")) == group_key(c)


def test_run_configs_writes_bets_and_counts_per_hash(tmp_path, configs):
    bets_dir = tmp_path / "bets"
    seen = []

    paths = run_configs(
        configs, tmp_path / "cache", bets_dir, progress=lambda d, t: seen.append((d, t))
    )

    assert set(paths) == {s.settings_hash() for s in configs}
    for digest, path in paths.items():
        assert path == bets_dir / f"{digest}.parquet"
        assert path.exists()
        counts = json.loads((bets_dir / f"{digest}.counts.json").read_text())
        assert counts["windows"] > 0
    assert seen[-1] == (len(configs), len(configs))


def test_run_configs_a_second_call_computes_nothing(tmp_path, configs, monkeypatch):
    run_configs(configs, tmp_path / "cache", tmp_path / "bets")
    calls = spy_on_backtests(monkeypatch)

    run_configs(configs, tmp_path / "cache", tmp_path / "bets")

    assert calls == []


def test_run_configs_recomputes_a_truncated_parquet_or_bad_counts(tmp_path, configs, monkeypatch):
    bets_dir = tmp_path / "bets"
    paths = run_configs(configs, tmp_path / "cache", bets_dir)
    first, second = configs[0], configs[1]
    good = pd.read_parquet(paths[first.settings_hash()])
    paths[first.settings_hash()].write_bytes(b"PAR1 truncated")
    (bets_dir / f"{second.settings_hash()}.counts.json").write_text("{bad")
    calls = spy_on_backtests(monkeypatch)

    run_configs(configs, tmp_path / "cache", bets_dir)

    assert sorted(calls) == sorted([first.settings_hash(), second.settings_hash()])
    pdt.assert_frame_equal(pd.read_parquet(paths[first.settings_hash()]), good)


def test_run_configs_with_two_workers_gives_the_same_files(tmp_path, configs):
    one = run_configs(configs, tmp_path / "cache", tmp_path / "one", workers=1)
    two = run_configs(configs, tmp_path / "cache", tmp_path / "two", workers=2)

    assert set(one) == set(two)
    for digest in one:
        pdt.assert_frame_equal(pd.read_parquet(one[digest]), pd.read_parquet(two[digest]))
        assert (tmp_path / "one" / f"{digest}.counts.json").read_text() == (
            tmp_path / "two" / f"{digest}.counts.json"
        ).read_text()


def test_run_configs_shares_series_within_a_chunk(tmp_path, configs, monkeypatch):
    smt_calls = []
    real = backtest.smt_series
    monkeypatch.setattr(
        backtest, "smt_series", lambda *a, **k: smt_calls.append(1) or real(*a, **k)
    )

    chunk = [s.canonical_json() for s in configs[2:]]

    runner._run_chunk(chunk, str(tmp_path / "cache"), str(tmp_path / "bets"))

    assert len(smt_calls) == 1


