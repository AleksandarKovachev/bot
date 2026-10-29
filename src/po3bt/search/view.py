"""What the strategy finder page shows: tables, tiles and the walk-forward figure from a report."""

import json
from dataclasses import replace
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go

from po3bt.search.evaluate import apply_filter, min_bets_factor
from po3bt.search.paths import RUNS_ENV, default_runs_root  # noqa: F401
from po3bt.search.report import holdout_note, verdict_banner  # noqa: F401  (for the page)
from po3bt.search.space import FILTERS_BY_ID, filters_for, sample_configs, with_filter
from po3bt.search.spec import FinderSpec, effective_start, holdout_start
from po3bt.settings import BacktestSettings, settings_from_dict
from po3bt.timeutil import REGIME_CUTOVER_1, REGIME_CUTOVER_2
from po3bt.ui_model import BLUE, GRAY, fmt_money, fmt_p, fmt_pct

LEADERBOARD_COLUMNS = (
    "Strategy", "Bets", "Win rate", "Break-even", "Edge (pp)", "PnL", "ROI",
    "p (boot)", "p (Holm)", "Folds +", "Edge +1¢ (pp)", "Eligible", "Recommended",
)  # fmt: skip
PRE_COLUMN = "Pre-holdout (all, cap 0.99)"
OOS_COLUMN = "OOS (on the picks' filters)"
NO_PICK = "no pick"
DAY_S = 86_400
REGIME_HELP = (
    "current: only the windows under today's resolution rule (the TWAP rule), so 5m markets "
    f"from {pd.Timestamp(REGIME_CUTOVER_2, unit='s'):%Y-%m-%d} and 15m markets from "
    f"{pd.Timestamp(REGIME_CUTOVER_1, unit='s'):%Y-%m-%d}; 1h markets keep the whole range. "
    "all: the whole range, whatever rule each window resolved by."
)

SAVE_LOCKED = (
    "Saving is locked until the holdout is revealed — a preset has no date range, so it could "
    "run on the holdout."
)

def strategy_settings(row: dict) -> BacktestSettings:
    """The settings that reproduce a leaderboard row: its configuration with its filter's
    sessions and price cap, which the finder applies to the bets after the backtest."""
    return with_filter(settings_from_dict(row["settings"]), row["filter"])


def handover_settings(report: dict, row: dict) -> BacktestSettings:
    """strategy_settings for another page. Until the holdout is revealed the range ends at the
    UTC day before the holdout starts, so a backtest of it cannot show the holdout."""
    s = strategy_settings(row)
    if report.get("holdout") is not None:
        return s
    edge = holdout_start(FinderSpec.from_json(json.dumps(report["spec"])))
    return replace(s, end_ts=edge - edge % DAY_S)


def effective_start_note(spec: FinderSpec) -> str:
    """Where the search really starts: Regime current can clip the start of the range."""
    try:
        start = effective_start(spec)
    except ValueError as error:
        return f"{str(error)[0].upper()}{str(error)[1:]}."
    note = f"The search starts on {_moment(start)}"
    if start > spec.start_ts:
        note += f": Regime current skips the {spec.duration} windows before the TWAP rule"
    return note + "."


def finder_origin(report: dict, run: str) -> dict:
    """What the Backtest page needs to say about settings handed over from this report."""
    spec = FinderSpec.from_json(json.dumps(report["spec"]))
    scored = report.get("scored") or {  # a report from before "scored" was written
        "configs": len(sample_configs(spec)),
        "filters": len(filters_for(spec.profile)),
    }
    return {
        "run": run,
        "holdout_start": holdout_start(spec),
        "revealed": report.get("holdout") is not None,
        "n_configs": scored["configs"],
        "n_filters": scored["filters"],
    }


def finder_origin_note(origin: dict) -> str:
    """The warning above a backtest of settings handed over by the finder."""
    scored = (
        f"the finder scored {origin['n_configs']} configurations × {origin['n_filters']} filters"
    )
    since = _moment(origin["holdout_start"])
    if not origin["revealed"]:
        return (
            f"Selected by the strategy finder on this range: the Holdout column here is "
            f"in-sample for that search ({scored}). The finder's own holdout from {since} is "
            "locked."
        )
    # after a reveal the range runs on through the finder's holdout, which this Holdout
    # column then is: the In-sample column is the search's training data
    return (
        f"Selected by the strategy finder on this range: the In-sample column here is "
        f"in-sample for that search ({scored}). The finder's own holdout from {since} is "
        "revealed."
    )


def _moment(ts: int) -> str:
    moment = pd.Timestamp(ts, unit="s", tz="UTC")
    return moment.strftime("%Y-%m-%d UTC" if ts % DAY_S == 0 else "%Y-%m-%d %H:%M UTC")


def selected_row(report: dict, selected: list[int]) -> dict | None:
    """The leaderboard row of a single-row selection; the recommendation when nothing valid is
    selected (a selection left from a longer table must not reach past this one)."""
    rows = report["leaderboard"]
    if len(selected) == 1 and 0 <= selected[0] < len(rows):
        return rows[selected[0]]
    return recommendation_row(report)


def recommendation_row(report: dict) -> dict | None:
    key = report.get("recommendation")
    for row in report["leaderboard"]:
        if row["key"] == key:
            return row
    return report.get("recommendation_row")


def recommended_slugs(report: dict, holdout: bool) -> list[str]:
    """The market slugs of the recommendation's bets before the holdout, or in it."""
    key = report["recommendation"]
    digest, filter_id = key.split("|", 1)
    bets = pd.read_parquet(Path(report["bets_dir"]) / f"{digest}.parquet")
    edge = holdout_start(FinderSpec.from_json(json.dumps(report["spec"])))
    bets = bets[bets["start_ts"] >= edge] if holdout else bets[bets["start_ts"] < edge]
    return sorted(set(apply_filter(bets, FILTERS_BY_ID[filter_id])["slug"]))


def _num(value) -> float:
    return float("nan") if value is None else float(value)


def _pp(value) -> float:
    return _num(value) * 100


def leaderboard_frame(report: dict) -> pd.DataFrame:
    rows = [
        {
            "Strategy": row["description"],
            "Bets": row["n"],
            "Win rate": _pp(row["win_rate"]),
            "Break-even": _pp(row["break_even"]),
            "Edge (pp)": _pp(row["edge"]),
            "PnL": _num(row["pnl"]),
            "ROI": _pp(row["roi"]),
            "p (boot)": _num(row["p_boot"]),
            "p (Holm)": _num(row["p_holm"]),
            "Folds +": f"{row['folds_positive']}/{row['folds_total']}",
            "Edge +1¢ (pp)": _pp(row["edge_plus_1c"]),
            "Eligible": _eligible(report, row),
            "Recommended": row["key"] == report.get("recommendation"),
            "key": row["key"],
        }
        for row in report["leaderboard"]
    ]
    return pd.DataFrame(rows, columns=[*LEADERBOARD_COLUMNS, "key"])


def _eligible(report: dict, row: dict) -> bool:
    """As many bets as the recommendation needs over all the folds."""
    if row.get("eligible") is not None:
        return bool(row["eligible"])
    spec = FinderSpec.from_json(json.dumps(report["spec"]))  # a report from before "eligible"
    need = spec.min_bets_per_fold * min_bets_factor(spec.profile) * len(report["folds"])
    return row["n"] >= need


def _baseline_cell(stats: dict) -> str:
    return (
        f"{stats['n']} bets, edge {_text_pp(stats['edge'])}, PnL {_text_money(stats['pnl'])}"
    )


def _text_pp(value) -> str:
    return "n/a" if value is None else f"{value * 100:+.1f} pp"


def _text_money(value) -> str:
    return "n/a" if value is None else fmt_money(float(value))


def baselines_frame(report: dict) -> pd.DataFrame:
    rows = [
        {
            "Baseline": row["description"],
            PRE_COLUMN: _baseline_cell(row["pre"]),
            OOS_COLUMN: _baseline_cell(row["oos"]),
        }
        for row in report["baselines"]
    ]
    return pd.DataFrame(rows, columns=["Baseline", PRE_COLUMN, OOS_COLUMN])


def picks_frame(report: dict) -> pd.DataFrame:
    rows = [
        {
            "From (UTC)": _day(lo),
            "To (UTC)": _day(hi),
            "Pick": description or NO_PICK,
        }
        for lo, hi, _, description in report["walk_forward"]["picks"]
    ]
    return pd.DataFrame(rows, columns=["From (UTC)", "To (UTC)", "Pick"])


def _day(ts: int) -> str:
    return pd.Timestamp(ts, unit="s", tz="UTC").strftime("%Y-%m-%d")


def summary_tiles_of(stats: dict | None) -> list[tuple[str, str]]:
    """Label and text of the tiles for a report summary (the walk-forward or the holdout)."""
    if stats is None:
        return []
    return [
        ("n", str(stats["n"])),
        ("win rate", _fmt_frac(stats.get("win_rate"))),
        ("break-even", _fmt_frac(stats.get("break_even"))),
        ("edge", _text_pp(stats.get("edge"))),
        ("p (day bootstrap)", "n/a" if stats.get("p_boot") is None else fmt_p(stats["p_boot"])),
        ("PnL", _text_money(stats.get("pnl"))),
        ("ROI", _fmt_frac(stats.get("roi"))),
    ]


def _fmt_frac(value) -> str:
    return "n/a" if value is None else fmt_pct(float(value))


def walk_forward_figure(report: dict) -> go.Figure:
    equity = report["walk_forward"]["equity"]
    figure = go.Figure(
        go.Scatter(
            x=pd.to_datetime([point[0] for point in equity], unit="s"),
            y=[point[1] for point in equity],
            mode="lines",
            line={"color": BLUE, "width": 2, "shape": "hv"},
            hovertemplate="%{x|%Y-%m-%d %H:%M} UTC<br>%{y:$,.2f}<extra></extra>",
        )
    )
    figure.add_hline(y=0, line_width=1, line_color=GRAY, opacity=0.6)
    figure.update_layout(
        showlegend=False,
        height=320,
        margin={"l": 10, "r": 10, "t": 30, "b": 10},
        yaxis={"title": "Cumulative out-of-sample PnL ($)", "zeroline": False},
    )
    return figure


def list_runs(runs_root: Path) -> list[Path]:
    """The finder run directories under runs_root/search, newest first (names start with the
    job's UTC start time). The shared bets cache is not a run."""
    root = Path(runs_root) / "search"
    if not root.is_dir():
        return []
    runs = [path for path in root.iterdir() if path.is_dir() and path.name != "cache"]
    return sorted(runs, key=lambda path: path.name, reverse=True)


def reveal_note(count: int) -> str:
    plural = "time" if count == 1 else "times"
    return f"Holdout revealed {count} {plural} on this range or an overlapping one."


def unclean_note(count: int) -> str | None:
    """From the second reveal on, the holdout has been looked at before and is no longer clean."""
    return f"revealed {count} times — no longer clean" if count >= 2 else None
