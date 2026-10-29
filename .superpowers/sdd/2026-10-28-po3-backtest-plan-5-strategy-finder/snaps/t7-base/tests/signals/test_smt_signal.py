import random

import numpy as np
import pandas as pd
import pytest

from po3bt.indicator.cycles import CYCLES, DEFAULT_CYCLES, NC
from po3bt.indicator.smt import SmtLine, SmtSeries, SmtStep, smt_series
from po3bt.signals.combine import decide_arrays, prepare
from po3bt.signals.smt_signal import (
    _STATE_READS,
    SMT_STATES,
    SmtCfg,
    smt_dir,
    smt_signal_series,
)

TF_1M = 60
TF_5M = 300
TF_15M = 900
TF_1H = 3600
WALK_START_TS = 1_792_368_000  # 2026-10-19 00:00Z, a Monday
WALK_CYCLES = ("30M", "90M", "AM/PM", "SESS", "D")
BOOL_FIELDS = ("forming_bear", "forming_bull", "chart_bear", "chart_bull", "new_bear", "new_bull")
COUNT_FIELDS = ("n_bear", "n_bull", "chart_n_bear", "chart_n_bull")
LINE_FIELDS = ("line_bear", "line_bull")
FRAME_COLUMNS = ["close_ts", "dir", "cycles", "reason", "line_id", "x1", "y1", "x2", "y2"]
LINE_30M = SmtLine(id_ts=1_000, x1_ts=700, y1=10.0, x2_ts=900, y2=12.5)
LINE_90M = SmtLine(id_ts=2_000, x1_ts=300, y1=8.0, x2_ts=1_900, y2=14.0)


def make_step(**fields):
    # Each field maps a cycle name to its value; every other cycle keeps the quiet default.
    defaults = (
        {name: False for name in BOOL_FIELDS}
        | {name: 0 for name in COUNT_FIELDS}
        | {name: None for name in LINE_FIELDS}
    )
    unknown = set(fields) - set(defaults)
    if unknown:
        raise ValueError(f"unknown step fields {sorted(unknown)}")
    values = {}
    for name, default in defaults.items():
        row = [default] * NC
        for cycle, value in fields.get(name, {}).items():
            row[CYCLES.index(cycle)] = value
        values[name] = tuple(row)
    return SmtStep(**values)


def make_series(steps, close_ts=None):
    n = len(steps)
    stacked = {
        name: np.array([getattr(step, name) for step in steps], dtype=dtype).reshape(n, NC)
        for names, dtype in ((BOOL_FIELDS, bool), (COUNT_FIELDS, np.int8))
        for name in names
    }
    line_arrays = {}
    for name in LINE_FIELDS:
        ids = np.full((n, NC), -1, dtype=np.int64)
        coords = np.full((n, NC, 4), np.nan)
        for i, step in enumerate(steps):
            for ci, line in enumerate(getattr(step, name)):
                if line is not None:
                    ids[i, ci] = line.id_ts
                    coords[i, ci] = (line.x1_ts, line.y1, line.x2_ts, line.y2)
        line_arrays[f"{name}_id"] = ids
        line_arrays[name] = coords
    close_ts = np.arange(n, dtype=np.int64) * 60 + 60 if close_ts is None else close_ts
    return SmtSeries(
        ts=np.asarray(close_ts, dtype=np.int64) - 60,
        close_ts=np.asarray(close_ts, dtype=np.int64),
        **stacked,
        **line_arrays,
    )


def fired_step(side, kind, cycles, n=1):
    count = "chart_n" if kind == "chart" else "n"
    return {
        f"{kind}_{side}": dict.fromkeys(cycles, True),
        f"{count}_{side}": dict.fromkeys(cycles, n),
    }


def random_steps(count, seed):
    rng = random.Random(seed)
    steps = []
    for _ in range(count):
        fields = {}
        for name in BOOL_FIELDS:
            fields[name] = {c: rng.random() < 0.12 for c in CYCLES}
        for name in COUNT_FIELDS:
            fields[name] = {c: rng.randint(0, 3) for c in CYCLES}
        for name in LINE_FIELDS:
            fields[name] = {
                c: SmtLine(
                    id_ts=rng.randint(1_000, 9_000),
                    x1_ts=rng.randint(100, 900),
                    y1=rng.uniform(1, 100),
                    x2_ts=rng.randint(901, 990),
                    y2=rng.uniform(1, 100),
                )
                for c in CYCLES
                if rng.random() < 0.6
            }
        steps.append(make_step(**fields))
    return steps


def walk_series(seed=5, n=576):
    # The engine on two days of 5m bars of a chart and two correlates sharing one random factor:
    # they mostly agree and sometimes diverge, so lines form, end and are carried over rollovers.
    rng = np.random.default_rng(seed)
    common = rng.normal(0.0, 0.002, n)
    ts = WALK_START_TS + TF_5M * np.arange(n, dtype=np.int64)
    frames = []
    for base in (100.0, 50.0, 70.0):
        close = base * np.exp(np.cumsum(common + rng.normal(0.0, 0.001, n)))
        open_ = np.concatenate([[base], close[:-1]])
        wick = base * np.abs(rng.normal(0.0, 0.001, (2, n)))
        frames.append(
            pd.DataFrame(
                {
                    "ts": ts,
                    "close_ts": ts + TF_5M,
                    "high": np.maximum(open_, close) + wick[0],
                    "low": np.minimum(open_, close) - wick[1],
                    "close": close,
                }
            )
        )
    return smt_series(frames[0], frames[1:], TF_5M, frozenset(WALK_CYCLES))


def fire_set(series, state):
    # (cycle, bar, dir) for every cycle firing in the state. One cycle is read at a time, so a
    # bar where it fires both ways (a conflict) counts both directions.
    fired = set()
    for cycle in WALK_CYCLES:
        frame = smt_signal_series(series, TF_5M, SmtCfg(cycles=frozenset({cycle}), state=state))
        for bar, (direction, reason) in enumerate(zip(frame["dir"], frame["reason"])):
            directions = {"signal": {direction}, "conflict": {1, -1}}.get(reason, set())
            fired |= {(cycle, bar, d) for d in directions}
    return fired


# state, flags that are set, n, chart_n (the cycle has min_corr 2 below), whether the cycle fires.
STATE_CASES = [
    ("new", ("new",), 2, 0, True),
    ("new", ("forming", "chart"), 2, 2, False),
    ("new", ("new",), 1, 2, False),
    ("forming", ("forming",), 2, 0, True),
    ("forming", ("new", "chart"), 2, 2, False),
    ("forming", ("forming",), 1, 2, False),
    ("carried", ("chart",), 0, 2, True),
    ("carried", ("forming", "chart"), 2, 2, False),  # still forming, so not carried over
    ("carried", ("new", "forming"), 2, 2, False),
    ("carried", ("chart",), 2, 1, False),
    ("on_chart", ("chart",), 0, 2, True),  # carried over: chart_n counts
    ("on_chart", ("forming", "chart"), 2, 0, True),  # forming: n counts
    ("on_chart", ("forming", "chart"), 1, 2, False),
    ("on_chart", ("new", "forming"), 2, 2, False),
    ("on_chart", ("chart",), 2, 1, False),
]


@pytest.mark.parametrize("side, direction", [("bull", 1), ("bear", -1)])
@pytest.mark.parametrize("state, flags, n, chart_n, fires", STATE_CASES)
def test_each_state_reads_its_flag_and_count(side, direction, state, flags, n, chart_n, fires):
    fields = {f"{flag}_{side}": {"30M": True} for flag in flags}
    fields[f"n_{side}"] = {"30M": n}
    fields[f"chart_n_{side}"] = {"30M": chart_n}
    step = make_step(**fields, **{f"line_{side}": {"30M": LINE_30M}})
    cfg = SmtCfg(state=state, min_corr=2)

    result = smt_dir(step, TF_1M, cfg)

    if fires:
        assert result == (direction, ("30M",), LINE_30M, "signal")
    else:
        assert result == (0, (), None, "none")


def test_every_state_has_its_reads():
    assert set(SMT_STATES) == set(_STATE_READS)


def test_states_on_the_engine_are_distinct_and_nest():
    series = walk_series()

    fired = {state: fire_set(series, state) for state in SMT_STATES}

    assert fired["new"] and fired["carried"]
    assert fired["new"] <= fired["forming"]
    assert fired["forming"] <= fired["on_chart"]
    assert fired["carried"] <= fired["on_chart"]
    assert not fired["forming"] & fired["carried"]
    assert fired["on_chart"] == fired["forming"] | fired["carried"]
    assert len({frozenset(cells) for cells in fired.values()}) == len(SMT_STATES)


def test_min_corr_filters_cycles():
    step = make_step(
        forming_bull={"30M": True, "90M": True},
        n_bull={"30M": 1, "90M": 3},
    )

    at_one = smt_dir(step, TF_1M, SmtCfg(min_corr=1))
    at_two = smt_dir(step, TF_1M, SmtCfg(min_corr=2))
    at_four = smt_dir(step, TF_1M, SmtCfg(min_corr=4))

    assert at_one[:2] == (1, ("30M", "90M"))
    assert at_two[:2] == (1, ("90M",))
    assert at_four == (0, (), None, "none")


def test_cycles_not_running_on_tf_never_fire():
    step = make_step(**fired_step("bull", "forming", ["3M", "30M", "W"]))

    on_1m = smt_dir(step, TF_1M, SmtCfg())
    on_5m = smt_dir(step, TF_5M, SmtCfg())
    on_1h = smt_dir(step, TF_1H, SmtCfg())

    assert on_1m[1] == ("3M", "30M", "W")
    assert on_5m[1] == ("30M", "W")
    assert on_1h[1] == ("W",)


def test_cycles_outside_the_cfg_never_fire():
    step = make_step(**fired_step("bear", "forming", ["30M", "90M"]))

    result = smt_dir(step, TF_1M, SmtCfg(cycles=frozenset({"90M", "D"})))

    assert result[:2] == (-1, ("90M",))
    assert smt_dir(step, TF_1M, SmtCfg(cycles=frozenset({"D"}))) == (0, (), None, "none")


def test_bull_and_bear_together_is_conflict():
    step = make_step(
        **fired_step("bull", "forming", ["30M"]),
        **fired_step("bear", "forming", ["90M"]),
        line_bull={"30M": LINE_30M},
        line_bear={"90M": LINE_90M},
    )

    result = smt_dir(step, TF_1M, SmtCfg())
    frame = smt_signal_series(make_series([step]), TF_1M, SmtCfg())

    assert result == (0, (), None, "conflict")
    row = frame.iloc[0]
    assert (row["dir"], row["cycles"], row["reason"], row["line_id"]) == (0, "", "conflict", -1)
    assert np.isnan(row[["x1", "y1", "x2", "y2"]].to_numpy(dtype=float)).all()


def test_conflict_needs_both_sides_among_the_counted_cycles():
    step = make_step(
        **fired_step("bull", "forming", ["30M"]),
        **fired_step("bear", "forming", ["3M"]),
    )

    result = smt_dir(step, TF_5M, SmtCfg())

    assert result[:2] == (1, ("30M",))


def test_longest_fired_cycle_gives_the_line():
    step = make_step(
        **fired_step("bear", "forming", ["30M", "90M"]),
        line_bear={"30M": LINE_30M, "90M": LINE_90M},
    )

    direction, cycles, line, reason = smt_dir(step, TF_1M, SmtCfg())
    frame = smt_signal_series(make_series([step]), TF_1M, SmtCfg())

    assert (direction, cycles, reason) == (-1, ("30M", "90M"), "signal")
    assert line == LINE_90M
    row = frame.iloc[0]
    assert (row["line_id"], row["x1"], row["y1"], row["x2"], row["y2"]) == (
        LINE_90M.id_ts,
        LINE_90M.x1_ts,
        LINE_90M.y1,
        LINE_90M.x2_ts,
        LINE_90M.y2,
    )


def test_line_of_a_cycle_that_did_not_fire_is_ignored():
    step = make_step(
        **fired_step("bull", "forming", ["30M"]),
        line_bull={"30M": LINE_30M, "90M": LINE_90M},
    )

    line = smt_dir(step, TF_1M, SmtCfg())[2]
    frame = smt_signal_series(make_series([step]), TF_1M, SmtCfg())

    assert line == LINE_30M
    assert frame.iloc[0]["line_id"] == LINE_30M.id_ts


def test_series_frame_has_the_signal_columns():
    steps = [
        make_step(),
        make_step(**fired_step("bull", "forming", ["30M", "90M"]), line_bull={"90M": LINE_90M}),
        make_step(**fired_step("bear", "forming", ["30M"]), line_bear={"30M": LINE_30M}),
    ]
    series = make_series(steps, close_ts=[120, 180, 240])

    frame = smt_signal_series(series, TF_1M, SmtCfg())

    assert list(frame.columns) == FRAME_COLUMNS
    assert frame["close_ts"].tolist() == [120, 180, 240]
    assert frame["dir"].tolist() == [0, 1, -1]
    assert frame["cycles"].tolist() == ["", "30M+90M", "30M"]
    assert frame["reason"].tolist() == ["none", "signal", "signal"]
    assert frame["line_id"].tolist() == [-1, LINE_90M.id_ts, LINE_30M.id_ts]
    for column in ("close_ts", "dir", "line_id"):
        assert frame[column].dtype == np.int64
    for column in ("x1", "y1", "x2", "y2"):
        assert frame[column].dtype == np.float64


def test_series_of_no_bars_is_an_empty_frame():
    frame = smt_signal_series(make_series([]), TF_1M, SmtCfg())

    assert list(frame.columns) == FRAME_COLUMNS
    assert len(frame) == 0


def test_series_feeds_the_timeframe_combiner_unchanged():
    steps = [make_step(), make_step(**fired_step("bull", "forming", ["30M"]))]
    frame = smt_signal_series(make_series(steps, close_ts=[60, 120]), TF_1M, SmtCfg())

    result = decide_arrays(prepare({"1m": frame}), 120, 300)

    assert result == (1, ["1m"], "signal")


@pytest.mark.parametrize("state", SMT_STATES)
@pytest.mark.parametrize("min_corr", [1, 2])
@pytest.mark.parametrize("tf_secs", [TF_1M, TF_15M, TF_1H])
@pytest.mark.parametrize("cycles", [DEFAULT_CYCLES, frozenset({"10M", "90M", "D", "Q"})])
def test_series_rows_equal_smt_dir_per_bar(state, min_corr, tf_secs, cycles):
    cfg = SmtCfg(cycles=cycles, state=state, min_corr=min_corr)
    steps = random_steps(300, seed=7)
    series = make_series(steps)

    frame = smt_signal_series(series, tf_secs, cfg)

    results = [smt_dir(step, tf_secs, cfg) for step in steps]
    nan = float("nan")
    expected = pd.DataFrame(
        {
            "close_ts": series.close_ts,
            "dir": np.array([r[0] for r in results], dtype=np.int64),
            "cycles": ["+".join(r[1]) for r in results],
            "reason": [r[3] for r in results],
            "line_id": np.array([-1 if r[2] is None else r[2].id_ts for r in results]),
            "x1": [nan if r[2] is None else r[2].x1_ts for r in results],
            "y1": [nan if r[2] is None else r[2].y1 for r in results],
            "x2": [nan if r[2] is None else r[2].x2_ts for r in results],
            "y2": [nan if r[2] is None else r[2].y2 for r in results],
        }
    )
    pd.testing.assert_frame_equal(frame, expected)
    assert set(frame["reason"]) == {"signal", "none", "conflict"}


def test_cfg_defaults():
    cfg = SmtCfg()

    assert cfg.cycles == DEFAULT_CYCLES
    assert (cfg.state, cfg.min_corr, cfg.tol_pct) == ("forming", 1, 0.0)


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"cycles": frozenset({"30M", "7M"})}, "unknown cycles"),
        ({"state": "formed"}, "unknown state"),
        ({"min_corr": 0}, "min_corr"),
        ({"tol_pct": -0.1}, "tol_pct"),
    ],
)
def test_cfg_rejects_bad_values(kwargs, message):
    with pytest.raises(ValueError, match=message):
        SmtCfg(**kwargs)
