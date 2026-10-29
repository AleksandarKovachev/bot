import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from po3bt.settings import BacktestSettings, settings_from_dict

STRATEGIES_ENV = "PO3BT_STRATEGIES"
REPO_DIR = Path(__file__).resolve().parents[2]  # src/po3bt/presets.py is in the repository
PRESET_EXCLUDED = ("asset", "duration", "start_ts", "end_ts", "holdout_frac")
SOURCES = ("builtin", "user", "finder")
REPLACE_ATTEMPTS = 20
_PROBE = BacktestSettings(asset="btc", duration="5m", start_ts=0, end_ts=1)
_READ_ERRORS = (OSError, ValueError, KeyError, TypeError)


@dataclass(frozen=True)
class Preset:
    name: str
    description: str
    source: str  # builtin, user or finder
    created: str
    settings: dict  # canonical settings JSON without PRESET_EXCLUDED


def default_dir() -> Path:
    return Path(os.environ.get(STRATEGIES_ENV) or REPO_DIR / "strategies")


def preset_from_settings(
    name: str, description: str, source: str, s: BacktestSettings, created: str | None = None
) -> Preset:
    values = {
        k: v for k, v in json.loads(s.canonical_json()).items() if k not in PRESET_EXCLUDED
    }
    created = created or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return Preset(name, description, source, created, values)


def apply_preset(p: Preset, base: BacktestSettings) -> BacktestSettings:
    excluded = [key for key in PRESET_EXCLUDED if key in p.settings]
    if excluded:
        raise ValueError(f"preset {p.name!r} holds the excluded keys {excluded}")
    values = json.loads(base.canonical_json())
    values.update(p.settings)
    return settings_from_dict(values)


def list_presets(directory: Path) -> tuple[list[Preset], list[str]]:
    found, warnings = _scan(Path(directory))
    presets = sorted((p for _, p in found), key=lambda p: (p.source != "builtin", p.name))
    return presets, warnings


def save_preset(directory: Path, p: Preset) -> Path:
    directory = Path(directory)
    if p.source == "builtin":
        raise ValueError("a built-in preset cannot be saved")
    existing = _find(directory, p.name)
    if existing is not None and existing[1].source == "builtin":
        raise ValueError(f"{p.name!r} is a built-in preset and cannot be overwritten")
    slug = re.sub(r"[^a-z0-9]+", "-", p.name.lower()).strip("-")
    if not slug:
        raise ValueError(f"preset name {p.name!r} has no letters or digits")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{slug}.json"
    if path.exists():
        try:
            other = _read(path).name
        except _READ_ERRORS:
            other = "an unreadable file"
        if other != p.name:
            raise ValueError(f"{path.name} already holds preset {other!r}")
    write_preset_file(path, p)
    if existing is not None and existing[0] != path:
        existing[0].unlink()  # the same name was saved under another file name: keep one
    return path


def delete_preset(directory: Path, name: str) -> None:
    found = _find(Path(directory), name)
    if found is None:
        raise FileNotFoundError(f"no preset named {name!r}")
    if found[1].source == "builtin":
        raise ValueError(f"{name!r} is a built-in preset and cannot be deleted")
    found[0].unlink()


def write_preset_file(path: Path, p: Preset) -> None:
    # public: the shared atomic writer, used by the app and the strategy finder
    text = json.dumps(
        {
            "name": p.name,
            "description": p.description,
            "source": p.source,
            "created": p.created,
            "settings": p.settings,
        },
        indent=2,
        sort_keys=True,
    )
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(text + "\n", encoding="utf-8")
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(temp, path)
            return
        except PermissionError:  # Windows: a reader has the file open for a moment
            if attempt == REPLACE_ATTEMPTS - 1:
                temp.unlink(missing_ok=True)
                raise
            time.sleep(0.05)


def _read(path: Path) -> Preset:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("not a JSON object")
    p = Preset(
        name=raw["name"],
        description=raw.get("description", ""),
        source=raw["source"],
        created=raw.get("created", ""),
        settings=raw["settings"],
    )
    if not isinstance(p.name, str) or not p.name:
        raise ValueError("missing name")
    if not isinstance(p.description, str) or not isinstance(p.created, str):
        raise ValueError("description and created must be strings")
    if p.source not in SOURCES:
        raise ValueError(f"unknown source {p.source!r}")
    if not isinstance(p.settings, dict):
        raise ValueError("settings is not an object")
    apply_preset(p, _PROBE)
    return p


def _scan(directory: Path) -> tuple[list[tuple[Path, Preset]], list[str]]:
    """Read every file; on a duplicate name the built-in wins, else the first file by name."""
    readable: list[tuple[Path, Preset]] = []
    warnings: list[str] = []
    for path in sorted(directory.glob("*.json")):
        try:
            readable.append((path, _read(path)))
        except _READ_ERRORS as error:
            warnings.append(f"skipped preset file {path.name}: {error!r}")
    winners: dict[str, tuple[Path, Preset]] = {}
    for pair in readable:
        held = winners.get(pair[1].name)
        if held is None or (pair[1].source == "builtin" and held[1].source != "builtin"):
            winners[pair[1].name] = pair
    kept = [pair for pair in readable if winners[pair[1].name] is pair]
    for path, p in readable:
        if winners[p.name][0] != path:
            warnings.append(
                f"skipped preset file {path.name}: name {p.name!r} is already used by "
                f"{winners[p.name][0].name}"
            )
    return kept, warnings


def _find(directory: Path, name: str) -> tuple[Path, Preset] | None:
    for path, p in _scan(directory)[0]:
        if p.name == name:
            return path, p
    return None
