import io
import math
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest
from fixtures.synthetic_cache import (
    LOSS_OFFSET,
    SMT_LINE,
    START_TS,
    SYMBOL,
    WIN_OFFSET,
    build_synthetic_cache,
)

from po3bt.data.binance import load_1m
from po3bt.jobs import JobState
from po3bt.settings import BASELINES, FILLS, MODES, SIGNALS, BacktestSettings
from po3bt.signals.combine import RULES
from po3bt.signals.mid_reaction import BAND_KINDS, CLOSE_RULES, DIRECTIONS, TOUCHES
from po3bt.signals.smt_signal import SMT_STATES, SmtCfg
from po3bt.sim.backtest import COUNT_KEYS, SYMBOLS, run_backtest
from po3bt.stats.diagnostics import condition_table
from po3bt.stats.metrics import BREAKDOWN_BY, breakdown, split_summary, summary
from po3bt.ui_model import (
    ASSETS,
    accuracy_tiles,
    conditions_view,
    horizon_view,
    in_sample_bets,
    BASELINE_LABELS,
    BREAKDOWN_TABS,
    CLOSE_RULE_OPTIONS,
    DIRECTION_OPTIONS,
    FILL_LABELS,
    INDEPENDENT_HEADING,
    KIND_OPTIONS,
    MODE_LABELS,
    OUTCOME_LABELS,
    RULE_LABELS,
    SIGNAL_LABELS,
    SMT_STATE_LABELS,
    TOUCH_OPTIONS,
    available_tfs,
    breakdown_view,
    conflict_note,
    coverage,
    coverage_block_message,
    coverage_view,
    describe_settings,
    drilldown_timeframes,
    empty_breakdown_note,
    equity_figure,
    fill_note,
    fmt_money,
    fmt_p,
    fmt_pct,
    grid_at,
    holdout_from,
    independent_split,
    independent_tiles,
    job_fraction,
    job_line,
    ordered_jobs,
    ordered_trades,
    overlap_note,
    proxy_view,
    skip_table,
    smt_cycles_note,
    summary_note,
    summary_tiles,
    trade_figure,
    trade_labels,
    trades_csv,
    trades_view,
)

WIN_T0 = START_TS + WIN_OFFSET
LOSS_T0 = START_TS + LOSS_OFFSET
CONTEXT_S = 3600
WARMUP_S = 300 * 300 + CONTEXT_S


@pytest.fixture
def synthetic(tmp_path):
    settings = build_synthetic_cache(tmp_path)
    result = run_backtest(settings, tmp_path)
    return settings, result, tmp_path


@pytest.fixture
def synthetic_smt(tmp_path):
    settings = replace(build_synthetic_cache(tmp_path, correlates=True), signal="smt")
    result = run_backtest(settings, tmp_path)
    return settings, result, tmp_path


@pytest.fixture
def synthetic_intrabar(tmp_path):
    settings = build_synthetic_cache(tmp_path, intrabar=True)
    result = run_backtest(settings, tmp_path)
    return settings, result, tmp_path


def candles_around(cache_dir, t0, warmup_s=WARMUP_S):
    return load_1m(SYMBOL, t0 - warmup_s, t0 + CONTEXT_S, cache_dir)


def view_of(candles, t0):
    return candles[(candles["ts"] >= t0 - CONTEXT_S) & (candles["ts"] <= t0 + CONTEXT_S)]


# --- formatting ---------------------------------------------------------------------------


def test_fmt_pct_scales_a_fraction_and_marks_nan():
    assert fmt_pct(0.5423) == "54.2%"
    assert fmt_pct(0.0) == "0.0%"
    assert fmt_pct(math.nan) == "n/a"


def test_fmt_money_puts_the_sign_before_the_dollar():
    assert fmt_money(12.3) == "$12.30"
    assert fmt_money(-1234.5) == "-$1,234.50"
    assert fmt_money(0.0) == "$0.00"
    assert fmt_money(math.nan) == "n/a"


def test_fmt_p_floors_tiny_values():
    assert fmt_p(0.0231) == "0.023"
    assert fmt_p(1.0) == "1.000"
    assert fmt_p(0.0004) == "<0.001"
    assert fmt_p(math.nan) == "n/a"


def test_summary_tiles_lists_the_seven_tiles_of_a_summary(synthetic):
    _, result, _ = synthetic

    tiles = summary_tiles(summary(result.bets))

    assert [label for label, _ in tiles] == [
        "n", "win rate", "break-even", "p-value", "p (day bootstrap)", "PnL", "ROI", "max DD"
    ]  # fmt: skip
    assert dict(tiles)["n"] == "2"
    assert dict(tiles)["win rate"] == "50.0%"


def test_summary_tiles_of_no_bets_are_nan_safe(synthetic):
    _, result, _ = synthetic

    tiles = summary_tiles(summary(result.bets.iloc[0:0]))

    assert [value for _, value in tiles] == [
        "0", "n/a", "n/a", "n/a", "n/a", "$0.00", "n/a", "$0.00"
    ]  # fmt: skip


def test_summary_note_describes_the_sample_or_says_there_is_none(synthetic):
    _, result, _ = synthetic

    with_bets = summary_note(summary(result.bets))
    without = summary_note(summary(result.bets.iloc[0:0]))

    assert with_bets.startswith("1 win of 2 bets")
    assert "95% CI" in with_bets
    assert "longest losing streak 1" in with_bets
    assert without == "No bets in this period."


# --- coverage -----------------------------------------------------------------------------


def test_coverage_view_renames_the_columns_and_scales_the_share_to_percent():
    months = pd.DataFrame(
        {
            "month": ["2025-01", "2025-02"],
            "expected": [288, 100],
            "stored": [144, 100],
            "share": [0.5, 1.0],
        }
    )

    view = coverage_view(months)

    assert list(view.columns) == ["Month", "Expected", "Stored", "Share (%)"]
    assert view["Month"].tolist() == ["2025-01", "2025-02"]
    assert view["Expected"].tolist() == [288, 100]
    assert view["Stored"].tolist() == [144, 100]
    assert view["Share (%)"].tolist() == [50.0, 100.0]


# --- settings and ranges ------------------------------------------------------------------


def test_form_options_are_exactly_what_the_engine_accepts():
    assert set(KIND_OPTIONS) == BAND_KINDS
    assert set(TOUCH_OPTIONS) == TOUCHES
    assert set(CLOSE_RULE_OPTIONS) == CLOSE_RULES
    assert set(DIRECTION_OPTIONS) == DIRECTIONS
    assert set(RULE_LABELS) == RULES
    assert set(MODE_LABELS) == set(MODES)
    assert set(SIGNAL_LABELS) == set(SIGNALS)
    assert set(BASELINE_LABELS) == set(BASELINES)
    assert set(SMT_STATE_LABELS) == set(SMT_STATES)
    assert set(ASSETS) == set(SYMBOLS)
    assert {by for by, _ in BREAKDOWN_TABS} == BREAKDOWN_BY


def test_available_tfs_stop_at_the_market_duration():
    assert available_tfs("5m") == ["1m", "3m", "5m"]
    assert available_tfs("15m") == ["1m", "3m", "5m", "15m"]
    assert available_tfs("1h") == ["1m", "3m", "5m", "15m", "1h"]


@pytest.mark.parametrize("holdout_frac, seconds_in", [(0.3, 2310), (0.5, 1650)])
def test_holdout_from_splits_the_bets_the_way_the_engine_did(
    synthetic, holdout_frac, seconds_in
):
    settings, _, tmp_path = synthetic
    wide = replace(
        settings, start_ts=WIN_T0 - 600, end_ts=LOSS_T0 + 600, holdout_frac=holdout_frac
    )
    bets = run_backtest(wide, tmp_path).bets

    boundary = holdout_from(wide)

    assert boundary - wide.start_ts == pytest.approx(seconds_in)
    assert list(bets["holdout"]) == list(bets["start_ts"] >= boundary) == [False, True]


def test_describe_settings_names_the_wait_and_window_only_off_their_defaults(synthetic):
    settings, _, _ = synthetic

    plain = describe_settings(replace(settings, fill="next_quote"))
    waited = describe_settings(replace(settings, fill="next_quote", max_wait_s=30))
    windowed = describe_settings(replace(settings, fill="trades", fill_window_s=5))

    assert "max wait" not in plain and "fill window" not in plain
    assert "fill: next quote, latency 2 s, max wait 30 s" in waited
    assert "fill: real trades, latency 2 s, fill window 5 s" in windowed


def test_describe_settings_names_the_market_range_and_signal(synthetic):
    settings, _, _ = synthetic

    text = describe_settings(settings)

    assert text.startswith("BTC 5m, 2025-01-03 14:30 to 2025-01-03 15:30 UTC")
    assert "5m (any)" in text
    assert "PO3 81" in text
    assert "holdout 30%" in text


def test_describe_settings_spells_out_at_least_rules_and_auto_po3(synthetic):
    settings, _, _ = synthetic
    auto = replace(
        settings, tfs=("1m", "5m"), rule="atleast", rule_n=2, po3="Auto", dr_width="Wider (×3)"
    )

    text = describe_settings(auto)

    assert "timeframes 1m+5m (at least 2)" in text
    assert "PO3 Auto (DR width Wider (×3))" in text


def test_describe_settings_mentions_mode(synthetic):
    settings, _, _ = synthetic

    after_close = describe_settings(settings)
    default_minute = describe_settings(replace(settings, mode="intrabar"))
    chosen_minute = describe_settings(replace(settings, mode="intrabar", max_minute=3))
    long_window = describe_settings(replace(settings, mode="intrabar", duration="15m"))

    assert "decided after close" in after_close
    assert "minute" not in after_close
    assert "decided intrabar, up to minute 2" in default_minute
    assert "decided intrabar, up to minute 3" in chosen_minute
    assert "decided intrabar, up to minute 7" in long_window


def test_describe_settings_mentions_signal(synthetic):
    settings, _, _ = synthetic
    smt = replace(
        settings,
        signal="smt",
        smt=SmtCfg(cycles=frozenset({"W", "30M"}), state="on_chart", min_corr=2, tol_pct=0.25),
        smt_tfs=("1m", "5m"),
        smt_rule="atleast",
        smt_rule_n=2,
    )

    mid_text = describe_settings(settings)
    smt_text = describe_settings(smt)
    same_window = describe_settings(replace(smt, signal="confluence"))
    look_back = describe_settings(replace(smt, signal="confluence", confluence_k=3))
    intrabar = describe_settings(
        replace(smt, signal="confluence", confluence_k=3, mode="intrabar")
    )
    intrabar_smt = describe_settings(replace(smt, mode="intrabar"))

    assert "signal: Mid reaction" in mid_text
    assert "SMT" not in mid_text
    assert "signal: SMT" in smt_text
    assert "SMT timeframes 1m+5m (at least 2)" in smt_text
    assert (
        "SMT cycles 30M+W, state any SMT on chart (forming or carried), min correlates 2, "
        "tolerance 0.25%"
    ) in smt_text
    assert "PO3" not in smt_text
    assert "reversal on mid touch" not in smt_text
    assert "signal: Confluence" in same_window
    assert "timeframes 5m (any)" in same_window
    assert "reversal on mid touch" in same_window
    assert "SMT timeframes 1m+5m (at least 2)" in same_window
    assert "SMT in the same window" in same_window
    assert "SMT up to 3 windows earlier" in look_back
    # K applies after close only: intrabar, A and B must agree at one minute
    assert "A and B at the same minute" in intrabar
    assert "windows earlier" not in intrabar
    assert "same window" not in intrabar
    assert "SMT cycles 30M+W" in intrabar_smt
    assert "same minute" not in intrabar_smt


@pytest.mark.parametrize(
    "kind, n, expected",
    [
        ("momentum", 2, "Baseline: Momentum (n=2)"),
        ("mean_reversion", 3, "Baseline: Mean reversion (n=3)"),
        ("up", 1, "Baseline: Always Up"),
        ("down", 1, "Baseline: Always Down"),
        ("drift", 1, "Baseline: Pre-start drift"),
    ],
)
def test_describe_settings_names_the_baseline_and_its_n_where_it_counts(
    synthetic, kind, n, expected
):
    settings, _, _ = synthetic

    text = describe_settings(replace(settings, signal="baseline", baseline=kind, baseline_n=n))

    assert "signal: Baseline" in text
    assert expected in text.split(" | ")
    assert "PO3" not in text
    assert "SMT" not in text
    assert "timeframes" not in text


def test_describe_settings_mentions_filters_only_when_set(synthetic):
    settings, _, _ = synthetic
    filtered = replace(settings, sessions=frozenset({"NY"}), hours=frozenset({9, 10}))

    assert "filters" not in describe_settings(settings)
    assert "sessions NY" in describe_settings(filtered)
    assert "hours 9, 10" in describe_settings(filtered)


@pytest.mark.parametrize(
    "cycles, tfs, note",
    [
        (
            {"3M", "10M"},
            ("5m",),
            "Cycles that run on none of the selected timeframes and never fire: 3M.",
        ),
        (
            {"W", "3M", "90M", "30M", "AM/PM"},
            ("1h",),
            "Cycles that run on none of the selected timeframes and never fire: 3M, 30M, 90M.",
        ),
        ({"3M", "10M"}, ("1m", "5m"), None),  # each runs on one of them
        ({"3M", "10M", "30M", "90M", "AM/PM", "SESS", "D", "W"}, ("1m",), None),
        (set(), ("5m",), None),
    ],
)
def test_smt_cycles_note(cycles, tfs, note):
    assert smt_cycles_note(frozenset(cycles), tfs) == note


def test_overlap_note_appears_only_when_a_bet_repeats_an_smt():
    assert overlap_note(0) is None
    assert overlap_note(1) == (
        "1 bet comes from an SMT that already triggered a bet; it is not independent, "
        "so the p-value overstates certainty"
    )
    assert overlap_note(2) == (
        "2 bets come from an SMT that already triggered a bet; they are not independent, "
        "so the p-value overstates certainty"
    )


def test_independent_split_is_none_without_an_overlap(synthetic_smt):
    _, result, _ = synthetic_smt

    assert result.counts["overlap"] == 0
    assert independent_split(result.bets, result.counts) is None


def test_independent_split_summarises_the_first_bet_of_every_line_per_sample(synthetic_smt):
    _, result, _ = synthetic_smt
    first = result.bets.assign(holdout=False)
    repeats = result.bets.assign(overlap=True, won=True, holdout=False)
    holdout = result.bets.assign(start_ts=result.bets["start_ts"] + 600, holdout=True)
    bets = pd.concat([first, repeats, repeats, holdout], ignore_index=True)
    counts = {**result.counts, "overlap": 2}

    split = independent_split(bets, counts)

    assert split == split_summary(bets.iloc[[0, 3]])
    assert (split["in_sample"]["n"], split["in_sample"]["wins"]) == (1, 0)
    assert split["holdout"]["n"] == 1
    assert split_summary(bets)["in_sample"]["wins"] == 2  # the repeats won


def test_independent_tiles_are_the_significance_tiles(synthetic_smt):
    _, result, _ = synthetic_smt

    tiles = independent_tiles(summary(result.bets))

    assert tiles == summary_tiles(summary(result.bets))[:4]
    assert [label for label, _ in tiles] == ["n", "win rate", "break-even", "p-value"]
    assert INDEPENDENT_HEADING == "First bet per SMT line only (independent)"


@pytest.mark.parametrize(
    "signal, conflict, note",
    [
        (
            "smt",
            3,
            "With several cycles, bull and bear SMTs often stand at once; pick fewer cycles "
            'or raise Minimum correlates if most windows are "Signals disagree".',
        ),
        ("confluence", 1, "Signals disagree here mostly means A and B pointed opposite ways."),
        ("smt", 0, None),
        ("confluence", 0, None),
        ("mid", 5, None),
    ],
)
def test_conflict_note_is_worded_per_signal_and_only_for_a_conflict(signal, conflict, note):
    counts = {**dict.fromkeys(COUNT_KEYS, 0), "conflict": conflict}

    assert conflict_note(counts, signal) == note


def test_empty_breakdown_note_explains_the_level_tab_of_smt_bets(synthetic_smt):
    _, result, _ = synthetic_smt

    assert empty_breakdown_note(result.bets, "kind") == (
        "These bets carry no PO3 level (SMT bets have none)."
    )
    assert empty_breakdown_note(result.bets, "tfs") == "No bets in this sample."
    assert empty_breakdown_note(result.bets.iloc[0:0], "kind") == "No bets in this sample."


def bets_with_delays(*delays):
    return pd.DataFrame({"entry_delay_s": list(delays)}, dtype="int64")


LAST_QUOTE_NOTE = (
    "These prices predate the decision. Since the TWAP rule (5m from 2026-08-14, "
    "15m from 2026-08-07) and in intrabar mode they are not tradable."
)


def test_fill_labels_name_every_fill_in_order():
    assert list(FILL_LABELS) == list(FILLS)
    assert FILL_LABELS["last_quote"].startswith("Last quote before the decision (optimistic")


def test_fill_note_for_last_quote_is_the_not_tradable_warning():
    assert fill_note(bets_with_delays(-30, -20), "last_quote") == LAST_QUOTE_NOTE
    assert fill_note(bets_with_delays(), "last_quote") == LAST_QUOTE_NOTE


@pytest.mark.parametrize("fill", ["next_quote", "trades"])
def test_fill_note_appears_only_above_twenty_percent_of_late_fills(fill):
    assert fill_note(bets_with_delays(61, 1, 1, 1, 1), fill) is None
    assert fill_note(bets_with_delays(60, 61, 1, 1, 1), fill) is None
    assert fill_note(bets_with_delays(61, 90, 1, 1, 1), fill) == (
        "40.0% of bets were filled more than 60 s after the decision; "
        "their prices include later moves (conservative)."
    )
    assert fill_note(bets_with_delays(), fill) is None


def test_fill_note_ignores_quotes_before_the_decision_unless_last_quote():
    assert fill_note(bets_with_delays(-61, -90, -1), "next_quote") is None


def test_describe_settings_names_the_fill_and_latency(synthetic):
    settings, _, _ = synthetic

    assert "fill: next quote, latency 2 s" in describe_settings(
        replace(settings, fill="next_quote")
    )
    assert "fill: real trades, latency 5 s" in describe_settings(
        replace(settings, fill="trades", latency_s=5)
    )
    assert "fill: last quote, latency 2 s" in describe_settings(
        replace(settings, fill="last_quote")
    )


# --- tables -------------------------------------------------------------------------------


def test_skip_table_gives_every_window_exactly_one_row(synthetic):
    _, result, _ = synthetic

    table = skip_table(result.counts)

    assert list(table.columns) == ["Outcome", "Windows", "Share of windows (%)"]
    assert table["Windows"].sum() == result.counts["windows"] == 4
    by_outcome = table.set_index("Outcome")
    assert by_outcome.loc["Bet placed", "Windows"] == 2
    assert by_outcome.loc["Bet placed", "Share of windows (%)"] == 50.0
    assert by_outcome.loc["Unresolved market", "Windows"] == 1
    assert by_outcome.loc["No quote in time (max wait)", "Windows"] == 1
    assert by_outcome.loc["Entry above price cap", "Windows"] == 0
    assert by_outcome.loc["Fee schedule unknown", "Windows"] == 0


def test_skip_table_names_the_conflict_row_signals_disagree():
    counts = {**dict.fromkeys(COUNT_KEYS, 0), "windows": 4, "conflict": 3, "bets": 1}

    table = skip_table(counts).set_index("Outcome")

    assert table.loc["Signals disagree", "Windows"] == 3
    assert table.loc["Signals disagree", "Share of windows (%)"] == 75.0
    assert "Timeframes disagree" not in table.index
    assert table["Windows"].sum() == 4


def test_skip_table_has_a_row_for_windows_whose_fee_is_unknown():
    counts = {**dict.fromkeys(COUNT_KEYS, 0), "windows": 4, "fee_unknown": 1, "bets": 3}

    table = skip_table(counts).set_index("Outcome")

    assert table.loc["Fee schedule unknown", "Windows"] == 1
    assert table.loc["Fee schedule unknown", "Share of windows (%)"] == 25.0
    assert table["Windows"].sum() == 4


def test_skip_table_without_windows_has_no_shares():
    counts = dict.fromkeys(COUNT_KEYS, 0)

    table = skip_table(counts)

    assert table["Windows"].sum() == 0
    assert table["Share of windows (%)"].isna().all()


@pytest.mark.parametrize(
    "expected, windows, share", [(288, 288, 1.0), (288, 72, 0.25), (288, 0, 0.0)]
)
def test_coverage_is_the_stored_share_of_the_expected_windows(expected, windows, share):
    counts = {**dict.fromkeys(COUNT_KEYS, 0), "expected": expected, "windows": windows}

    assert coverage(counts) == share


def test_coverage_without_expected_windows_is_nan():
    assert math.isnan(coverage(dict.fromkeys(COUNT_KEYS, 0)))


def test_proxy_view_names_the_columns_and_scales_the_rate():
    proxy = pd.DataFrame(
        {
            "regime": ["single-price", "twap60"],
            "n": [10, 4],
            "disagree": [1, 1],
            "rate": [0.1, 0.25],
        }
    )

    view = proxy_view(proxy)

    assert list(view.columns) == [
        "Regime", "Resolved windows", "Binance disagrees", "Disagreement (%)"
    ]  # fmt: skip
    assert view["Disagreement (%)"].tolist() == [10.0, 25.0]


def test_breakdown_view_labels_weekday_with_names_and_scales_rates(synthetic):
    _, result, _ = synthetic

    view = breakdown_view(breakdown(result.bets, "weekday"), "weekday")

    assert list(view.columns) == [
        "Weekday (NY)", "n", "wins", "win rate (%)", "break-even (%)", "p-value", "PnL",
        "ROI (%)", "max DD",
    ]  # fmt: skip
    assert view["Weekday (NY)"].tolist() == ["Fri"]
    assert view["n"].tolist() == [2]
    assert view["win rate (%)"].tolist() == [50.0]


def test_breakdown_view_labels_the_signal_and_marks_bets_without_an_smt(synthetic):
    _, result, _ = synthetic

    signal = breakdown_view(breakdown(result.bets, "signal"), "signal")
    cycles = breakdown_view(breakdown(result.bets, "smt_cycle"), "smt_cycle")

    assert list(signal.columns)[:2] == ["Signal", "n"]
    assert signal["Signal"].tolist() == ["mid"]
    assert list(cycles.columns)[:2] == ["SMT cycle", "n"]
    assert cycles["SMT cycle"].tolist() == ["none"]
    assert cycles["n"].tolist() == [2]


def test_breakdown_view_names_the_cycles_of_smt_bets(synthetic_smt):
    _, result, _ = synthetic_smt

    cycles = breakdown_view(breakdown(result.bets, "smt_cycle"), "smt_cycle")
    signal = breakdown_view(breakdown(result.bets, "signal"), "signal")

    assert cycles["SMT cycle"].tolist() == ["30M"]
    assert signal["Signal"].tolist() == ["smt"]


def test_breakdown_view_groups_smt_bets_by_their_longest_fired_cycle(synthetic_smt):
    _, result, _ = synthetic_smt
    bet = result.bets.iloc[0]
    bets = pd.concat(
        [result.bets.assign(cycles="10M+30M", smt_cycle="30M"), result.bets], ignore_index=True
    )

    cycles = breakdown_view(breakdown(bets, "smt_cycle"), "smt_cycle")

    assert (bet["cycles"], bet["smt_cycle"]) == ("30M", "30M")
    assert cycles["SMT cycle"].tolist() == ["30M"]
    assert cycles["n"].tolist() == [2]


def test_breakdown_view_keeps_numeric_hours_and_survives_no_bets(synthetic):
    _, result, _ = synthetic

    hours = breakdown_view(breakdown(result.bets, "hour"), "hour")
    empty = breakdown_view(breakdown(result.bets.iloc[0:0], "hour"), "hour")

    assert hours["Hour (NY)"].tolist() == [9, 10]
    assert empty.empty
    assert list(empty.columns) == list(hours.columns)


def test_ordered_trades_sorts_by_time_and_numbers_from_zero(synthetic):
    _, result, _ = synthetic
    shuffled = result.bets.iloc[::-1]

    ordered = ordered_trades(shuffled)

    assert ordered["start_ts"].tolist() == [WIN_T0, LOSS_T0]
    assert ordered.index.tolist() == [0, 1]


def test_trade_labels_tell_time_side_timeframes_entry_and_result(synthetic):
    _, result, _ = synthetic

    labels = trade_labels(ordered_trades(result.bets))

    assert labels == [
        "2025-01-03 14:45Z | Up | 5m | entry 0.505 | Win",
        "2025-01-03 15:20Z | Down | 5m | entry 0.505 | Loss",
    ]


def test_trades_view_is_one_readable_row_per_bet(synthetic):
    _, result, _ = synthetic

    view = trades_view(ordered_trades(result.bets))

    assert list(view.columns) == [
        "Start (UTC)", "Minute", "Side", "Timeframes", "Level", "Mid", "Entry", "Fill delay (s)",
        "Fee/share", "Result", "PnL", "Session", "Hour (NY)", "Weekday (NY)", "Regime",
        "Fee regime", "Sample", "Market",
    ]  # fmt: skip
    first = view.iloc[0]
    assert first["Start (UTC)"] == "2025-01-03 14:45"
    assert (first["Side"], first["Result"]) == ("Up", "Win")
    assert first["Weekday (NY)"] == "Fri"
    assert first["Sample"] == "In-sample"
    assert view.iloc[1]["Side"] == "Down"
    assert view.iloc[1]["Result"] == "Loss"
    assert view["Minute"].tolist() == [0, 0]
    assert view["Fill delay (s)"].tolist() == [-30, -20]  # last_quote: before the decision


def test_trades_view_of_smt_bets_adds_the_smt_cycles_and_the_overlap(synthetic_smt):
    _, result, _ = synthetic_smt
    ordered = ordered_trades(result.bets)

    view = trades_view(ordered)
    repeated = trades_view(ordered.assign(overlap=True))

    # an SMT-only run has no PO3 level, so its empty Level and Mid columns are left out
    assert list(view.columns) == [
        "Start (UTC)", "Minute", "Side", "Timeframes", "SMT cycles", "Overlap", "Entry",
        "Fill delay (s)", "Fee/share", "Result", "PnL", "Session", "Hour (NY)", "Weekday (NY)",
        "Regime", "Fee regime", "Sample", "Market",
    ]  # fmt: skip
    assert view["SMT cycles"].tolist() == ["30M"]
    assert view["Overlap"].tolist() == [""]
    assert repeated["Overlap"].tolist() == ["yes"]


def test_trades_view_of_confluence_bets_keeps_the_level_and_the_mid(synthetic_smt):
    _, result, _ = synthetic_smt
    ordered = ordered_trades(result.bets).assign(signal="confluence", kind="RHRL", mid=4212.0)

    view = trades_view(ordered)

    assert list(view.columns)[3:8] == ["Timeframes", "Level", "Mid", "SMT cycles", "Overlap"]
    assert (view["Level"].tolist(), view["Mid"].tolist()) == (["RHRL"], [4212.0])


def test_trades_view_of_intrabar_bets_gives_the_decision_minute_and_the_fill_delay(
    synthetic_intrabar,
):
    _, result, _ = synthetic_intrabar

    view = trades_view(ordered_trades(result.bets))

    assert view["Start (UTC)"].tolist() == ["2025-01-03 14:45", "2025-01-03 15:20"]
    assert view["Minute"].tolist() == [2, 2]
    assert view["Fill delay (s)"].tolist() == [-30, -100]


def test_trades_csv_keeps_the_raw_bets_with_a_utc_time_column(synthetic):
    _, result, _ = synthetic
    ordered = ordered_trades(result.bets)

    exported = pd.read_csv(io.BytesIO(trades_csv(ordered)))

    assert list(exported.columns) == ["start_utc", *ordered.columns]
    assert exported["start_utc"].tolist() == ["2025-01-03T14:45:00Z", "2025-01-03T15:20:00Z"]
    assert exported["start_ts"].tolist() == [WIN_T0, LOSS_T0]
    assert exported["pnl"].tolist() == pytest.approx(ordered["pnl"].tolist())


# --- the grid in force at a trade ---------------------------------------------------------


@pytest.mark.parametrize(
    "signal, tfs, offered, chosen",
    [
        ("mid", "5m", ["1m", "5m"], "5m"),
        ("mid", "1m+5m", ["1m", "5m"], "5m"),
        ("mid", "1m", ["1m", "5m"], "1m"),
        ("smt", "1m+15m", ["1m", "3m", "15m"], "15m"),  # B's timeframes, which A may lack
        ("smt", "3m", ["1m", "3m", "15m"], "3m"),
        ("confluence", "A:1m+5m|B:3m", ["1m", "5m"], "5m"),  # the grid is A's
        ("confluence", "A:1m|B:3m+15m", ["1m", "5m"], "1m"),
        ("confluence", "A:5m|B:5m", ["1m", "5m"], "5m"),
        ("baseline", "baseline:up", ["1m", "5m"], "5m"),  # no timeframe fired: the largest
    ],
)
def test_drilldown_timeframes_start_on_the_largest_fired_timeframe_of_the_grids_side(
    signal, tfs, offered, chosen
):
    s = BacktestSettings(
        asset="btc", duration="1h", start_ts=0, end_ts=0, tfs=("1m", "5m"),
        smt_tfs=("1m", "3m", "15m"), signal=signal,
    )  # fmt: skip

    assert drilldown_timeframes(pd.Series({"tfs": tfs}), s) == (offered, chosen)


def test_grid_at_rebuilds_the_grid_the_signal_bar_was_judged_on(synthetic):
    settings, _, tmp_path = synthetic
    candles = candles_around(tmp_path, WIN_T0)

    grid = grid_at(candles, "5m", WIN_T0, settings, 4120.0, 4220.0)

    assert (grid.po3, grid.dr_range, grid.dr_low) == (81.0, 81.0, 4131.0)
    assert (grid.signal_ts, grid.signal_close_ts) == (WIN_T0 - 300, WIN_T0)
    inside = [(band.kind, band.mid) for band in grid.bands if 4131.0 <= band.mid <= 4212.0]
    assert inside == [
        ("RHRL", 4131.0), ("FCL", 4158.0), ("EQ", 4171.5), ("FCL", 4185.0), ("RHRL", 4212.0)
    ]  # fmt: skip


def test_grid_at_keeps_only_the_bands_that_touch_the_view(synthetic):
    settings, _, tmp_path = synthetic
    candles = candles_around(tmp_path, WIN_T0)

    grid = grid_at(candles, "5m", WIN_T0, settings, 4150.0, 4160.0)

    assert [(band.kind, band.mid) for band in grid.bands] == [("FCL", 4158.0)]


def test_grid_at_uses_the_manual_po3_of_the_run(synthetic):
    settings, _, tmp_path = synthetic
    candles = candles_around(tmp_path, WIN_T0)

    grid = grid_at(candles, "5m", WIN_T0, replace(settings, po3=243), 4120.0, 4220.0)

    assert (grid.po3, grid.dr_range, grid.dr_low) == (243.0, 243.0, 4131.0)


def test_grid_at_takes_the_close_of_the_bar_before_the_signal_bar(synthetic):
    settings, _, tmp_path = synthetic
    candles = candles_around(tmp_path, WIN_T0)

    grid = grid_at(candles, "5m", WIN_T0, replace(settings, po3=27), 4120.0, 4220.0)

    # the bar before closed at 4150 (range 4131); the signal bar closed at 4159 (range 4158)
    assert (grid.po3, grid.dr_low) == (27.0, 4131.0)


def test_grid_at_ignores_a_bar_that_is_still_forming_at_the_decision(synthetic):
    settings, _, tmp_path = synthetic
    t0 = START_TS + 1500  # 25 minutes in: the 3m bar of 24-27 minutes is still open
    candles = candles_around(tmp_path, t0)

    grid = grid_at(candles, "3m", t0, settings, 4120.0, 4220.0)

    assert grid.signal_close_ts == START_TS + 1440


def test_grid_at_reads_the_forming_bar_of_an_intrabar_decision_as_the_signal_bar(
    synthetic_intrabar,
):
    settings, result, tmp_path = synthetic_intrabar
    bet = ordered_trades(result.bets).iloc[0]
    decision_ts = WIN_T0 + 120
    candles = candles_around(tmp_path, WIN_T0)

    forming = grid_at(candles, "5m", decision_ts, settings, 4120.0, 4220.0, forming=True)
    closed = grid_at(candles, "5m", decision_ts, settings, 4120.0, 4220.0)

    assert (forming.signal_ts, forming.signal_close_ts) == (WIN_T0, WIN_T0 + 300)
    assert (closed.signal_ts, closed.signal_close_ts) == (WIN_T0 - 300, WIN_T0)
    assert (bet["kind"], bet["mid"]) in [(band.kind, band.mid) for band in forming.bands]


def test_grid_at_is_none_without_a_previous_bar(synthetic):
    settings, _, tmp_path = synthetic
    candles = candles_around(tmp_path, WIN_T0)
    first_bar_end = int(candles["ts"].min()) + 300

    grid = grid_at(candles, "5m", first_bar_end, settings, 4120.0, 4220.0)

    assert grid is None


# --- figures ------------------------------------------------------------------------------


def test_equity_figure_plots_the_cumulative_pnl_over_the_whole_range(synthetic):
    settings, result, _ = synthetic

    figure = equity_figure(result.bets, settings)

    (line,) = figure.data
    assert list(line.y) == pytest.approx(list(ordered_trades(result.bets)["pnl"].cumsum()))
    assert pd.Timestamp(line.x[0]) == pd.Timestamp(WIN_T0, unit="s")
    assert pd.Timestamp(figure.layout.xaxis.range[0]) == pd.Timestamp(settings.start_ts, unit="s")
    assert pd.Timestamp(figure.layout.xaxis.range[1]) == pd.Timestamp(settings.end_ts, unit="s")
    marker = [shape for shape in figure.layout.shapes if shape.x0 == shape.x1]
    assert [pd.Timestamp(shape.x0) for shape in marker] == [
        pd.Timestamp(holdout_from(settings), unit="s")
    ]


def test_trade_figure_draws_candles_bands_and_the_decision_and_entry(synthetic):
    settings, result, tmp_path = synthetic
    bet = ordered_trades(result.bets).iloc[0]
    candles = candles_around(tmp_path, WIN_T0)
    view = view_of(candles, WIN_T0)
    grid = grid_at(candles, "5m", WIN_T0, settings, view["low"].min(), view["high"].max())

    figure = trade_figure(bet, view, grid, "5m", "5m")

    (candle,) = [trace for trace in figure.data if trace.type == "candlestick"]
    assert len(candle.x) == len(view)
    (entry,) = [trace for trace in figure.data if trace.type == "scatter"]
    assert pd.Timestamp(entry.x[0]) == pd.Timestamp(WIN_T0, unit="s")
    assert entry.text[0] == "Up @ 0.505"
    decision = [
        shape for shape in figure.layout.shapes
        if shape.type == "line" and shape.x0 == shape.x1
        and pd.Timestamp(shape.x0) == pd.Timestamp(WIN_T0, unit="s")
    ]  # fmt: skip
    assert len(decision) == 1
    band_mids = {
        shape.y0 for shape in figure.layout.shapes if shape.type == "line" and shape.yref == "y"
    }
    assert band_mids == {band.mid for band in grid.bands}
    assert band_mids >= {4131.0, 4158.0, 4171.5, 4185.0, 4212.0}
    band_zones = [
        shape for shape in figure.layout.shapes if shape.type == "rect" and shape.yref == "y"
    ]
    assert len(band_zones) == len(grid.bands)
    low, high = figure.layout.yaxis.range
    assert low <= view["low"].min() and high >= view["high"].max()


def line_times(figure):
    return [
        pd.Timestamp(shape.x0)
        for shape in figure.layout.shapes
        if shape.type == "line" and shape.x0 == shape.x1
    ]


def test_trade_figure_of_an_after_close_bet_has_one_line_for_window_start_and_decision(synthetic):
    _, result, tmp_path = synthetic
    bet = ordered_trades(result.bets).iloc[0]
    view = view_of(candles_around(tmp_path, WIN_T0), WIN_T0)

    figure = trade_figure(bet, view, None, "5m", "5m")

    assert line_times(figure).count(pd.Timestamp(WIN_T0, unit="s")) == 1
    assert [note.text for note in figure.layout.annotations] == ["decision", "window end"]


def test_trade_figure_of_an_intrabar_bet_draws_the_decision_minute(synthetic_intrabar):
    _, result, tmp_path = synthetic_intrabar
    bet = ordered_trades(result.bets).iloc[0]
    candles = candles_around(tmp_path, WIN_T0)
    view = view_of(candles, WIN_T0)
    decision_ts = WIN_T0 + 120

    figure = trade_figure(bet, view, None, "5m", "5m")

    lines = line_times(figure)
    assert lines.count(pd.Timestamp(decision_ts, unit="s")) == 1
    assert lines.count(pd.Timestamp(WIN_T0, unit="s")) == 1
    assert lines.count(pd.Timestamp(WIN_T0 + 300, unit="s")) == 1
    assert [note.text for note in figure.layout.annotations] == [
        "window start", "decision, minute 2", "window end"
    ]  # fmt: skip
    (entry,) = [trace for trace in figure.data if trace.type == "scatter"]
    assert pd.Timestamp(entry.x[0]) == pd.Timestamp(decision_ts, unit="s")
    assert entry.y[0] == candles.loc[candles["ts"] == decision_ts - 60, "close"].iloc[0]
    assert entry.text[0] == "Up @ 0.560"


def test_trade_figure_draws_the_smt_line_of_an_smt_bet(synthetic_smt):
    _, result, tmp_path = synthetic_smt
    bet = ordered_trades(result.bets).iloc[0]
    view = view_of(candles_around(tmp_path, LOSS_T0), LOSS_T0)

    figure = trade_figure(bet, view, None, "5m", "5m")

    (line,) = [
        shape for shape in figure.layout.shapes
        if shape.type == "line" and shape.xref == "x" and shape.yref == "y"
    ]  # fmt: skip
    x1, y1, x2, y2 = SMT_LINE
    assert (pd.Timestamp(line.x0), line.y0) == (pd.Timestamp(x1, unit="s"), y1)
    assert (pd.Timestamp(line.x1), line.y1) == (pd.Timestamp(x2, unit="s"), y2)
    assert "SMT 30M" in [note.text for note in figure.layout.annotations]
    first, last = view["ts"].min(), view["ts"].max()
    assert [pd.Timestamp(edge) for edge in figure.layout.xaxis.range] == [
        pd.Timestamp(first, unit="s"), pd.Timestamp(last, unit="s")
    ]  # fmt: skip


def test_trade_figure_of_a_bet_without_an_smt_line_draws_none(synthetic):
    _, result, tmp_path = synthetic
    bet = ordered_trades(result.bets).iloc[0]
    view = view_of(candles_around(tmp_path, WIN_T0), WIN_T0)

    figure = trade_figure(bet, view, None, "5m", "5m")

    assert not [shape for shape in figure.layout.shapes if shape.xref == "x" and shape.yref == "y"]
    assert figure.layout.xaxis.range is None
    assert not any(note.text.startswith("SMT") for note in figure.layout.annotations)


def test_trade_figure_without_a_grid_still_shows_the_candles(synthetic):
    _, result, tmp_path = synthetic
    bet = ordered_trades(result.bets).iloc[1]
    view = view_of(candles_around(tmp_path, LOSS_T0), LOSS_T0)

    figure = trade_figure(bet, view, None, "5m", "5m")

    assert [trace.type for trace in figure.data].count("candlestick") == 1
    (entry,) = [trace for trace in figure.data if trace.type == "scatter"]
    assert entry.text[0] == "Down @ 0.505"
    assert not [shape for shape in figure.layout.shapes if shape.yref == "y"]


def test_coverage_block_message_is_none_at_or_above_the_minimum():
    assert coverage_block_message(0.95) is None
    assert coverage_block_message(1.0) is None


def test_coverage_block_message_names_the_share_below_the_minimum():
    assert coverage_block_message(0.5) == (
        "Only 50.0% of the range's windows are synced (minimum 95%). "
        "Press Sync data, or tick 'Run anyway on partial data'."
    )


def test_coverage_block_message_never_rounds_up_to_the_minimum():
    assert coverage_block_message(0.9499).startswith("Only 94.9% of the range's windows")


def test_coverage_block_message_without_a_closed_window_does_not_ask_for_a_sync():
    assert coverage_block_message(math.nan) == "No window of this range has closed yet."


# --- jobs ------------------------------------------------------------------------------------


def a_job(job_id: str, state: str = "running", **changes) -> JobState:
    values = dict(
        id=job_id, kind="sync", argv=[], state=state, done=0, total=0, message="", pid=1,
        started="", finished=None, error=None, lock=None,
    )  # fmt: skip
    return JobState(**{**values, **changes})


def test_ordered_jobs_puts_running_first_and_keeps_each_groups_order():
    jobs = [a_job("c", "done"), a_job("b", "running"), a_job("a", "failed"), a_job("z", "running")]

    assert [job.id for job in ordered_jobs(jobs)] == ["b", "z", "c", "a"]


@pytest.mark.parametrize(
    ("done", "total", "fraction"), [(0, 0, 0.0), (3, 12, 0.25), (12, 12, 1.0), (15, 12, 1.0)]
)
def test_job_fraction_is_the_clamped_share_done(done, total, fraction):
    assert job_fraction(a_job("a", done=done, total=total)) == fraction


def test_job_line_names_the_job_state_message_and_error():
    job = a_job("20261028-100000-abc123", "failed", message="btc 5m: 3/12 slugs", error="429")

    assert job_line(job) == "sync 20261028-100000-abc123 - failed - btc 5m: 3/12 slugs - 429"


def test_job_line_skips_an_empty_message_and_names_a_kindless_job():
    assert job_line(a_job("x", kind="")) == "job x - running"


def test_skip_table_has_a_row_for_every_count_that_is_an_outcome():
    non_outcomes = {"expected", "missing", "windows", "signals", "overlap"}
    outcome_keys = [key for key, _ in OUTCOME_LABELS]

    assert sorted(outcome_keys) == sorted(set(COUNT_KEYS) - non_outcomes)
    assert [key for key in outcome_keys if key.startswith("no_")][2:5] == [
        "no_price", "no_fill", "no_trades"
    ]


def test_skip_table_labels_the_fill_and_gate_outcomes():
    counts = {**dict.fromkeys(COUNT_KEYS, 0), "windows": 6, "no_fill": 2, "no_trades": 3, "gated": 1}

    table = skip_table(counts).set_index("Outcome")["Windows"]

    assert table["Not enough real trades in the fill window"] == 2
    assert table["Real trades not synced"] == 3
    assert table["Gated by a signal filter"] == 1
    assert table.sum() == 6


# --- diagnostics views ----------------------------------------------------------------------


def test_accuracy_tiles_label_the_hit_rate_and_the_excess():
    values = {
        "n": 120, "hit_rate": 0.55, "p_vs_half": 0.2, "excess": 0.031,
        "excess_ci_low": -0.01, "excess_ci_high": 0.07,
    }  # fmt: skip

    tiles = dict(accuracy_tiles(values))

    assert tiles == {
        "n": "120", "hit rate": "55.0%", "p vs 0.5": "0.200",
        "excess over price": "+3.1 pp", "excess 95% CI": "-1.0 pp to +7.0 pp",
    }  # fmt: skip


def test_accuracy_tiles_of_no_bets_read_n_a():
    nan = float("nan")
    values = {
        "n": 0, "hit_rate": nan, "p_vs_half": nan, "excess": nan,
        "excess_ci_low": nan, "excess_ci_high": nan,
    }  # fmt: skip

    tiles = dict(accuracy_tiles(values))

    assert tiles["hit rate"] == tiles["p vs 0.5"] == tiles["excess over price"] == "n/a"


def test_conditions_view_puts_flagged_rows_first_and_renders_groups_as_text():
    table = pd.DataFrame(
        {
            "condition": ["hour", "vol_bucket", "vol_bucket", "weekday"],
            "group": [np.int64(9), "high", "low", np.int64(2)],
            "n": [150, 200, 90, 40],
            "hit_rate": [0.5, 0.6, 0.4, 0.5],
            "excess": [0.0, 0.1, -0.1, 0.0],
            "p_vs_rest": [0.5, 0.001, 0.01, float("nan")],
            "q": [0.5, 0.004, 0.02, float("nan")],
            "flagged": [False, True, False, False],
        }
    )

    view = conditions_view(table)

    assert list(view["Group"]) == ["high", "low", "9", "2"]
    assert list(view["Stands out"]) == ["yes", "", "", ""]
    assert view.loc[0, "Hit rate (%)"] == pytest.approx(60.0)
    assert view.loc[0, "Excess (pp)"] == pytest.approx(10.0)


def test_conditions_view_of_an_empty_table_is_empty_with_its_columns():
    empty = pd.DataFrame(
        columns=["condition", "group", "n", "hit_rate", "excess", "p_vs_rest", "q", "flagged"]
    ).astype({"flagged": bool})

    view = conditions_view(empty)

    assert view.empty and "Stands out" in view.columns


def test_horizon_view_scales_the_hit_rate_to_percent():
    table = pd.DataFrame({"k": [1, 2, 3], "n": [10, 9, 8], "hit_rate": [0.6, 0.5, float("nan")]})

    view = horizon_view(table)

    assert list(view["n"]) == [10, 9, 8]
    assert view["Hit rate (%)"].iloc[0] == pytest.approx(60.0)
    assert math.isnan(view["Hit rate (%)"].iloc[2])


def test_describe_settings_without_gates_says_nothing_about_gates(synthetic):
    settings, _, _ = synthetic

    assert "gates" not in describe_settings(settings)


def test_describe_settings_lists_a_single_gate(synthetic):
    settings, _, _ = synthetic

    text = describe_settings(replace(settings, vol_filter="high"))

    assert text.endswith("gates: volatility high")


def test_describe_settings_lists_every_gate_that_is_on(synthetic):
    settings, _, _ = synthetic

    text = describe_settings(
        replace(
            settings, trend_filter="with", vol_filter="high", min_strength=0.25,
            first_touch_only=True,
        )
    )

    assert text.endswith(
        "gates: trend with, volatility high, min strength 0.25, first touch only"
    )


def test_a_group_that_is_extreme_only_in_the_holdout_is_not_flagged():
    rng = np.random.default_rng(1)
    in_sample = pd.DataFrame(
        {
            "vol_bucket": rng.choice(["low", "high"], 600),
            "won": rng.random(600) < 0.5,
            "entry": 0.5,
            "holdout": False,
        }
    )
    holdout = pd.DataFrame(
        {"vol_bucket": ["high"] * 300, "won": [True] * 300, "entry": 0.5, "holdout": True}
    )
    bets = pd.concat([in_sample, holdout], ignore_index=True)

    with_holdout = condition_table(bets)
    before_holdout = condition_table(in_sample_bets(bets))

    assert with_holdout["flagged"].any()
    assert not before_holdout["flagged"].any()


def test_in_sample_bets_without_a_holdout_column_are_all_the_bets():
    bets = pd.DataFrame({"won": [True, False]})

    assert in_sample_bets(bets) is bets
