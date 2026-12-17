import math
from collections import Counter
from datetime import datetime

import pytest

from po3bt.cfd.matrix import MatrixCfg, build_matrix_inputs, find_matrix_setups
from po3bt.indicator.sweeper import liquidity_table
from po3bt.timeutil import NY
from replay.expected import (
    EXTRA_BOUND,
    KNOWN_MISSES,
    SEEN,
    TABLES,
    TOLERANCE,
    day_offset,
    ny_ts,
)

FOUND = [i for i in range(len(SEEN)) if i not in KNOWN_MISSES]


@pytest.fixture(scope="module")
def ours(nq_1m, spx_1m, dow_1m):
    """Our setups (default MatrixCfg) and each replay day's offset (their price minus ours)."""
    inputs = {"NAS100ft": build_matrix_inputs(nq_1m, [spx_1m, dow_1m]),
              "DJ30ft": build_matrix_inputs(dow_1m, [nq_1m, spx_1m])}  # fmt: skip
    setups = {symbol: find_matrix_setups(m, MatrixCfg()) for symbol, m in inputs.items()}
    offsets = {}
    for (symbol, day), table in TABLES.items():
        frame = liquidity_table(inputs[symbol].levels, ny_ts(day, table.as_of) + 120)
        cells = {f"{r.row} H": r.high for r in frame.itertuples()}
        cells |= {f"{r.row} L": r.low for r in frame.itertuples()}
        offsets[(symbol, day)] = day_offset(table.cells, cells)
    return setups, offsets


def candidates(seen, setups):
    s = setups[seen.symbol]
    lo, hi = (ny_ts(seen.day, t) for t in seen.decision)
    keep = (s["dir"] == seen.dir) & (s["decision_ts"] >= lo) & (s["decision_ts"] <= hi)
    if seen.setup:
        keep &= s["setup"] == seen.setup
    return s[keep]


def mismatches(seen, row, offset: float) -> dict[str, str]:
    """Every shown field of the screenshot setup that our row does not reproduce."""
    tol, skip, bad = TOLERANCE[seen.symbol], dict(seen.unasserted), {}

    def check(field, ok, why):
        if getattr(seen, field) is not None and field not in skip and not ok:
            bad[field] = why

    def price(field, ours):
        theirs = getattr(seen, field)
        if theirs is not None:
            ok = abs(theirs - offset - ours) <= tol
            check(field, ok, f"{theirs} vs ours {ours + offset:.2f}")

    def name(field, ours):
        theirs = getattr(seen, field)
        check(field, theirs in ours.split(" · "), f"{theirs} vs {ours}")

    check("label", row.label == seen.label, f"{seen.label} vs {row.label}")
    name("level", row.level)
    name("t1_name", row.t1_name)
    name("t2_name", row.t2_name)
    for field, ours in (("t1", row.t1), ("t2", row.t2), ("extreme", row.extreme),
                        ("stop", row.stop)):  # fmt: skip
        price(field, ours)
    if seen.entry is not None:
        limits = [x for x in (row.limit_edge, row.limit_ce) if not math.isnan(x)]
        best = min(limits, key=lambda x: abs(seen.entry - offset - x)) if limits else math.inf
        price("entry", best)
    check("phase", row.phase == seen.phase, f"{seen.phase} vs {row.phase}")
    check("macro", row.macro == seen.macro, f"{seen.macro} vs {row.macro}")
    check("smt", (row.smt != "") == seen.smt, f"{seen.smt} vs {row.smt!r}")
    return bad


def best_match(i, setups, offsets):
    seen = SEEN[i]
    rows = list(candidates(seen, setups).itertuples(index=False))
    scored = [(mismatches(seen, r, offsets[(seen.symbol, seen.day)]), r) for r in rows]
    return min(scored, key=lambda x: len(x[0])) if scored else ({"found": "none"}, None)


@pytest.mark.parametrize("i", FOUND)
def test_every_seen_setup_is_found(i, ours):
    assert len(candidates(SEEN[i], ours[0])) > 0


@pytest.mark.parametrize("i", FOUND)
def test_the_found_setups_match_the_screenshot(i, ours):
    bad, _ = best_match(i, *ours)

    assert bad == {}


@pytest.mark.parametrize("i", sorted(KNOWN_MISSES))
def test_known_misses_are_still_missed(i, ours):
    bad, _ = best_match(i, *ours)

    assert bad != {}  # reproduced now: remove it from KNOWN_MISSES


def test_extra_setups_per_session_stay_bounded(ours):
    setups, offsets = ours
    matched = set()
    for i in FOUND:
        _, row = best_match(i, setups, offsets)
        if row is not None:
            matched.add((SEEN[i].symbol, row.decision_ts, row.setup, row.dir))
    days = {(s.symbol, s.day) for s in SEEN}
    extra = Counter()
    for symbol, frame in setups.items():
        for r in frame.itertuples(index=False):
            day = datetime.fromtimestamp(r.decision_ts, tz=NY).date().isoformat()
            if (symbol, day) in days and (symbol, r.decision_ts, r.setup, r.dir) not in matched:
                extra[(symbol, day, r.label[:2], r.setup)] += 1
    print("\nextra setups per day, session block and type:", dict(sorted(extra.items())))

    assert max(extra.values()) <= EXTRA_BOUND
