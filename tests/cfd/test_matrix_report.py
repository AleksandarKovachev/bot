import math

import numpy as np
import pandas as pd
import pytest

from po3bt.cfd.matrix_report import _mirror, _trades, matrix_grid

T0 = 1_796_000_000 // 60 * 60


def candles(rows):
    """1m candles from (open, high, low, close) rows."""
    frame = pd.DataFrame(rows, columns=["open", "high", "low", "close"])
    return frame.assign(ts=T0 + 60 * np.arange(len(rows), dtype=np.int64))


def setup(**over):
    row = {"decision_ts": T0 + 60, "dir": 1, "setup": "sweep", "label": "AM M", "phase": "M",
           "macro": False, "smt": "30m+", "level_smt": True, "stop": 99.0, "t1": 105.0,
           "t2": math.nan, "gap_ts": T0 + 120, "limit_edge": 100.0}  # fmt: skip
    return pd.DataFrame([{**row, **over}])


FLAT_THEN_UP = [(101.0, 101.5, 100.5, 101.0)] * 3 + [(101.0, 101.0, 99.9, 100.5),
                (100.5, 102.5, 100.4, 102.3)] + [(102.3, 102.4, 102.2, 102.3)] * 5  # fmt: skip


def test_matrix_grid_has_96_variants():
    grid = matrix_grid()

    assert len(grid) == 96 and len({v.key() for v in grid}) == 96
    assert sum(v.setup == "purge" for v in grid) == 72
    assert {v.confirm for v in grid if v.setup == "sweep"} == {"first"}


def test_edge_entries_without_a_gap_are_missed():
    trades = _trades(setup(gap_ts=-1, limit_edge=math.nan), "edge", "plan", candles(FLAT_THEN_UP),
                     0.0)  # fmt: skip

    assert trades.empty


def test_2r_targets_twice_the_risk_from_the_limit():
    trades = _trades(setup(), "edge", "2R", candles(FLAT_THEN_UP), 0.0)

    # Filled at 100 on the 4th candle (low 99.9), risk 1: 2R = 102, reached on the 5th.
    assert len(trades) == 1
    assert (trades["exit_reason"].iat[0], trades["r"].iat[0]) == ("t1", pytest.approx(2.0))


def test_market_entries_start_at_the_decision_and_use_its_open():
    trades = _trades(setup(), "market", "2R", candles(FLAT_THEN_UP), 0.0)

    # Entered at the 2nd candle's open 101, risk 2: 2R = 105 is never reached, nor the stop.
    assert trades["start_ts"].iat[0] == T0 + 60
    assert trades["exit_reason"].iat[0] in ("time", "end")


def test_the_baseline_keeps_the_distances_and_flips_some_directions():
    many = pd.concat([setup()] * 40, ignore_index=True)

    mirrored = _mirror(many, "edge", candles(FLAT_THEN_UP), seed=1)

    entry = 101.0  # the open of the candle at gap_ts, where the baseline enters at market
    assert set(mirrored["dir"]) == {-1, 1}
    assert np.allclose(np.abs(mirrored["stop"] - entry), 1.0)  # |limit 100 - stop 99|
    assert np.allclose(np.abs(mirrored["t1"] - entry), 5.0)  # |t1 105 - limit 100|
    assert (mirrored["decision_ts"] == T0 + 120).all() and (mirrored["gap_ts"] == -1).all()


def test_a_gap_formed_before_the_decision_waits_for_the_decision():
    early = setup(decision_ts=T0 + 240, gap_ts=T0 + 120)  # the 4th candle touches 100 too early

    trades = _trades(early, "edge", "2R", candles(FLAT_THEN_UP), 0.0)
    mirrored = _mirror(early, "edge", candles(FLAT_THEN_UP), seed=1)

    assert trades.empty  # after the decision price never comes back to 100
    assert mirrored["decision_ts"].iat[0] == T0 + 240
