"""The strategy finder's report: leaderboard, walk-forward, baselines, verdict and holdout reveal."""

import json
import math
import os
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from scipy.stats import binomtest

from po3bt.search.evaluate import WalkForward, apply_filter, fold_pnls, holm, score
from po3bt.search.space import BASELINE_FILTER, FILTERS, PROFILE_CAPS
from po3bt.search.spec import FinderError, FinderSpec, holdout_start
from po3bt.settings import BacktestSettings
from po3bt.stats.metrics import edge_at, summary
from po3bt.stats.runlog import _json_safe
from po3bt.ui_model import describe_settings

LEADERBOARD_SIZE = 25
REVEALS_ENV = "PO3BT_REVEALS"
REPO_DIR = Path(__file__).resolve().parents[3]  # src/po3bt/search/report.py is in the repository
REPLACE_ATTEMPTS = 20
MIN_OOS_BETS = 200
MIN_FOLDS_POSITIVE = 0.6
P_BOOT_MAX = 0.05
REVEAL_KIND = "holdout_reveal"
NO_ELIGIBLE = "no eligible candidate (too few bets or below the profile's bound)"
_FILTERS_BY_ID = {f.id: f for f in FILTERS}


def default_reveals_path() -> Path:
    return Path(os.environ.get(REVEALS_ENV) or REPO_DIR / "runs" / "reveals.jsonl")


def build_report(
    spec: FinderSpec,
    settings_by_hash: Mapping[str, BacktestSettings],
    cands: Mapping[str, pd.DataFrame],
    folds,
    wf: WalkForward,
    recommendation: str | None,
    baseline_cands: Mapping[str, pd.DataFrame],
) -> dict:
    """baseline_cands: each baseline config on the unfiltered bets, which the profile filters
    may not include (see evaluate.baseline_candidates)."""
    folds = [(int(lo), int(hi)) for lo, hi in folds]
    _require_pre_holdout(spec, cands)
    _require_pre_holdout(spec, baseline_cands)
    # Holm runs over every candidate with bets, whatever the profile deems eligible: shrinking
    # the family after looking at the data would understate the p-values
    live = [(key, bets) for key, bets in cands.items() if len(bets) > 0]
    adjusted = holm([_p_value(bets) for _, bets in live])
    p_holm = {key: p for (key, _), p in zip(live, adjusted, strict=True)}
    ranked = _ranked(cands, spec.profile)
    rows = [
        _row(key, bets, settings_by_hash, folds, p_holm[key], spec.profile)
        for key, bets in ranked[:LEADERBOARD_SIZE]
    ]
    report = {
        "spec": json.loads(spec.to_json()),
        "profile": spec.profile,
        "folds": [[lo, hi] for lo, hi in folds],
        "leaderboard": rows,
        "walk_forward": {
            "summary": _with_edge(summary(wf.oos_bets)),
            "picks": [
                [lo, hi, key, None if key is None else _describe(key, settings_by_hash)]
                for lo, hi, key in wf.picks
            ],
            "stability": _stability(wf, recommendation),
            "equity": _equity(wf.oos_bets),
        },
        "baselines": _baselines(settings_by_hash, baseline_cands, wf),
        "recommendation": recommendation,
        # the recommendation can rank below the leaderboard: the verdict reads its stats here
        "recommendation_row": None,
        "holdout": None,
    }
    if recommendation is not None and recommendation in cands:
        report["recommendation_row"] = _row(
            recommendation,
            cands[recommendation],
            settings_by_hash,
            folds,
            p_holm.get(recommendation, float("nan")),
            spec.profile,
        )
    report = _json_safe(report)
    report["verdict"] = verdict(report, None)
    return report


def _require_pre_holdout(spec: FinderSpec, cands: Mapping[str, pd.DataFrame]) -> None:
    start = holdout_start(spec)
    for key, bets in cands.items():
        if len(bets) and int(bets["start_ts"].max()) >= start:
            raise ValueError(f"candidate {key} has bets in the holdout (start_ts >= {start})")


def verdict(report: dict, holdout: dict | None) -> dict:
    if report.get("recommendation") is None:
        return {"status": "no_edge", "failed": [NO_ELIGIBLE]}
    oos = report["walk_forward"]["summary"]
    failed = []
    if not _above(oos.get("edge"), 0):
        failed.append("walk-forward OOS edge ≤ 0")
    if not _below(oos.get("p_boot"), P_BOOT_MAX):
        failed.append("walk-forward p_boot ≥ 0.05")
    if not _at_least(oos.get("n"), MIN_OOS_BETS):
        failed.append("fewer than 200 walk-forward bets")
    failed += _baseline_failures(report, oos)
    row = _recommendation_row(report)
    if row is None or not _above(row.get("edge_plus_1c"), 0):
        failed.append("edge at +1¢ ≤ 0")
    if row is None or not _at_least(_ratio(row), MIN_FOLDS_POSITIVE):
        failed.append("positive in fewer than 60% of folds")
    if holdout is not None and not _above(holdout.get("edge"), 0):
        failed.append("holdout edge ≤ 0")
    if failed:
        status = "no_edge"
    else:
        status = "pre_holdout_pass" if holdout is None else "tradeable"
    return {"status": status, "failed": failed}


def _baseline_failures(report: dict, oos: dict) -> list[str]:
    baselines = report["baselines"]
    if not baselines:
        return ["no baselines to compare against"]
    picked = {pick[2].split("|")[0] for pick in report["walk_forward"]["picks"] if pick[2]}
    recommended = (report.get("recommendation") or "").split("|")[0]
    oos_pnl = oos.get("pnl")
    failed = []
    for baseline in baselines:
        # a baseline is exempt only when the walk-forward is that baseline in every fold and it
        # is also the recommendation: then the strategy under test is the baseline itself
        digest = baseline["key"].split("|")[0]
        if picked == {digest} and recommended == digest:
            continue
        if not _below(baseline["oos"].get("pnl") or 0.0, oos_pnl):
            failed.append(f"a baseline beat the walk-forward: {baseline['description']}")
    return failed


def reveal_holdout(run_dir: Path, bets_dir: Path, reveals_path: Path) -> dict:
    report_path = run_dir / "report.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    key = report.get("recommendation")
    if key is None:
        raise FinderError("nothing to reveal: no recommendation")
    spec = FinderSpec.from_json(json.dumps(report["spec"]))
    digest, filter_id = key.split("|", 1)

    bets = pd.read_parquet(Path(bets_dir) / f"{digest}.parquet")
    bets = bets[bets["start_ts"] >= holdout_start(spec)]
    result = _with_edge(summary(apply_filter(bets, _FILTERS_BY_ID[filter_id])))

    report["holdout"] = _json_safe(result)
    report["verdict"] = verdict(report, report["holdout"])
    # log first: if the log cannot be written, the holdout is not disclosed
    _append_reveal(reveals_path, spec, key)
    write_json(report_path, report)
    write_finder_markdown(run_dir, report)
    return {
        "summary": report["holdout"],
        "reveals": count_reveals(
            reveals_path, spec.asset, spec.duration, spec.start_ts, spec.end_ts
        ),
    }


def count_reveals(path: Path, asset: str, duration: str, start_ts: int, end_ts: int) -> int:
    """Holdout reveals logged for this asset and duration on a range overlapping
    [start_ts, end_ts). A missing file counts as 0; blank or corrupt lines are skipped."""
    if not path.exists():
        return 0
    count = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
            if (
                entry["kind"] == REVEAL_KIND
                and entry["asset"] == asset
                and entry["duration"] == duration
                and entry["start_ts"] < end_ts
                and start_ts < entry["end_ts"]
            ):
                count += 1
        except (ValueError, KeyError, TypeError):
            continue
    return count


def _append_reveal(path: Path, spec: FinderSpec, key: str) -> None:
    entry = {
        "kind": REVEAL_KIND,
        "asset": spec.asset,
        "duration": spec.duration,
        "start_ts": spec.start_ts,
        "end_ts": spec.end_ts,
        "key": key,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(entry, allow_nan=False) + "\n")


def write_json(path: Path, values: dict) -> None:
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(values, allow_nan=False), encoding="utf-8")
    _replace(temp, path)


def _replace(temp: Path, path: Path) -> None:
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(temp, path)
            return
        except PermissionError:  # Windows: a reader has the file open for a moment
            if attempt == REPLACE_ATTEMPTS - 1:
                temp.unlink(missing_ok=True)
                raise
            time.sleep(0.05)


def _above(value, limit) -> bool:
    return value is not None and limit is not None and value > limit  # NaN compares false


def _below(value, limit) -> bool:
    return value is not None and limit is not None and value < limit


def _at_least(value, limit) -> bool:
    return value is not None and limit is not None and value >= limit


def _ratio(row: dict) -> float | None:
    total = row.get("folds_total")
    if not total or row.get("folds_positive") is None:
        return None
    return row["folds_positive"] / total


def _recommendation_row(report: dict) -> dict | None:
    key = report["recommendation"]
    for row in report["leaderboard"]:
        if row["key"] == key:
            return row
    return report.get("recommendation_row")


def _with_edge(stats: dict) -> dict:
    return {**stats, "edge": stats["win_rate"] - stats["break_even"]}


def _p_value(bets: pd.DataFrame) -> float:
    n = len(bets)
    break_even = float((bets["entry"] + bets["fee_ps"]).mean())
    wins = int(bets["won"].sum())
    return float(binomtest(wins, n, p=break_even, alternative="greater").pvalue)


def _ranked(cands: Mapping[str, pd.DataFrame], profile: str) -> list[tuple[str, pd.DataFrame]]:
    scored = [(key, bets, score(bets, profile)) for key, bets in cands.items() if len(bets) > 0]
    # a candidate the profile scores -inf is not eligible, so it is not on the leaderboard
    live = [(key, bets, value) for key, bets, value in scored if value != -math.inf]
    live.sort(key=lambda item: (-item[2], -float(item[1]["pnl"].sum()), item[0]))
    return [(key, bets) for key, bets, _ in live]


def _describe(key: str, settings_by_hash: Mapping[str, BacktestSettings]) -> str:
    digest, filter_id = key.split("|", 1)
    return f"{describe_settings(settings_by_hash[digest])} · {filter_id}"


def _row(key, bets, settings_by_hash, folds, p_holm, profile) -> dict:
    digest, filter_id = key.split("|", 1)
    stats = summary(bets)
    pnls = fold_pnls(bets, folds)
    return {
        "key": key,
        "settings": json.loads(settings_by_hash[digest].canonical_json()),
        "filter": filter_id,
        "description": _describe(key, settings_by_hash),
        "n": stats["n"],
        "win_rate": stats["win_rate"],
        "break_even": stats["break_even"],
        "edge": stats["win_rate"] - stats["break_even"],
        "pnl": stats["pnl"],
        "roi": stats["roi"],
        "score": score(bets, profile),
        "p_value": stats["p_value"],
        "p_boot": stats["p_boot"],
        "p_holm": p_holm,
        "folds_positive": sum(1 for pnl in pnls if pnl > 0),
        "folds_total": len(pnls),
        "edge_plus_1c": edge_at(bets, 0.01)["edge"],
    }


def _stability(wf: WalkForward, recommendation: str | None) -> float:
    if recommendation is None or not wf.picks:
        return 0.0
    digest = recommendation.split("|")[0]
    same = sum(1 for _, _, key in wf.picks if key is not None and key.split("|")[0] == digest)
    return same / len(wf.picks)


def _equity(oos: pd.DataFrame) -> list[list[float]]:
    if "start_ts" not in oos.columns or oos.empty:
        return []
    ordered = oos.sort_values("start_ts", kind="stable")
    return [
        [int(ts), float(total)]
        for ts, total in zip(ordered["start_ts"], ordered["pnl"].cumsum(), strict=True)
    ]


def _baselines(settings_by_hash, cands, wf) -> list[dict]:
    rows = []
    for key, bets in cands.items():
        digest, filter_id = key.split("|", 1)
        if filter_id != BASELINE_FILTER.id or settings_by_hash[digest].signal != "baseline":
            continue
        # like for like: in each test fold with a pick, the baseline on that pick's filter
        parts = [
            apply_filter(
                bets[(bets["start_ts"] >= lo) & (bets["start_ts"] < hi)],
                _FILTERS_BY_ID[pick.split("|", 1)[1]],
            )
            for lo, hi, pick in wf.picks
            if pick is not None
        ]
        in_test = pd.concat(parts, ignore_index=True) if parts else bets.iloc[0:0]
        rows.append(
            {
                "key": key,
                "description": _describe(key, settings_by_hash),
                "pre": _with_edge(summary(bets)),
                "oos": _with_edge(summary(in_test)),
            }
        )
    return rows


_PROFILE_RULES = {
    "conservative": "Selects on the Wilson lower bound at z = 2.326 and needs twice the bets "
    "per fold",
    "balanced": "Selects on the Wilson lower bound at z = 1.645",
    "aggressive": "Selects on total training PnL among candidates whose Wilson lower bound at "
    "z = 1.0 beats break-even",
}
PROFILE_NOTES = {
    name: f"{rule}; searches price caps {', '.join(f'{cap:.2f}' for cap in PROFILE_CAPS[name])}."
    for name, rule in _PROFILE_RULES.items()
}
PROFILE_VERDICT_NOTE = "The verdict checks are the same for every profile."


def verdict_banner(verdict_: dict) -> tuple[str, str]:
    """(level, text) for a verdict: level is success, warning or error."""
    status = verdict_["status"]
    if status == "tradeable":
        return (
            "success",
            "Tradeable candidate: passed walk-forward, baselines, +1¢, fold and holdout checks.",
        )
    if status == "pre_holdout_pass":
        return "warning", "Passed pre-holdout checks — reveal the holdout to confirm."
    return "error", "No proven edge: " + "; ".join(verdict_["failed"])


def write_finder_markdown(run_dir: Path, report: dict) -> Path:
    """Write run_dir/report.md from the report dict and return its path."""
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / "report.md"
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(_finder_markdown(report), encoding="utf-8", newline="\n")
    _replace(temp, path)
    return path


def _finder_markdown(report: dict) -> str:
    level, text = verdict_banner(report["verdict"])
    profile = report.get("profile") or report["spec"].get("profile", "balanced")
    wf = report["walk_forward"]
    sections = [
        ["# Strategy finder report", ""],
        ["## Verdict", "", f"**{text}**", "", f"Status: `{report['verdict']['status']}` ({level})"],
        [
            "## Profile",
            "",
            f"`{profile}`. {PROFILE_NOTES.get(profile, '')} {PROFILE_VERDICT_NOTE}",
        ],
        [
            "## Walk-forward",
            "",
            *_table(["metric", "value"], _summary_rows(wf["summary"], wf.get("stability"))),
        ],
        ["## Picks", "", *_table(["fold (UTC)", "pick"], _pick_rows(wf["picks"]))],
        [
            f"## Leaderboard (top {LEADERBOARD_SIZE})",
            "",
            *_table(
                ["#", "candidate", "n", "win rate", "edge", "pnl", "score", "p_holm", "folds +"],
                _leaderboard_rows(report["leaderboard"], profile),
            ),
        ],
        [
            "## Baselines",
            "",
            "Pre-holdout on the unfiltered bets; out-of-sample on each pick's own filter.",
            "",
            *_table(
                ["baseline", "pre n", "pre edge", "pre pnl", "oos n", "oos edge", "oos pnl"],
                _baseline_rows(report["baselines"]),
            ),
        ],
        ["## Holdout", "", *_holdout_lines(report.get("holdout"))],
    ]
    return "\n".join("\n".join(lines) + "\n" for lines in sections)


def _summary_rows(summary_: dict, stability) -> list[list[str]]:
    rows = [
        ["bets", _fmt(summary_.get("n"), "int")],
        ["win rate", _fmt(summary_.get("win_rate"), "pct")],
        ["break-even", _fmt(summary_.get("break_even"), "pct")],
        ["edge", _fmt(summary_.get("edge"), "pct")],
        ["pnl", _fmt(summary_.get("pnl"), "money")],
        ["roi", _fmt(summary_.get("roi"), "pct")],
        ["p_boot", _fmt(summary_.get("p_boot"), "p")],
        ["pick stability", _fmt(stability, "pct")],
    ]
    return rows


def _pick_rows(picks) -> list[list[str]]:
    return [
        [f"{_day(lo)} to {_day(hi)}", description or "no pick"] for lo, hi, _, description in picks
    ]


def _leaderboard_rows(rows, profile: str) -> list[list[str]]:
    return [
        [
            str(rank),
            row["description"],
            _fmt(row["n"], "int"),
            _fmt(row["win_rate"], "pct"),
            _fmt(row["edge"], "pct"),
            _fmt(row["pnl"], "money"),
            _fmt(row["score"], "money" if profile == "aggressive" else "pct"),
            _fmt(row["p_holm"], "p"),
            f"{row['folds_positive']}/{row['folds_total']}",
        ]
        for rank, row in enumerate(rows[:LEADERBOARD_SIZE], start=1)
    ]


def _baseline_rows(baselines) -> list[list[str]]:
    return [
        [
            row["description"],
            _fmt(row["pre"]["n"], "int"),
            _fmt(row["pre"]["edge"], "pct"),
            _fmt(row["pre"]["pnl"], "money"),
            _fmt(row["oos"]["n"], "int"),
            _fmt(row["oos"]["edge"], "pct"),
            _fmt(row["oos"]["pnl"], "money"),
        ]
        for row in baselines
    ]


def _holdout_lines(holdout: dict | None) -> list[str]:
    if holdout is None:
        return ["Not revealed yet."]
    keys = ("n", "win_rate", "break_even", "edge", "pnl", "roi", "p_boot")
    kinds = {"n": "int", "pnl": "money", "p_boot": "p"}
    return _table(
        ["metric", "value"], [[k, _fmt(holdout.get(k), kinds.get(k, "pct"))] for k in keys]
    )


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    if not rows:
        return ["none"]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows]
    return lines


def _cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def _fmt(value, kind: str = "text") -> str:
    """kind: int, money (2 decimals), pct (a rate as a percent) or p (3 decimals)."""
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return "n/a"
    if kind == "int":
        return f"{int(value):,}"
    if kind == "money":
        return f"{value:,.2f}"
    if kind == "pct":
        return f"{value * 100:.2f}%"
    if kind == "p":
        return f"{value:.3f}"
    return str(value)


def _day(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
