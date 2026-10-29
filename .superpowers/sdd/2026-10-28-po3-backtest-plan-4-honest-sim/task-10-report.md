# Task 10a report

Status: DONE (part 10a only).

Files:
- src/po3bt/settings.py: settings_from_dict (rejects unknown top-level and nested mid/smt keys, rebuilds frozensets/tuples, missing keys default).
- src/po3bt/presets.py: all brief names, plus public write_preset_file (atomic temp + os.replace with retry, as in jobs.py).
- strategies/*.json: 8 built-ins, generated with preset_from_settings (source builtin, created 2026-10-28T00:00:00Z) by a one-off script, now deleted.
- tests/test_settings.py (+8 cases), tests/test_presets.py (new).

Decisions:
- list_presets and delete look up by the name inside the file, not the file name.
- save_preset refuses source "builtin" and refuses overwriting an existing built-in of the same name.
- delete of an unknown name raises FileNotFoundError.
- apply_preset raises ValueError if the preset holds an excluded key.
- Files with invalid source or missing name or settings are skipped with a warning.

Tests: tests/test_presets.py + tests/test_settings.py: 96 passed. Full suite: 1624 passed, 8 failed, 1 skipped; all 8 failures were in tests/sim/test_intrabar_mode.py (another implementer's area, mid-edit). A re-run of that file passed afterwards.

## Fix round 1

- save_preset: if the slug file exists and holds a different name (or is unreadable) it raises ValueError "<file> already holds preset <other>"; re-saving the same name still works. Tests: "My test" vs "my-test", "Baseline Up" vs built-in, re-save, unreadable slug file.
- Duplicate names: new _scan used by list_presets and _find; built-in wins, else first file by name; others skipped with a warning. Tests added.
- _read type-checks description, created, source, settings; tests for excluded key, bad source, missing/non-dict settings, bad description/created.
- write_preset_file stays public, with a comment saying why.
- tests/test_settings.py: trades-fill round trip, unknown nested mid key, validation through settings_from_dict, imports moved to the top.
- Tests: tests/test_presets.py + tests/test_settings.py all pass.
