import math

import numpy as np
import pytest

from po3bt.cfd.matrix import MatrixCfg, MatrixInputs, find_matrix_setups, liquidity, matrix_grid

T0 = 1_800_000_000 // 60 * 60
DAY = 739_000
CYCLE = T0  # one LO M 90m cycle holds every bar


def inputs(bars, *, pch90=110.0, pcl90=100.0, purge_at=None, pch30=108.0, sweep_at=None,
           smt30=(), swing_low=105.0, phases=None, levels=(), cycles=None):  # fmt: skip
    """MatrixInputs of 1m bars given as (high, low, close); one LO M cycle, NY day DAY."""
    n = len(bars)
    ts = T0 + 60 * np.arange(n, dtype=np.int64)
    high = np.array([b[0] for b in bars])
    low = np.array([b[1] for b in bars])

    def taken(at):
        return np.where((at is not None) & (ts >= (ts[at] if at is not None else 0)),
                        ts[at] if at is not None else -1, -1)  # fmt: skip

    smt = np.zeros(n, dtype=np.int64)
    for i in smt30:
        smt[i] = -1
    flat = np.full(n, math.nan)
    return MatrixInputs(
        ts, high, low, np.array([b[2] for b in bars]), np.full(n, DAY),
        np.full(n, "LO M"), np.array(phases or ["M"] * n), np.full(n, CYCLE),
        np.full(n, pch90), np.full(n, pcl90), taken(purge_at), np.full(n, -1),
        np.full(n, pch30), flat, taken(sweep_at), np.full(n, -1),
        np.full(n, -1), np.zeros(n, dtype=bool), flat, np.full(n, swing_low),
        {"30m+": smt, "any": smt}, list(levels), cycles or {}, np.full(n, n - 1),
        np.full(n, "LO"),
    )  # fmt: skip


def low_level(name, price, n, untaken=True):
    return (name, np.full(n, math.nan), np.full(n, price), np.full(n, False), np.full(n, untaken))


PURGE_BARS = [(108.0, 106.0, 107.0), (109.0, 106.5, 108.0), (111.0, 108.5, 110.5),
              (110.8, 107.0, 107.5), (108.0, 105.5, 106.0), (106.5, 104.0, 104.5),
              (105.0, 103.5, 104.0)]  # fmt: skip


def test_purge_and_revert_confirms_by_mss_with_the_smt_at_the_sweep():
    m = inputs(PURGE_BARS, purge_at=2, smt30=[3], levels=[low_level("PD", 95.0, 7)])

    setups = find_matrix_setups(m, MatrixCfg("purge", "30m+", "mss"))

    row = setups.iloc[0]
    # Purged 110 at bar 2; bar 5 closes 104.5 below the swing low 105 (MSS): decided at its close.
    assert len(setups) == 1 and (row.dir, row.decision_ts, row.sweep_ts) == (-1, T0 + 360, T0 + 120)
    assert (row.extreme, row.t1, row.t2) == (111.0, 100.0, 95.0)  # the sweep high; DOL; next
    assert (row.label, row.phase, row.smt) == ("LO M", "M", "30m+")


def test_the_smt_must_be_at_the_sweep_unless_none_is_asked():
    late = inputs(PURGE_BARS + [(104.0, 103.0, 103.5)] * 10, purge_at=2, smt30=[15])

    found = find_matrix_setups(late, MatrixCfg("purge", "30m+", "mss"))
    without = find_matrix_setups(late, MatrixCfg("purge", "none", "mss"))

    assert found.empty  # bar 15 is more than 10 bars after the sweep
    assert len(without) == 1 and without["smt"].iat[0] == "-"


def test_the_reclaim_confirmation_is_a_close_back_below_the_purged_high():
    m = inputs(PURGE_BARS, purge_at=2, smt30=[2])

    row = find_matrix_setups(m, MatrixCfg("purge", "30m+", "reclaim")).iloc[0]

    assert row.decision_ts == T0 + 240  # bar 3 closes 107.5 < 110


def test_sweep_reversal_targets_the_two_nearest_untaken_lows():
    bars = [(107.0, 105.0, 106.0), (107.5, 106.0, 107.0), (109.0, 107.0, 108.5),
            (108.6, 106.5, 107.5)]  # fmt: skip
    levels = [low_level("Asia", 104.0, 4), low_level("London", 102.0, 4),
              low_level("PD", 106.8, 4, untaken=False)]  # fmt: skip
    m = inputs(bars, sweep_at=2, smt30=[2], levels=levels)

    row = find_matrix_setups(m, MatrixCfg("sweep", "30m+")).iloc[0]

    # Took the previous 30m high 108 at bar 2, back below at bar 3; PD's low is already taken.
    assert (row.decision_ts, row.dir, row.extreme) == (T0 + 240, -1, 109.0)
    assert (row.t1, row.t2) == (104.0, 102.0)


def test_the_a_m_filter_drops_an_extreme_printed_in_a_d_cycle():
    m = inputs(PURGE_BARS, purge_at=2, smt30=[2], phases=["D"] * 7)

    assert find_matrix_setups(m, MatrixCfg("purge", "30m+", "mss", "AM")).empty
    assert len(find_matrix_setups(m, MatrixCfg("purge", "30m+", "mss"))) == 1


def test_a_finished_cycle_low_stays_liquidity_until_price_trades_below_it():
    bars = [(106.0, 103.0, 104.0), (105.0, 104.0, 104.5), (105.0, 102.5, 103.0)]
    m = inputs(bars, cycles={DAY: [(0, "LO A", 106.0, 103.0)]})

    before = liquidity(m, 1, -1, 104.5)
    after = liquidity(m, 2, -1, 104.5)

    assert before == [(103.0, "LO A")] and after == []


def test_the_grid_and_the_config_checks():
    grid = matrix_grid()

    assert len(grid) == 36 and len({c.key() for c in grid}) == 36
    assert sum(c.setup == "purge" for c in grid) == 24
    with pytest.raises(ValueError, match="smt"):
        MatrixCfg("purge", smt="all")
