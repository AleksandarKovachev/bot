"""Combine the per-timeframe signals into one bet decision at a market window's start."""

from collections.abc import Mapping

import numpy as np
import pandas as pd

from po3bt.data.bars import ALL_TF_SECONDS

RULES = frozenset({"any", "all", "atleast"})
# The dir a timeframe has on a bar that fired both ways (its frame's reason "conflict"). It
# only goes into combine_dirs, which turns it into a conflict: no decision ever carries it.
CONFLICT_DIR = 2

TfArrays = Mapping[str, tuple[np.ndarray, np.ndarray]]


def prepare(per_tf: Mapping[str, pd.DataFrame]) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Extract (close_ts, dir) int64 arrays once per timeframe, for repeated decide_arrays calls.

    When a frame has a reason column, its bars with reason "conflict" (they fired both ways)
    get dir CONFLICT_DIR, so a decision that reads one is a conflict.
    """
    arrays = {}
    for tf, frame in per_tf.items():
        _tf_secs(tf)
        if len(frame) == 0:
            arrays[tf] = (np.empty(0, dtype="int64"), np.empty(0, dtype="int64"))
            continue
        directions = frame["dir"].to_numpy(dtype="int64")
        if "reason" in frame.columns:
            conflicted = frame["reason"].to_numpy() == "conflict"
            directions = np.where(conflicted, CONFLICT_DIR, directions).astype("int64")
        arrays[tf] = (frame["close_ts"].to_numpy(dtype="int64"), directions)
    return arrays


def decide(
    per_tf: Mapping[str, pd.DataFrame],
    decision_ts: int,
    window_secs: int,
    rule: str = "any",
    n: int = 1,
) -> tuple[int, list[str], str]:
    """Combine the timeframes' signals into (dir, tfs_fired, reason) at decision_ts.

    Each timeframe is read at its last bar with close_ts <= decision_ts, so a still-forming
    bar never leaks in. That bar is fresh when it closed inside the window, i.e. after
    decision_ts - window_secs; it fired when its dir is not 0. A bar that closed earlier is
    stale and counts as not fired. One that closed over a whole bar before the window
    started, or no bar at all, is missing (a data gap); if every timeframe is missing the
    reason is "no_data".

    Fired timeframes that disagree are a "conflict" under every rule, and so is a fresh bar
    whose own reason is "conflict" (it fired both ways). Otherwise "any" needs one fired,
    "all" needs every timeframe in per_tf fired, "atleast" needs n fired. tfs_fired is
    ordered by timeframe length; every non-signal result is (0, [], reason).

    Converts the frames on every call; in a loop over many decision times call prepare once
    and decide_arrays per decision instead.
    """
    return decide_arrays(prepare(per_tf), decision_ts, window_secs, rule, n)


def decide_arrays(
    arrays: TfArrays,
    decision_ts: int,
    window_secs: int,
    rule: str = "any",
    n: int = 1,
) -> tuple[int, list[str], str]:
    """decide on the output of prepare: the same rules without touching a DataFrame."""
    _check_rule(rule, n)
    fresh_after = decision_ts - window_secs
    dirs = {
        tf: _fresh_dir(close_ts, directions, decision_ts, fresh_after, _tf_secs(tf))
        for tf, (close_ts, directions) in arrays.items()
    }
    return combine_dirs(dirs, rule, n)


def combine_dirs(
    dirs: Mapping[str, int | None], rule: str, n: int
) -> tuple[int, list[str], str]:
    """Combine each timeframe's direction into (dir, tfs_fired, reason).

    A direction is +1 or -1 when the timeframe fired, 0 when it is silent or stale,
    CONFLICT_DIR when its bar fired both ways and None when it is missing (a data gap); if
    every timeframe is missing, or there are none, the reason is "no_data". A CONFLICT_DIR,
    or fired timeframes that disagree, is a "conflict" under every rule. Otherwise "any"
    needs one fired, "all" needs every timeframe in dirs fired, "atleast" needs n fired.
    tfs_fired is ordered by timeframe length; every non-signal result is (0, [], reason),
    so the result's dir is always -1, 0 or +1.

    Shared by decide_arrays, which reads the directions off closed bars, and by callers that
    get them from a still-forming bar.
    """
    _check_rule(rule, n)
    fired: list[tuple[int, str, int]] = []
    missing = 0
    conflicted = False
    for tf, direction in dirs.items():
        tf_secs = _tf_secs(tf)
        if direction is None:
            missing += 1
        elif direction == CONFLICT_DIR:
            conflicted = True
        elif direction != 0:
            fired.append((tf_secs, tf, direction))

    if missing == len(dirs):
        return 0, [], "no_data"
    fired_dirs = {direction for _, _, direction in fired}
    if conflicted or len(fired_dirs) > 1:
        return 0, [], "conflict"
    if not fired:
        return 0, [], "none"
    if rule == "all" and len(fired) < len(dirs):
        return 0, [], "none"
    if rule == "atleast" and len(fired) < n:
        return 0, [], "none"
    fired.sort()
    return fired_dirs.pop(), [tf for _, tf, _ in fired], "signal"


def _check_rule(rule: str, n: int) -> None:
    if rule not in RULES:
        raise ValueError(f"unknown rule {rule!r}, expected one of {sorted(RULES)}")
    if n < 1:
        raise ValueError(f"n must be at least 1, got {n}")


def _tf_secs(tf: str) -> int:
    tf_secs = ALL_TF_SECONDS.get(tf)
    if tf_secs is None:
        raise ValueError(f"unsupported timeframe {tf!r}, expected one of {list(ALL_TF_SECONDS)}")
    return tf_secs


def _fresh_dir(
    close_ts: np.ndarray, directions: np.ndarray, decision_ts: int, fresh_after: int, tf_secs: int
) -> int | None:
    last = int(close_ts.searchsorted(decision_ts, side="right")) - 1
    if last < 0 or close_ts[last] <= fresh_after - tf_secs:
        return None
    if close_ts[last] <= fresh_after:
        return 0
    return int(directions[last])
