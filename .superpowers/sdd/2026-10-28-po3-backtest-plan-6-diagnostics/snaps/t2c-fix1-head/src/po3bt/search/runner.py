import hashlib
import json
import math
import os
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import pandas as pd

from po3bt.data.binance import load_1m
from po3bt.settings import BacktestSettings, settings_from_dict
from po3bt.sim.backtest import (
    BET_DTYPES,
    COUNT_KEYS,
    _check_supported,
    candle_symbols,
    loaded_range,
    run_backtest,
)
from po3bt.sim.memo import SeriesMemo

REPLACE_ATTEMPTS = 20
CHUNKS_PER_WORKER = 4
MEMO_ENTRIES = 48  # above the working set of a run: ~25 entries for confluence on 3+3 tfs
ENGINE_VERSION = 1  # bump when a change to the engine alters bets without altering their schema


def bets_cache_dir(runs_root: Path, asset: str, duration: str, stamp: tuple) -> Path:
    # the engine fingerprint keeps bets of another schema or engine version from being reused
    fingerprint = (stamp, tuple(BET_DTYPES.items()), COUNT_KEYS, ENGINE_VERSION)
    digest = hashlib.sha1(repr(fingerprint).encode("utf-8")).hexdigest()[:12]
    return runs_root / "search" / "cache" / f"{asset}_{duration}_{digest}"


def group_key(s: BacktestSettings) -> tuple:
    """What the configurations of a chunk share in their memo keys; sorting by it groups them."""
    return (
        s.signal,
        s.mode,
        s.tfs,
        s.smt_tfs,
        tuple(sorted(s.smt.cycles)),
        s.smt.tol_pct,
        s.dr_width,
    )


def run_configs(
    configs: Sequence[BacktestSettings],
    cache_dir: Path,
    bets_dir: Path,
    workers: int = 1,
    progress: Callable[[int, int], None] | None = None,
) -> dict[str, Path]:
    """Backtest every configuration and write its bets and counts under bets_dir.

    A configuration whose parquet and counts files both exist and read back is skipped, so a
    rerun resumes. Returns each settings_hash mapped to its bets parquet.
    """
    if workers < 1:
        raise ValueError(f"workers must be at least 1, got {workers}")
    bets_dir.mkdir(parents=True, exist_ok=True)
    paths = {s.settings_hash(): _bets_path(bets_dir, s.settings_hash()) for s in configs}
    pending = {s.settings_hash(): s for s in configs if not _done(bets_dir, s.settings_hash())}
    todo = sorted(pending.values(), key=group_key)
    total = len(paths)
    done = total - len(todo)  # the skipped ones count as done
    if not todo:
        if progress is not None:
            progress(done, total)
        return paths
    size = max(1, math.ceil(len(todo) / (workers * CHUNKS_PER_WORKER)))
    chunks = [[s.canonical_json() for s in todo[i : i + size]] for i in range(0, len(todo), size)]
    if workers == 1:
        for chunk in chunks:
            done += len(_run_chunk(chunk, str(cache_dir), str(bets_dir)))
            if progress is not None:
                progress(done, total)
        return paths
    _warm_candles(todo, cache_dir)  # workers filling one cold cache together would collide
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(_run_chunk, chunk, str(cache_dir), str(bets_dir)) for chunk in chunks
        ]
        try:
            for future in as_completed(futures):
                done += len(future.result())
                if progress is not None:
                    progress(done, total)
        except BaseException:
            for future in futures:
                future.cancel()
            raise
    return paths


def _warm_candles(configs: Sequence[BacktestSettings], cache_dir: Path) -> None:
    # Load, once per symbol, the union of the ranges the configurations load, so the monthly
    # candle files exist before the workers read them.
    ranges: dict[str, tuple[int, int]] = {}
    for s in configs:
        _check_supported(s)  # the ValueError run_backtest gives, not a KeyError from the lookups
        start, end = loaded_range(s)
        for symbol in candle_symbols(s):
            low, high = ranges.get(symbol, (start, end))
            ranges[symbol] = (min(low, start), max(high, end))
    for symbol, (start, end) in ranges.items():
        load_1m(symbol, start, end, cache_dir)


def _run_chunk(settings_json: list[str], cache_dir: str, bets_dir: str) -> list[str]:
    # Module-level with plain arguments so a spawned worker can run it. One memo per chunk:
    # the configurations of a chunk are grouped by group_key and share its series.
    memo = SeriesMemo(max_entries=MEMO_ENTRIES)
    previous = None
    out = Path(bets_dir)
    out.mkdir(parents=True, exist_ok=True)
    hashes = []
    for text in settings_json:
        s = settings_from_dict(json.loads(text))
        key = group_key(s)
        if previous is not None and key != previous:
            # the old group's bars and series will not be asked for again; candles may be
            memo.discard(lambda entry: entry[1] in ("bars", "mid", "smt"))
        previous = key
        result = run_backtest(s, Path(cache_dir), memo)
        digest = s.settings_hash()
        _write_atomic(
            _bets_path(out, digest),
            lambda tmp, bets=result.bets: bets.to_parquet(tmp, index=False),
        )
        _write_atomic(
            _counts_path(out, digest),
            lambda tmp, counts=result.counts: tmp.write_text(json.dumps(counts), encoding="utf-8"),
        )
        hashes.append(digest)
    return hashes


def _bets_path(bets_dir: Path, digest: str) -> Path:
    return bets_dir / f"{digest}.parquet"


def _counts_path(bets_dir: Path, digest: str) -> Path:
    return bets_dir / f"{digest}.counts.json"


def _done(bets_dir: Path, digest: str) -> bool:
    # Both files exist and read back; a truncated parquet or bad JSON is recomputed.
    try:
        pd.read_parquet(_bets_path(bets_dir, digest))
        counts = json.loads(_counts_path(bets_dir, digest).read_text(encoding="utf-8"))
    except Exception:
        return False
    return isinstance(counts, dict)


def _write_atomic(path: Path, write: Callable[[Path], None]) -> None:
    # write to a temp file next to path, then os.replace it, so a reader never sees a partial one
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        write(temp)
        for attempt in range(REPLACE_ATTEMPTS):
            try:
                os.replace(temp, path)
                return
            except PermissionError:  # Windows: a reader has the file open for a moment
                if attempt == REPLACE_ATTEMPTS - 1:
                    raise
                time.sleep(0.05)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
