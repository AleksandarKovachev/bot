import math

import numpy as np
import pandas as pd
import pytest

from po3bt.cfd.holdout_report import CANDIDATES, in_span, score, verdict
from po3bt.cfd.matrix_report import matrix_grid


def trades(rs, start=1_600_000_000):
    return pd.DataFrame({"start_ts": start + 3600 * np.arange(len(rs)), "r": rs})


@pytest.mark.parametrize(("one_x", "two_x", "base", "p_holm", "passed"), [
    (0.2, 0.1, 0.0, 0.01, True),
    (0.2, -0.1, 0.0, 0.01, False),  # loses at 2x cost
    (0.2, 0.1, 0.3, 0.01, False),  # does not beat its random baseline
    (0.2, 0.1, 0.0, 0.20, False),  # not significant after Holm
    (-0.1, 0.1, -0.2, 0.01, False),  # loses at 1x
])  # fmt: skip
def test_verdict_needs_every_condition(one_x, two_x, base, p_holm, passed):
    assert verdict(one_x, two_x, base, p_holm) is passed


def test_score_adjusts_the_p_values_over_the_candidates():
    good = trades([1.0, -0.5] * 100)  # +0.25 R a trade, clearly positive
    flat = trades([1.0, -1.0] * 100)
    results = {
        "A": {"1x": good, "2x": good, "base": flat},
        "B": {"1x": flat, "2x": flat, "base": flat},
    }

    table = score(results).set_index("candidate")

    assert table.loc["A", "passed"] and not table.loc["B", "passed"]
    assert table.loc["A", "p_holm"] == pytest.approx(2 * table.loc["A", "p_1x"])  # 2 candidates
    assert table.loc["B", "avg_r_1x"] == pytest.approx(0.0)


def test_an_empty_candidate_does_not_pass():
    empty = trades([])

    table = score({"A": {"1x": empty, "2x": empty, "base": empty}})

    assert not table["passed"].iat[0] and table["n_1x"].iat[0] == 0
    assert math.isnan(table["avg_r_1x"].iat[0])


def test_in_span_keeps_the_bars_before_the_stop_only():
    frame = pd.DataFrame({"ts": [10, 20, 30, 40]})

    assert in_span(frame, 20, 40)["ts"].tolist() == [20, 30]


def test_the_matrix_candidates_are_variants_of_the_grid():
    keys = {v.key() for v in matrix_grid()}

    for kind, key in CANDIDATES.values():
        name, mode = key.split(" -> ")
        assert mode in ("2R", "plan", "level")
        if kind == "matrix":
            assert name in keys
