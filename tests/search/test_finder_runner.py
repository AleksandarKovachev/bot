import dataclasses
import json
from concurrent.futures import Future

import pandas as pd
import pandas.testing as pdt
import pytest
from fixtures.synthetic_cache import build_synthetic_cache

from po3bt.indicator.smt import CORRELATES
from po3bt.search import runner
from po3bt.search.runner import bets_cache_dir, group_key, run_configs
from po3bt.settings import settings_from_dict
from po3bt.sim import backtest
from po3bt.sim.backtest import run_backtest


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

    assert a == tmp_path / "search" / "cache" / "btc_5m_b05fa5881ff6"
    assert a != b


def test_group_key_ignores_the_state_and_fill(configs):
    a, _, c, d = configs

    assert group_key(c) == group_key(d)
    assert group_key(a) != group_key(c)
    assert group_key(dataclasses.replace(c, fill="trades")) == group_key(c)


def test_run_configs_writes_bets_and_counts_per_hash(tmp_path, configs):
    bets_dir = tmp_path / "bets"
    seen = []

    by_hash = {s.settings_hash(): s for s in configs}

    paths = run_configs(
        configs, tmp_path / "cache", bets_dir, progress=lambda d, t: seen.append((d, t))
    )

    assert set(paths) == {s.settings_hash() for s in configs}
    for digest, path in paths.items():
        assert path == bets_dir / f"{digest}.parquet"
        assert path.exists()
        counts = json.loads((bets_dir / f"{digest}.counts.json").read_text())
        expected = run_backtest(by_hash[digest], tmp_path / "cache")
        assert counts == expected.counts
        pdt.assert_frame_equal(pd.read_parquet(path), expected.bets, check_dtype=False)
    assert seen == [(1, 4), (2, 4), (3, 4), (4, 4)]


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


def test_run_configs_counts_the_skipped_configs_as_done(tmp_path, configs):
    run_configs(configs[:3], tmp_path / "cache", tmp_path / "bets")
    seen = []

    run_configs(configs, tmp_path / "cache", tmp_path / "bets", progress=lambda *a: seen.append(a))

    assert seen == [(4, 4)]


def test_run_configs_rejects_fewer_than_one_worker(tmp_path, configs):
    with pytest.raises(ValueError, match="workers"):
        run_configs(configs, tmp_path / "cache", tmp_path / "bets", workers=0)


def test_run_configs_runs_in_group_order_in_chunks_of_the_formula(tmp_path, configs, monkeypatch):
    base = configs[0]
    many = [dataclasses.replace(base, stake=float(10 + i)) for i in range(9)]
    many += [dataclasses.replace(configs[2], stake=float(10 + i)) for i in range(2)]
    sizes = []
    order = []
    real = runner._run_chunk

    def spy(chunk, cache_dir, bets_dir):
        sizes.append(len(chunk))
        order.extend(group_key(settings_from_dict(json.loads(text))) for text in chunk)
        return real(chunk, cache_dir, bets_dir)

    monkeypatch.setattr(runner, "_run_chunk", spy)

    run_configs(many[::-1], tmp_path / "cache", tmp_path / "bets")

    assert sizes == [3, 3, 3, 2]  # ceil(11 / (1 * 4)) = 3
    assert order == sorted(order)


def test_run_configs_warms_each_symbol_once_before_the_workers(tmp_path, configs, monkeypatch):
    warmed = []
    monkeypatch.setattr(runner, "load_1m", lambda symbol, *a: warmed.append(symbol))
    monkeypatch.setattr(runner, "ProcessPoolExecutor", InlinePool)

    run_configs(configs, tmp_path / "cache", tmp_path / "bets", workers=2)

    assert sorted(warmed) == sorted({"BTCUSDT", *CORRELATES["btc"]})
    assert len(warmed) == len(set(warmed))


def test_run_configs_names_the_candle_phase_before_it_starts(tmp_path, configs, monkeypatch):
    events = []
    monkeypatch.setattr(runner, "load_1m", lambda symbol, *a: events.append("load"))
    monkeypatch.setattr(runner, "ProcessPoolExecutor", InlinePool)

    run_configs(configs, tmp_path / "cache", tmp_path / "bets", workers=2, status=events.append)

    assert events[0] == "loading candles"
    assert events.count("loading candles") == 1 and "load" in events


class InlinePool:
    # runs the chunks in this process, so the parent's warm-up can be observed
    def __init__(self, max_workers):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def submit(self, fn, *args):
        future = Future()
        future.set_result(fn(*args))
        return future


def test_warm_range_is_the_union_of_every_configs_loaded_range(tmp_path, configs, monkeypatch):
    base = configs[0]
    longer = dataclasses.replace(base, vol_filter="low", end_ts=base.end_ts + 3600)
    warmed = []
    monkeypatch.setattr(
        runner, "load_1m", lambda symbol, start, end, _: warmed.append((symbol, start, end))
    )
    monkeypatch.setattr(runner, "ProcessPoolExecutor", InlinePool)
    monkeypatch.setattr(runner, "_run_chunk", lambda chunk, *a: [None] * len(chunk))
    ranges = [backtest.loaded_range(s) for s in (base, longer)]

    run_configs([base, longer], tmp_path / "cache", tmp_path / "bets", workers=2)

    assert ranges[0] != ranges[1]
    assert warmed == [("BTCUSDT", min(r[0] for r in ranges), max(r[1] for r in ranges))]


def test_run_configs_with_workers_rejects_an_unsupported_asset_as_run_backtest_does(
    tmp_path, configs
):
    bad = dataclasses.replace(configs[0], asset="nope")

    with pytest.raises(ValueError, match="unsupported asset"):
        run_configs([bad], tmp_path / "cache", tmp_path / "bets", workers=2)
