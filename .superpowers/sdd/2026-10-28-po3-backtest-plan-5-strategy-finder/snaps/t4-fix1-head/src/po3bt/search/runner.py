import hashlib
import json
import math
import os
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

from po3bt.settings import BacktestSettings, settings_from_dict
from po3bt.sim.backtest import run_backtest
from po3bt.sim.memo import SeriesMemo

REPLACE_ATTEMPTS = 20
CHUNKS_PER_WORKER = 4


def bets_cache_dir(runs_root: Path, asset: str, duration: str, stamp: tuple) -> Path:
    digest = hashlib.sha1(repr(stamp).encode("utf-8")).hexdigest()[:12]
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
    bets_dir.mkdir(parents=True, exist_ok=True)
    paths = {s.settings_hash(): _bets_path(bets_dir, s.settings_hash()) for s in configs}
    pending = {s.settings_hash(): s for s in configs if not _done(bets_dir, s.settings_hash())}
    todo = sorted(pending.values(), key=group_key)
    total = len(todo)
    if total == 0:
        return paths
    size = max(1, math.ceil(total / (max(1, workers) * CHUNKS_PER_WORKER)))
    chunks = [[s.canonical_json() for s in todo[i : i + size]] for i in range(0, total, size)]
    done = 0
    if workers == 1:
        for chunk in chunks:
            done += len(_run_chunk(chunk, str(cache_dir), str(bets_dir)))
            if progress is not None:
                progress(done, total)
        return paths
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(_run_chunk, chunk, str(cache_dir), str(bets_dir)) for chunk in chunks
        ]
        try:
            for future in futures:
                done += len(future.result())
                if progress is not None:
                    progress(done, total)
        except BaseException:
            for future in futures:
                future.cancel()
            raise
    return paths


def _run_chunk(settings_json: list[str], cache_dir: str, bets_dir: str) -> list[str]:
    # Module-level with plain arguments so a spawned worker can run it. One memo per chunk:
    # the configurations of a chunk are grouped by group_key and share its series.
    memo = SeriesMemo()
    out = Path(bets_dir)
    out.mkdir(parents=True, exist_ok=True)
    hashes = []
    for text in settings_json:
        s = settings_from_dict(json.loads(text))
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
