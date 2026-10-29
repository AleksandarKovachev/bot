import json
import math
from datetime import datetime, timedelta
from pathlib import Path

from po3bt.settings import BacktestSettings
from po3bt.stats import runlog

START = 1735914600
END = START + 86_400
DAY = 86_400
SPLIT = {"all": {"n": 10, "win_rate": 0.6}, "in_sample": {"n": 7}, "holdout": {"n": 3}}


def make(**overrides) -> BacktestSettings:
    fields = {"asset": "btc", "duration": "5m", "start_ts": START, "end_ts": END, **overrides}
    return BacktestSettings(**fields)


def read_lines(path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def reject_constant(name: str):
    raise ValueError(f"non-standard JSON constant {name}")


def append_old_format(path, settings: BacktestSettings) -> None:
    # a line as written before the configuration key existed
    entry = {"hash": settings.settings_hash(), "settings": json.loads(settings.canonical_json())}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")


def test_append_writes_one_json_line_with_hash_timestamp_settings_and_split(tmp_path):
    path = tmp_path / "runs.jsonl"
    settings = make(sessions=frozenset({"NY", "Asia"}))

    runlog.append(path, settings, SPLIT)

    [entry] = read_lines(path)
    assert set(entry) == {"hash", "config_key", "timestamp", "settings", "split"}
    assert entry["hash"] == settings.settings_hash()
    assert entry["split"] == SPLIT
    assert entry["settings"] == json.loads(settings.canonical_json())
    assert entry["settings"]["sessions"] == ["Asia", "NY"]
    assert entry["settings"]["asset"] == "btc"


def test_config_key_ignores_the_range_and_the_holdout_but_not_the_rest(tmp_path):
    path = tmp_path / "runs.jsonl"
    runlog.append(path, make(), SPLIT)
    runlog.append(path, make(start_ts=START + DAY, end_ts=END + 7 * DAY, holdout_frac=0.5), SPLIT)
    runlog.append(path, make(stake=20.0), SPLIT)

    first, moved, other = read_lines(path)

    assert first["config_key"] == moved["config_key"] != other["config_key"]
    assert first["hash"] != moved["hash"]


def test_append_stamps_the_time_in_utc_iso_8601(tmp_path):
    path = tmp_path / "runs.jsonl"

    runlog.append(path, make(), SPLIT)

    stamp = datetime.fromisoformat(read_lines(path)[0]["timestamp"])
    assert stamp.utcoffset() == timedelta(0)
    assert abs(datetime.now(stamp.tzinfo) - stamp) < timedelta(minutes=1)


def test_append_adds_a_line_per_call_and_keeps_earlier_lines(tmp_path):
    path = tmp_path / "runs.jsonl"

    runlog.append(path, make(), SPLIT)
    runlog.append(path, make(stake=20.0), SPLIT)

    assert path.read_text(encoding="utf-8").endswith("\n")
    assert [line["settings"]["stake"] for line in read_lines(path)] == [10.0, 20.0]


def test_append_creates_missing_parent_directories(tmp_path):
    path = tmp_path / "a" / "b" / "runs.jsonl"

    runlog.append(path, make(), SPLIT)

    assert len(read_lines(path)) == 1


def test_nan_is_written_as_null(tmp_path):
    path = tmp_path / "runs.jsonl"
    split = {"all": {"win_rate": math.nan, "n": 0}, "holdout": {"p_value": [math.nan, 0.5]}}

    runlog.append(path, make(), split)

    text = path.read_text(encoding="utf-8")
    assert "NaN" not in text
    entry = json.loads(text, parse_constant=reject_constant)
    assert entry["split"] == {"all": {"win_rate": None, "n": 0}, "holdout": {"p_value": [None, 0.5]}}


def test_count_tried_counts_distinct_settings_not_runs(tmp_path):
    path = tmp_path / "runs.jsonl"
    runlog.append(path, make(), SPLIT)
    runlog.append(path, make(), SPLIT)
    runlog.append(path, make(stake=20.0), SPLIT)

    assert runlog.count_tried(path, "btc", "5m", START, END) == 2


def test_count_tried_counts_the_same_market_and_a_moved_range_as_one_configuration(tmp_path):
    path = tmp_path / "runs.jsonl"
    runlog.append(path, make(), SPLIT)
    runlog.append(path, make(asset="eth"), SPLIT)
    runlog.append(path, make(duration="15m"), SPLIT)
    runlog.append(path, make(start_ts=START + 60), SPLIT)
    runlog.append(path, make(end_ts=END + 60), SPLIT)

    assert runlog.count_tried(path, "btc", "5m", START, END) == 1
    assert runlog.count_tried(path, "eth", "5m", START, END) == 1
    assert runlog.count_tried(path, "btc", "15m", START, END) == 1
    assert runlog.count_tried(path, "sol", "5m", START, END) == 0


def test_count_tried_counts_configurations_on_overlapping_ranges_only(tmp_path):
    path = tmp_path / "runs.jsonl"
    runlog.append(path, make(stake=11.0, start_ts=END, end_ts=END + DAY), SPLIT)  # right after
    runlog.append(path, make(stake=12.0, start_ts=START - DAY, end_ts=START), SPLIT)  # right before
    runlog.append(path, make(stake=13.0, start_ts=START - DAY, end_ts=START + 1), SPLIT)
    runlog.append(path, make(stake=14.0, start_ts=END - 1, end_ts=END + DAY), SPLIT)
    runlog.append(path, make(stake=15.0, start_ts=START + 100, end_ts=END - 100), SPLIT)
    runlog.append(path, make(stake=16.0, start_ts=START - DAY, end_ts=END + DAY), SPLIT)

    assert runlog.count_tried(path, "btc", "5m", START, END) == 4


def test_count_tried_follows_a_range_that_moves_by_a_day(tmp_path):
    path = tmp_path / "runs.jsonl"
    for day, stake in enumerate((10.0, 20.0, 30.0)):
        start = START + day * DAY
        runlog.append(path, make(stake=stake, start_ts=start, end_ts=start + 7 * DAY), SPLIT)

    assert runlog.count_tried(path, "btc", "5m", START + 2 * DAY, START + 9 * DAY) == 3


def test_count_tried_does_not_count_another_holdout_as_a_new_configuration(tmp_path):
    path = tmp_path / "runs.jsonl"
    runlog.append(path, make(holdout_frac=0.3), SPLIT)
    runlog.append(path, make(holdout_frac=0.5), SPLIT)

    assert runlog.count_tried(path, "btc", "5m", START, END) == 1


def test_count_tried_derives_the_key_of_lines_without_one_from_their_settings(tmp_path):
    path = tmp_path / "runs.jsonl"
    path.touch()
    append_old_format(path, make(holdout_frac=0.5))
    runlog.append(path, make(), SPLIT)
    assert runlog.count_tried(path, "btc", "5m", START, END) == 1

    append_old_format(path, make(stake=20.0, start_ts=START + 60))

    assert runlog.count_tried(path, "btc", "5m", START, END) == 2


def test_count_tried_is_zero_for_a_missing_file(tmp_path):
    assert runlog.count_tried(tmp_path / "nope" / "runs.jsonl", "btc", "5m", START, END) == 0


def test_count_tried_ignores_blank_and_corrupt_lines(tmp_path):
    path = tmp_path / "runs.jsonl"
    runlog.append(path, make(), SPLIT)
    settings = json.loads(make(stake=30.0).canonical_json())
    odd_key = {"hash": "abc", "config_key": ["x"], "settings": settings}  # key derived instead
    with path.open("a", encoding="utf-8") as handle:
        handle.write("\n")
        handle.write("{not json\n")
        handle.write('{"hash": "abc", "settings": {"asset": "btc", "dur\n')  # truncated write
        handle.write("[1, 2, 3]\n")
        handle.write('{"hash": "abc"}\n')
        handle.write('{"settings": {"asset": "btc"}}\n')
        handle.write('{"hash": "abc", "settings": {"asset": "btc", "duration": "5m"}}\n')
        handle.write(
            '{"hash": "abc", "settings": {"asset": "btc", "duration": "5m", "start_ts": "x", '
            '"end_ts": null}}\n'
        )
        handle.write(json.dumps(odd_key) + "\n")
    runlog.append(path, make(stake=20.0), SPLIT)

    assert runlog.count_tried(path, "btc", "5m", START, END) == 3


def test_default_path_is_the_env_variable_when_set(monkeypatch, tmp_path):
    monkeypatch.setenv("PO3BT_RUNLOG", str(tmp_path / "elsewhere.jsonl"))

    assert runlog.default_path() == tmp_path / "elsewhere.jsonl"


def test_default_path_is_runs_in_the_repository_outside_the_data_cache(monkeypatch):
    monkeypatch.delenv("PO3BT_RUNLOG", raising=False)

    path = runlog.default_path()

    repo = Path(__file__).resolve().parents[2]
    assert path == repo / "runs" / "runs.jsonl"
    assert (repo / "pyproject.toml").exists()


def test_append_stores_the_report_path_when_given(tmp_path):
    path = tmp_path / "runs.jsonl"

    runlog.append(path, make(), SPLIT, report_path="C:/my reports/a.md")
    runlog.append(path, make(), SPLIT)

    first, second = read_lines(path)
    assert first["report"] == "C:/my reports/a.md"
    assert "report" not in second
