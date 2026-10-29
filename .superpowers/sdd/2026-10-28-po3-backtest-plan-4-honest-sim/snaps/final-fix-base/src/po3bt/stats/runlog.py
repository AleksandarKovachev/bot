"""Append-only JSONL log of backtest runs, so the UI can show how many configurations were tried."""

import hashlib
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from po3bt.settings import BacktestSettings

RUNLOG_ENV = "PO3BT_RUNLOG"
REPO_DIR = Path(__file__).resolve().parents[3]  # src/po3bt/stats/runlog.py is in the repository
NOT_CONFIGURATION = ("start_ts", "end_ts", "holdout_frac")


def default_path() -> Path:
    return Path(os.environ.get(RUNLOG_ENV) or REPO_DIR / "runs" / "runs.jsonl")


def append(
    path: Path, settings: BacktestSettings, split: dict, report_path: str | None = None
) -> None:
    """Add one line with the settings hash, the configuration key, a UTC timestamp, the settings
    and the split summary.

    The configuration key hashes the settings without the range and the holdout fraction.
    A report_path, when given, is stored as "report".
    NaN and infinite numbers are written as null because JSON has no spelling for them.
    """
    stored = json.loads(settings.canonical_json())
    entry = {
        "hash": settings.settings_hash(),
        "config_key": _config_key(stored),
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "settings": stored,
        "split": _json_safe(split),
    }
    if report_path is not None:
        entry["report"] = report_path
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(entry, allow_nan=False) + "\n")


def count_tried(path: Path, asset: str, duration: str, start_ts: int, end_ts: int) -> int:
    """Distinct configurations logged for this asset and duration on a range that overlaps
    [start_ts, end_ts).

    A configuration is the settings without the range and the holdout fraction, so moving the
    range or the holdout does not make a new one. Lines without a configuration key, from an
    older version, derive it from their settings. A missing file counts as 0; blank, corrupt or
    malformed lines are skipped.
    """
    if not path.exists():
        return 0
    keys = set()
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            entry = _parse(line)
            if entry is None:
                continue
            settings = entry["settings"]
            if (settings.get("asset"), settings.get("duration")) != (asset, duration):
                continue
            if not _overlaps(settings, start_ts, end_ts):
                continue
            key = entry.get("config_key")
            keys.add(key if isinstance(key, str) else _config_key(settings))
    return len(keys)


def _config_key(settings: dict) -> str:
    kept = {name: value for name, value in settings.items() if name not in NOT_CONFIGURATION}
    text = json.dumps(kept, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _overlaps(settings: dict, start_ts: int, end_ts: int) -> bool:
    start, end = settings.get("start_ts"), settings.get("end_ts")
    if not isinstance(start, int) or not isinstance(end, int):
        return False
    return start < end_ts and start_ts < end


def _parse(line: str) -> dict | None:
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    if not isinstance(entry, dict) or "hash" not in entry:
        return None
    if not isinstance(entry.get("settings"), dict):
        return None
    return entry


def _json_safe(value: object) -> object:
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value
