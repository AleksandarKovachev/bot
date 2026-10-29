### Task 10: Strategy presets

**Files:**
- Create: `src/po3bt/presets.py` and `strategies/` with 8 built-in files: `baseline-up.json`,
  `baseline-down.json`, `baseline-momentum.json`, `baseline-mean-reversion.json`,
  `baseline-drift.json`, `mid-reaction-default.json`, `smt-default.json` and
  `confluence-default.json`
- Modify: `src/po3bt/settings.py` (`settings_from_dict`), `src/po3bt/ui_model.py`
  (`form_from_settings`), `app/streamlit_app.py`
- Test: `tests/test_presets.py` (create), `tests/test_settings.py`, `tests/test_ui_model.py`,
  `tests/test_app.py`

**Interfaces:**
- Produces:
  - **`settings.settings_from_dict(d: dict) -> BacktestSettings`:** the inverse of
    `json.loads(canonical_json())`.
    - It rebuilds `MidReactionCfg` and `SmtCfg`, and turns frozensets and tuples back from lists.
    - Unknown keys raise `ValueError`. Missing keys take the defaults.
  - **`presets.STRATEGIES_ENV = "PO3BT_STRATEGIES"`;** `presets.default_dir() -> Path` (env, else
    `<repo>/strategies`).
  - **`presets.PRESET_EXCLUDED = ("asset", "duration", "start_ts", "end_ts", "holdout_frac")`.**
  - **`presets.Preset`:** frozen, with `name: str`, `description: str`, `source: str`
    (`builtin`, `user`, `finder`), `created: str` and `settings: dict` (canonical settings
    JSON without `PRESET_EXCLUDED`).
  - **`presets.preset_from_settings(name: str, description: str, source: str, s: BacktestSettings) -> Preset`.**
  - **`presets.apply_preset(p: Preset, base: BacktestSettings) -> BacktestSettings`:**
    `base` supplies the excluded fields.
  - **`presets.list_presets(directory: Path) -> tuple[list[Preset], list[str]]`:**
    - It returns the presets (built-in first, then by name) and a warning per unreadable or
      invalid file.
    - A file is invalid when `apply_preset` on a default base raises.
  - **`presets.save_preset(directory: Path, p: Preset) -> Path`:**
    - The file name is the name lowercased, with every non-alphanumeric run replaced by `-`,
      plus `.json`.
    - Overwriting a built-in raises `ValueError`.
  - **`presets.delete_preset(directory: Path, name: str) -> None`:** a built-in raises
    `ValueError`.
  - **`ui_model.form_from_settings(s: BacktestSettings, base_form: dict) -> dict`:**
    - Every form key comes from `s`, except `asset`, `duration`, `start_date`, `end_date` and
      `holdout_pct`, which come from `base_form`.
    - Settings the form cannot hold raise `ValueError`.
  - **The app sidebar**, at the top:
    - `st.selectbox("Strategy", ["Custom", *names], key="preset")`. Choosing a preset writes the
      sidebar's widget keys from `form_from_settings`, then reruns.
    - An expander "Save as preset…" with a name, a description and Save (source `user`).
    - "Delete preset" for the selected non-built-in.
    - `list_presets` warnings shown as `st.warning`.

- [ ] **Step 1: Write the failing tests:**
  - `settings_from_dict(json.loads(s.canonical_json())) == s` for the fixture settings, a
    baseline, an SMT and an intrabar settings;
  - for every built-in file,
    `settings_from_form(form_from_settings(apply_preset(p, base), form)) == apply_preset(p, base)`;
  - save, list, delete;
  - a built-in refuses overwrite and delete;
  - a corrupt JSON and a file with an unknown settings key are skipped with warnings;
  - in the app, picking "Baseline: Always Up" sets the signal widget to Baseline, Run bets Up,
    and Save creates the file in `PO3BT_STRATEGIES` (a tmp dir).
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement** and write the 8 built-in files. Their settings come from
  `preset_from_settings` on the defaults with the signal (and baseline kind) set.
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

