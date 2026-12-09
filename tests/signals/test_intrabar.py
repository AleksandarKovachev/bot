import math

import numpy as np
import pandas as pd
import pytest

from po3bt.data.bars import TF_SECONDS, resample
from po3bt.indicator.smt import SmtLine, smt_series
from po3bt.signals.combine import CONFLICT_DIR, prepare
from po3bt.signals.intrabar import IntrabarSource, MidReactionIntrabar, SmtIntrabar, TfReading
from po3bt.signals.mid_reaction import MidReactionCfg, mid_reaction_series
from po3bt.signals.smt_signal import SmtCfg, smt_signal_series
from po3bt.sim.forming import MinuteArrays

BASE = 1_699_920_000  # a UTC midnight, so it is aligned to every timeframe in TF_SECONDS
MINUTES_2D = 2 * 24 * 60
# BASE is 19:00 in New York, so the 30M cycle windows start at BASE and at BASE + 1800.
WINDOW_2 = 30  # the minute the second 30M window starts
SMT_30M = SmtCfg(cycles=frozenset({"30M"}))
SILENT_SMT = TfReading(0, {"cycles": "", "line": None})

# With po3=81 and a previous close of 4140 the grid is D=81 from dr_low=4131 (RHRL 4131 [4122, 4140],
# FCL 4158, EQ 4171.5, FCL 4185, RHRL 4212), the same one test_mid_reaction uses.
PREVIOUS_BAR = [(4140.0, 4141.0, 4139.0, 4140.0)] * 5
FORMING_BAR = [
    (4160.0, 4162.0, 4155.0, 4158.0),
    (4158.0, 4159.0, 4150.0, 4152.0),
    (4152.0, 4153.0, 4130.0, 4135.0),  # touches the RHRL mid 4131 and is back above it
    (4135.0, 4136.0, 4120.0, 4125.0),
    (4125.0, 4126.0, 4118.0, 4120.0),  # the closed bar ends below the mid
]
# On the same grid: down through the FCL mid 4158 and back above it (+1), and up through the
# EQ mid 4171.5 and back below it (-1), from the bar's first minute on.
TWO_SIDED_BAR = [(4165.0, 4175.0, 4150.0, 4165.0)] + [(4165.0, 4165.0, 4165.0, 4165.0)] * 4


def make_candles(candles, first_minute=0):
    """1m rows from (open, high, low, close) tuples, one per minute from first_minute."""
    return pd.DataFrame(
        {
            "ts": pd.Series(
                [BASE + 60 * (first_minute + i) for i in range(len(candles))], dtype="int64"
            ),
            "open": [c[0] for c in candles],
            "high": [c[1] for c in candles],
            "low": [c[2] for c in candles],
            "close": [c[3] for c in candles],
            "volume": 1.0,
        }
    )


def random_walk_1m(n_minutes, seed=11):
    """A random walk whose volatility switches every 90 minutes, so the PO3 size changes."""
    rng = np.random.default_rng(seed)
    regimes = rng.choice([0.3, 3.0, 12.0, 40.0], size=n_minutes // 90 + 1)
    vol = np.repeat(regimes, 90)[:n_minutes]
    close = 4150.0 + np.cumsum(rng.normal(0.0, 1.0, n_minutes) * vol)
    open_ = np.concatenate(([4150.0], close))[:n_minutes]
    spread = rng.uniform(0.2, 1.5, n_minutes) * vol
    return pd.DataFrame(
        {
            "ts": pd.Series([BASE + 60 * i for i in range(n_minutes)], dtype="int64"),
            "open": open_,
            "high": np.maximum(open_, close) + spread,
            "low": np.minimum(open_, close) - spread,
            "close": close,
            "volume": 1.0,
        }
    )


def source_for(frame, tf, cfg=None, po3="Auto"):
    return MidReactionIntrabar(
        tf, resample(frame, tf), MinuteArrays.from_frame(frame), cfg or MidReactionCfg(), po3
    )


@pytest.mark.parametrize("tf", ["1m", "5m", "15m"])
def test_closed_partial_equals_mid_reaction_series(tf):
    frame = random_walk_1m(MINUTES_2D)
    bars = resample(frame, tf)
    cfg = MidReactionCfg()
    series = mid_reaction_series(bars, TF_SECONDS[tf], cfg)
    rows = series.set_index("close_ts")
    # the dir mode 1 combines: the series dir, or CONFLICT_DIR on a bar that fired both ways
    combined_dirs = dict(zip(*(values.tolist() for values in prepare({tf: series})[tf])))
    source = source_for(frame, tf, cfg)

    compared = 0
    fired = 0
    conflicts = 0
    for minute in range(1, MINUTES_2D + 1):
        decision_ts = BASE + 60 * minute
        reading = source.at(decision_ts)

        assert reading is not None
        if decision_ts in rows.index:
            row = rows.loc[decision_ts]
            assert reading.dir == combined_dirs[decision_ts]
            assert reading.detail["kind"] == row["kind"]
            assert reading.detail["mid"] == pytest.approx(row["mid"], nan_ok=True)
            assert reading.detail["strength"] == pytest.approx(row["strength"], nan_ok=True)
            compared += 1
            fired += reading.dir not in (0, CONFLICT_DIR)
            conflicts += reading.dir == CONFLICT_DIR

    assert compared == len(bars)
    assert fired > 0
    assert conflicts > 0


def test_forming_bar_reacting_both_ways_reads_the_conflict_sentinel():
    frame = make_candles([*PREVIOUS_BAR, *TWO_SIDED_BAR])
    source = source_for(frame, "5m", po3=81)
    bar_ts = BASE + 300

    readings = [source.at(bar_ts + 60 * minute) for minute in range(1, 6)]

    assert [reading.dir for reading in readings] == [CONFLICT_DIR] * 5
    assert all(reading.detail["kind"] is None for reading in readings)
    assert all(math.isnan(reading.detail["mid"]) for reading in readings)
    closed = mid_reaction_series(resample(frame, "5m"), 300, MidReactionCfg(), po3=81).iloc[1]
    assert (closed["dir"], closed["reason"]) == (0, "conflict")  # mode 1's closed bar agrees


def test_forming_reaction_fires_before_close():
    frame = make_candles([*PREVIOUS_BAR, *FORMING_BAR])
    source = source_for(frame, "5m", po3=81)
    bar_ts = BASE + 300

    readings = {minute: source.at(bar_ts + 60 * minute) for minute in range(1, 6)}

    assert readings[2].dir == 0
    assert readings[3] == TfReading(1, {"kind": "RHRL", "mid": 4131.0, "strength": pytest.approx(4 / 9)})
    assert readings[4].dir == 0
    assert readings[5].dir == 0 and readings[5].detail["kind"] is None
    closed_row = mid_reaction_series(resample(frame, "5m"), 300, MidReactionCfg(), po3=81).iloc[1]
    assert closed_row["dir"] == readings[5].dir


def test_missing_minutes_give_none():
    frame = pd.concat(
        [make_candles(PREVIOUS_BAR), make_candles(PREVIOUS_BAR, first_minute=10)],
        ignore_index=True,
    )
    source = source_for(frame, "5m", po3=81)

    closing_first_bar = source.at(BASE + 300)
    inside_the_gap = [source.at(BASE + 60 * minute) for minute in range(6, 11)]
    first_minute_after_gap = source.at(BASE + 60 * 11)

    assert closing_first_bar is not None
    assert inside_the_gap == [None] * 5
    assert first_minute_after_gap is not None


def test_bar_after_a_gap_is_judged_on_the_last_closed_bar_before_it():
    gapped = pd.concat(
        [
            make_candles(PREVIOUS_BAR),
            make_candles(
                [
                    (4160.0, 4162.0, 4155.0, 4158.0),
                    (4158.0, 4159.0, 4150.0, 4152.0),
                    (4152.0, 4153.0, 4130.0, 4135.0),
                    (4135.0, 4140.0, 4134.0, 4138.0),
                    (4138.0, 4145.0, 4136.0, 4140.0),
                ],
                first_minute=10,
            ),
        ],
        ignore_index=True,
    )
    series = mid_reaction_series(resample(gapped, "5m"), 300, MidReactionCfg(), po3=81)
    source = source_for(gapped, "5m", po3=81)

    reading = source.at(BASE + 60 * 15)

    assert series.iloc[1]["dir"] == 1
    assert reading == TfReading(1, {"kind": "RHRL", "mid": 4131.0, "strength": 1.0})


def test_first_bar_has_no_previous_bar_to_judge_on():
    frame = make_candles(PREVIOUS_BAR)
    source = source_for(frame, "5m", po3=81)

    reading = source.at(BASE + 180)

    assert reading.dir == 0
    assert reading.detail["kind"] is None
    assert math.isnan(reading.detail["mid"])


def test_going_backwards_raises():
    source = source_for(random_walk_1m(60), "5m")
    source.at(BASE + 60 * 20)

    with pytest.raises(ValueError, match="decision_ts"):
        source.at(BASE + 60 * 19)


def test_repeating_a_decision_ts_is_allowed():
    frame = make_candles([*PREVIOUS_BAR, *FORMING_BAR])
    source = source_for(frame, "5m", po3=81)
    first = source.at(BASE + 60 * 8)

    second = source.at(BASE + 60 * 8)

    assert first == second == TfReading(1, {"kind": "RHRL", "mid": 4131.0, "strength": pytest.approx(4 / 9)})


def test_decision_ts_must_be_a_minute():
    source = source_for(random_walk_1m(60), "5m")

    with pytest.raises(ValueError, match="decision_ts"):
        source.at(BASE + 90)


def test_unsupported_timeframe_is_rejected():
    frame = random_walk_1m(60)

    with pytest.raises(ValueError, match="timeframe"):
        MidReactionIntrabar(
            "7m", resample(frame, "5m"), MinuteArrays.from_frame(frame), MidReactionCfg()
        )


def test_source_satisfies_the_intrabar_protocol():
    source: IntrabarSource = source_for(random_walk_1m(60), "5m")

    assert source.tf == "5m"


# --- signal B (SMT) ---------------------------------------------------------------------------


def smt_source_for(chart, correlates, tf, cfg=SMT_30M):
    return SmtIntrabar(
        tf,
        resample(chart, tf),
        [resample(frame, tf) for frame in correlates],
        MinuteArrays.from_frame(chart),
        [MinuteArrays.from_frame(frame) for frame in correlates],
        cfg,
    )


def line_values(line):
    # a reading's line as smt_signal_series writes it: (line_id, x1, y1, x2, y2)
    if line is None:
        return (-1, math.nan, math.nan, math.nan, math.nan)
    return (line.id_ts, line.x1_ts, line.y1, line.x2_ts, line.y2)


def with_warm_up(candles):
    # A cycle's first window is partial and never a reference (v29.6), so one flat minute at
    # 18:59 NY, in the 30M window before BASE, makes the window at BASE a full reference.
    level = candles[0][0]
    return make_candles([(level, level, level, level), *candles], first_minute=-1)


def first_window(level, high):
    # the first 30M window: flat at level, with one minute (the tenth) reaching high
    candles = [(level, level, level, level)] * WINDOW_2
    candles[10] = (level, high, level, level)
    return candles


# The second 30M window's first 5m bar. Its second minute takes the chart's first-window
# high of 101, while the correlate stays below its own 51 until the bar's last minute.
CHART_SECOND_WINDOW = [
    (100.0, 100.5, 100.0, 100.2),
    (100.2, 102.0, 100.1, 101.0),
    (101.0, 101.0, 100.5, 100.8),
    (100.8, 101.0, 100.5, 100.6),
    (100.6, 100.8, 100.4, 100.5),
]
CORRELATE_SECOND_WINDOW = [(50.0, 50.0, 50.0, 50.0)] * 4 + [(50.0, 52.0, 50.0, 51.5)]
# the bear SMT line of that bar: from the first window's high to the forming bar's
BEAR_LINE = SmtLine(
    id_ts=BASE + 60 * WINDOW_2, x1_ts=BASE + 600, y1=101.0, x2_ts=BASE + 60 * WINDOW_2, y2=102.0
)


@pytest.mark.parametrize("state", ["forming", "on_chart"])
@pytest.mark.parametrize("tf", ["1m", "5m", "15m"])
def test_smt_intrabar_closed_minutes_equal_smt_signal_series(tf, state):
    chart = random_walk_1m(MINUTES_2D)
    correlates = [random_walk_1m(MINUTES_2D, seed=seed) for seed in (12, 13)]
    cfg = SmtCfg(cycles=frozenset({"3M", "10M", "30M", "90M"}), state=state)
    tf_secs = TF_SECONDS[tf]
    series = smt_signal_series(
        smt_series(
            resample(chart, tf), [resample(frame, tf) for frame in correlates], tf_secs, cfg.cycles
        ),
        tf_secs,
        cfg,
    )
    rows = series.set_index("close_ts")
    # the dir mode 1 combines: the series dir, or CONFLICT_DIR on a bar that fired both ways
    combined_dirs = dict(zip(*(values.tolist() for values in prepare({tf: series})[tf])))
    source = smt_source_for(chart, correlates, tf, cfg)

    compared = 0
    fired = 0
    conflicts = 0
    for minute in range(1, MINUTES_2D + 1):
        decision_ts = BASE + 60 * minute
        reading = source.at(decision_ts)  # every minute, so the peeks in between run too

        assert reading is not None
        if decision_ts in rows.index:
            row = rows.loc[decision_ts]
            assert reading.dir == combined_dirs[decision_ts]
            assert reading.detail["cycles"] == row["cycles"]
            expected_line = tuple(row[["line_id", "x1", "y1", "x2", "y2"]])
            assert line_values(reading.detail["line"]) == pytest.approx(expected_line, nan_ok=True)
            compared += 1
            fired += reading.dir not in (0, CONFLICT_DIR)
            conflicts += reading.dir == CONFLICT_DIR

    assert compared == len(series)
    assert fired > 0
    assert conflicts > 0


def test_smt_fires_intrabar_before_close():
    chart = with_warm_up([*first_window(100.0, 101.0), *CHART_SECOND_WINDOW])
    correlate = with_warm_up([*first_window(50.0, 51.0), *CORRELATE_SECOND_WINDOW])
    source = smt_source_for(chart, [correlate], "5m")
    bar_ts = BASE + 60 * WINDOW_2

    readings = {minute: source.at(bar_ts + 60 * minute) for minute in range(1, 6)}

    assert readings[1] == SILENT_SMT  # the chart is still below its high
    assert readings[2] == TfReading(-1, {"cycles": "30M", "line": BEAR_LINE})
    assert readings[3].dir == readings[4].dir == -1
    assert readings[5] == SILENT_SMT  # the correlate took its high too: no divergence at close
    series = smt_signal_series(
        smt_series(resample(chart, "5m"), [resample(correlate, "5m")], 300, SMT_30M.cycles),
        300,
        SMT_30M,
    )
    assert (series["dir"] != 0).sum() == 0  # mode 1, on the closed bars, never sees it


def test_correlate_without_minute_uses_last_value():
    # The correlate's first minute of the second window is missing, so at the decision its
    # forming bar has no minute yet and it keeps its last value, 50: below its high of 51 while
    # the chart already took its own. Its next minute (52) is not known at the decision.
    chart = with_warm_up([*first_window(100.0, 101.0), (100.0, 102.0, 100.0, 101.0)])
    correlate = pd.concat(
        [
            with_warm_up(first_window(50.0, 51.0)),
            make_candles([(50.0, 52.0, 50.0, 51.5)], first_minute=WINDOW_2 + 1),
        ],
        ignore_index=True,
    )
    source = smt_source_for(chart, [correlate], "5m")

    reading = source.at(BASE + 60 * (WINDOW_2 + 1))

    assert reading == TfReading(-1, {"cycles": "30M", "line": BEAR_LINE})


def scaled_from(frame, from_ts, factor):
    moved = frame.copy()
    hit = moved["ts"] >= from_ts
    moved.loc[hit, ["open", "high", "low", "close"]] *= factor
    return moved


@pytest.mark.parametrize("factor", [1.1, 0.9], ids=["up", "down"])
@pytest.mark.parametrize("tf", ["1m", "5m", "15m"])
def test_smt_intrabar_reads_nothing_from_the_decision_on(tf, factor):
    # Moving every chart and correlate candle from the decision on, up (which would undo a
    # bearish SMT, as the correlates take their highs) or down (a bullish one), leaves the
    # reading of a decision that fired either way as it was.
    chart = random_walk_1m(MINUTES_2D)
    correlates = [random_walk_1m(MINUTES_2D, seed=seed) for seed in (12, 13)]
    cfg = SmtCfg(cycles=frozenset({"10M", "30M", "90M"}))
    scan = smt_source_for(chart, correlates, tf, cfg)
    readings = {BASE + 60 * m: scan.at(BASE + 60 * m) for m in range(1, MINUTES_2D + 1)}
    chosen = []
    for direction in (1, -1):
        fired = [ts for ts, reading in readings.items() if reading.dir == direction]
        chosen += fired[len(fired) // 4 :: max(len(fired) // 4, 1)][:3]

    for decision_ts in chosen:
        moved = [scaled_from(frame, decision_ts, factor) for frame in (chart, *correlates)]
        source = smt_source_for(moved[0], moved[1:], tf, cfg)

        assert source.at(decision_ts) == readings[decision_ts]

    assert len(chosen) == 6


def test_smt_intrabar_without_a_chart_minute_reads_none():
    chart = make_candles(first_window(100.0, 101.0))
    source = smt_source_for(chart, [make_candles(first_window(50.0, 51.0))], "5m")

    assert source.at(BASE + 60 * (WINDOW_2 + 1)) is None


def test_smt_intrabar_backwards_raises():
    chart = random_walk_1m(60)
    source = smt_source_for(chart, [random_walk_1m(60, seed=12)], "5m")
    source.at(BASE + 60 * 20)

    with pytest.raises(ValueError, match="decision_ts"):
        source.at(BASE + 60 * 19)


def test_smt_intrabar_repeating_a_decision_ts_is_allowed():
    chart = with_warm_up([*first_window(100.0, 101.0), *CHART_SECOND_WINDOW])
    correlate = with_warm_up([*first_window(50.0, 51.0), *CORRELATE_SECOND_WINDOW])
    source = smt_source_for(chart, [correlate], "1m")
    closing = BASE + 60 * (WINDOW_2 + 2)  # the 1m bar of the chart's 102 closes here

    first = source.at(closing)
    second = source.at(closing)

    assert first == second
    assert first.dir == -1


def test_smt_intrabar_rejects_an_unsupported_timeframe():
    frame = random_walk_1m(60)

    with pytest.raises(ValueError, match="timeframe"):
        SmtIntrabar(
            "7m",
            resample(frame, "5m"),
            [resample(frame, "5m")],
            MinuteArrays.from_frame(frame),
            [MinuteArrays.from_frame(frame)],
            SMT_30M,
        )


def test_smt_source_satisfies_the_intrabar_protocol():
    frame = random_walk_1m(60)
    source: IntrabarSource = smt_source_for(frame, [random_walk_1m(60, seed=12)], "5m")

    assert source.tf == "5m"
