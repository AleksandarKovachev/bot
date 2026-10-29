"""A Markdown report of one backtest run, written beside the run log so runs can be compared."""

import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from po3bt.settings import BacktestSettings
from po3bt.sim.backtest import BacktestResult
from po3bt.stats.health import Check
from po3bt.stats.metrics import breakdown
from po3bt.ui_model import describe_settings, fmt_pct

REPORTS_ENV = "PO3BT_REPORTS"
REPO_DIR = Path(__file__).resolve().parents[3]  # src/po3bt/stats/run_report.py is in the repository
REPLACE_ATTEMPTS = 5
BREAKDOWNS = ("session", "kind", "month")
SPLIT_NAMES = (("all", "All"), ("in_sample", "In-sample"), ("holdout", "Holdout"))
TIME_FORMAT = "%Y-%m-%d %H:%M"


def default_reports_dir() -> Path:
    return Path(os.environ.get(REPORTS_ENV) or REPO_DIR / "runs" / "reports")


IN_SAMPLE_NOTE = "Accuracy, conditions and horizon use the in-sample bets (before the holdout)."


def write_run_report(
    reports_dir: Path,
    s: BacktestSettings,
    result: BacktestResult,
    split: dict,
    checks: list[Check],
    accuracy: dict | None,
    conditions: pd.DataFrame | None,
    horizon: pd.DataFrame | None,
    coverage: pd.DataFrame,
) -> Path:
    """Write the report as <UTC time>-<asset>-<duration>-<hash[:8]>.md and return its path.

    The directory is created when missing and the file is replaced atomically.
    """
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    path = reports_dir / f"{stamp}-{s.asset}-{s.duration}-{s.settings_hash()[:8]}.md"
    sections = [
        ("Settings", _settings(s)),
        ("Summary", _summary(split)),
        ("Health", _health(checks)),
        ("Accuracy", f"{IN_SAMPLE_NOTE}\n\n{_accuracy(accuracy)}"),
        ("Conditions that stand out", _conditions(conditions)),
        ("Horizon", _horizon(horizon)),
        ("Breakdowns", _breakdowns(result.bets)),
        ("Coverage", _coverage(coverage)),
    ]
    text = f"# Backtest run {s.settings_hash()[:8]}\n\n" + "".join(
        f"## {title}\n\n{body}\n\n" for title, body in sections
    )
    reports_dir.mkdir(parents=True, exist_ok=True)
    _write(path, text)
    return path


def _write(path: Path, text: str) -> None:
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(text, encoding="utf-8", newline="\n")
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(temp, path)
            return
        except PermissionError:  # Windows: a reader has the file open for a moment
            if attempt == REPLACE_ATTEMPTS - 1:
                temp.unlink(missing_ok=True)
                raise
            time.sleep(0.05)


def _settings(s: BacktestSettings) -> str:
    start = datetime.fromtimestamp(s.start_ts, tz=timezone.utc).strftime(TIME_FORMAT)
    end = datetime.fromtimestamp(s.end_ts, tz=timezone.utc).strftime(TIME_FORMAT)
    return f"{describe_settings(s)}\n\nRange (UTC): {start} to {end}\n\nSettings hash: {s.settings_hash()}"


def _summary(split: dict) -> str:
    rows = [
        [label, *_summary_cells(split[key])] for key, label in SPLIT_NAMES if key in split
    ]
    return _table(["split", "n", "win rate", "break-even", "p", "pnl", "roi", "max drawdown"], rows)


def _summary_cells(values: dict) -> list[str]:
    return [
        _num(values.get("n"), "{:d}"),
        _pct(values.get("win_rate")),
        _pct(values.get("break_even")),
        _num(values.get("p_value"), "{:.3f}"),
        _num(values.get("pnl"), "{:.2f}"),
        _pct(values.get("roi")),
        _num(values.get("max_drawdown"), "{:.2f}"),
    ]


def _health(checks: list[Check]) -> str:
    if not checks:
        return "none"
    return "\n".join(f"- **{c.level}** `{c.code}`: {c.message}" for c in checks)


def _accuracy(values: dict | None) -> str:
    if not values:
        return "not available"
    rows = [
        [
            _num(values.get("n"), "{:d}"),
            _pct(values.get("hit_rate")),
            _num(values.get("p_vs_half"), "{:.3f}"),
            _pct(values.get("excess")),
            f"{_pct(values.get('excess_ci_low'))} to {_pct(values.get('excess_ci_high'))}",
        ]
    ]
    return _table(["n", "hit rate", "p vs 0.5", "excess over entry", "excess 95% CI"], rows)


def _conditions(table: pd.DataFrame | None) -> str:
    if table is None or len(table) == 0 or not table["flagged"].any():
        return "none"
    rows = [
        [
            str(row.condition),
            str(row.group),
            str(int(row.n)),
            _pct(row.hit_rate),
            _pct(row.excess),
            _num(row.p_vs_rest, "{:.4f}"),
            _num(row.q, "{:.4f}"),
        ]
        for row in table[table["flagged"]].itertuples()
    ]
    return _table(["condition", "group", "n", "hit rate", "excess", "p vs rest", "q"], rows)


def _horizon(table: pd.DataFrame | None) -> str:
    if table is None or len(table) == 0:
        return "not available"
    rows = [
        [str(int(row.k)), str(int(row.n)), _pct(row.hit_rate)] for row in table.itertuples()
    ]
    return _table(["k (windows ahead)", "n", "hit rate"], rows)


def _breakdowns(bets: pd.DataFrame) -> str:
    parts = []
    for by in BREAKDOWNS:
        parts.append(f"### {by}\n")
        needed = "start_ts" if by == "month" else by
        table = breakdown(bets, by) if needed in bets else pd.DataFrame()
        if len(table) == 0:
            parts.append("none\n")
            continue
        rows = [
            [str(row[by]), *_summary_cells(row)[:2], *_summary_cells(row)[3:]]
            for _, row in table.iterrows()
        ]
        parts.append(_table([by, "n", "win rate", "p", "pnl", "roi", "max drawdown"], rows) + "\n")
    return "\n".join(parts).rstrip()


def _coverage(table: pd.DataFrame) -> str:
    if len(table) == 0:
        return "none"
    rows = [
        [str(row.month), str(int(row.expected)), str(int(row.stored)), _pct(row.share)]
        for row in table.itertuples()
    ]
    return _table(["month", "expected", "stored", "share"], rows)


def _table(header: list[str], rows: list[list[str]]) -> str:
    lines = [f"| {' | '.join(header)} |", f"|{'|'.join(' --- ' for _ in header)}|"]
    lines += [f"| {' | '.join(row)} |" for row in rows]
    return "\n".join(lines)


def _pct(value: object) -> str:
    return "n/a" if value is None else fmt_pct(float(value))


def _num(value: object, template: str) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "n/a"
    return template.format(int(value) if template == "{:d}" else float(value))
