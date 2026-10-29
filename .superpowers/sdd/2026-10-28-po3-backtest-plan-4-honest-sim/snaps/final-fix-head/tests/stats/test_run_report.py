import re
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from po3bt.settings import BacktestSettings
from po3bt.sim.backtest import BacktestResult
from po3bt.stats import run_report
from po3bt.stats.diagnostics import condition_table
from po3bt.stats.health import Check
from po3bt.stats.metrics import split_summary
from test_metrics import make_bets

START = 1735914600
SETTINGS = BacktestSettings(asset="btc", duration="5m", start_ts=START, end_ts=START + 86_400)
HEADINGS = [
    "Settings", "Summary", "Health", "Accuracy", "Conditions that stand out", "Horizon",
    "Breakdowns", "Coverage",
]  # fmt: skip
COVERAGE = pd.DataFrame(
    {"month": ["2025-01"], "expected": [100], "stored": [97], "share": [0.97]}
)


def write(reports_dir, conditions=None, **overrides):
    bets = make_bets(20, session=["NY"] * 10 + ["Asia"] * 10, kind="bull")
    result = BacktestResult(bets=bets, counts={"signals": 20, "bets": 20})
    args = {
        "s": SETTINGS, "result": result, "split": split_summary(bets),
        "checks": [Check("warning", "thin", "few bets")],
        "accuracy": {"n": 20, "hit_rate": 0.55, "p_vs_half": 0.5, "excess": 0.05,
                     "excess_ci_low": -0.1, "excess_ci_high": 0.2},
        "conditions": conditions, "horizon": pd.DataFrame(
            {"k": [1, 2], "n": [20, 19], "hit_rate": [0.55, float("nan")]}),
        "coverage": COVERAGE,
    }  # fmt: skip
    return run_report.write_run_report(reports_dir, **{**args, **overrides})


def test_file_name_follows_the_pattern(tmp_path):
    before = datetime.now(timezone.utc).replace(microsecond=0)

    path = write(tmp_path)

    pattern = rf"\d{{8}}-\d{{6}}-btc-5m-{SETTINGS.settings_hash()[:8]}\.md"
    assert re.fullmatch(pattern, path.name)
    stamp = datetime.strptime(path.name[:15], "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc)
    assert abs((stamp - before).total_seconds()) < 60


def test_sections_come_in_order(tmp_path):
    text = write(tmp_path).read_text(encoding="utf-8")

    assert re.findall(r"^## (.+)$", text, flags=re.M) == HEADINGS
    assert "warning" in text and "few bets" in text


def test_nothing_flagged_says_none(tmp_path):
    table = condition_table(make_bets(20, session=["NY"] * 10 + ["Asia"] * 10))

    text = write(tmp_path, conditions=table).read_text(encoding="utf-8")

    section = text.split("## Conditions that stand out")[1].split("## Horizon")[0]
    assert section.strip() == "none"


def test_flagged_rows_are_plain_text(tmp_path):
    table = pd.DataFrame(
        {"condition": ["regime"], "group": [np.int64(3)], "n": [150], "hit_rate": [0.6],
         "excess": [0.1], "p_vs_rest": [0.001], "q": [0.01], "flagged": [True]}
    )  # fmt: skip

    text = write(tmp_path, conditions=table).read_text(encoding="utf-8")

    section = text.split("## Conditions that stand out")[1].split("## Horizon")[0]
    assert "| regime | 3 |" in section


def test_missing_diagnostics_still_write_every_section(tmp_path):
    text = write(tmp_path, accuracy=None, conditions=None, horizon=None, checks=[]).read_text(
        encoding="utf-8"
    )

    assert re.findall(r"^## (.+)$", text, flags=re.M) == HEADINGS


def test_missing_directory_with_spaces_is_created(tmp_path):
    target = tmp_path / "my reports" / "sub dir"

    path = write(target)

    assert path.parent == target
    assert path.exists()
    assert not list(target.glob("*.tmp"))


def test_default_dir_reads_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv(run_report.REPORTS_ENV, str(tmp_path / "x y"))

    assert run_report.default_reports_dir() == tmp_path / "x y"

    monkeypatch.delenv(run_report.REPORTS_ENV)
    assert run_report.default_reports_dir().parts[-2:] == ("runs", "reports")


def test_diagnostics_are_labelled_in_sample(tmp_path):
    text = write(tmp_path).read_text(encoding="utf-8")

    section = text.split("## Accuracy")[1].split("## Conditions that stand out")[0]
    assert section.strip().startswith(run_report.IN_SAMPLE_NOTE)


def test_a_confluence_timeframe_group_keeps_its_pipe_inside_its_cell(tmp_path):
    table = pd.DataFrame(
        {
            "condition": ["tfs"], "group": ["A:5m|B:5m"], "n": [120], "hit_rate": [0.6],
            "excess": [0.08], "p_vs_rest": [0.001], "q": [0.01], "flagged": [True],
        }
    )  # fmt: skip

    text = write(tmp_path, conditions=table).read_text(encoding="utf-8")

    section = text.split("## Conditions that stand out")[1].split("## ")[0]
    (row,) = [line for line in section.splitlines() if line.startswith("| tfs")]
    assert r"A:5m\|B:5m" in row
    cells = re.split(r"(?<!\\)\|", row.strip())[1:-1]
    assert len(cells) == 7  # condition, group, n, hit rate, excess, p vs rest, q
