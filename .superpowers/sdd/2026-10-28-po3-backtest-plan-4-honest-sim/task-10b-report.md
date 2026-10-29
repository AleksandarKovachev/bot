# Task 10b report: presets in the app

Status: DONE. Full suite: 1821 passed, 1 skipped.

## Changes
- src/po3bt/ui_model.py
  - `form_from_settings(s, base_form)`. It builds every form key from `s`; asset, duration, start_date, end_date and holdout_pct come from `base_form`.
  - It raises ValueError for options and bounds the widgets cannot hold, using `_check_options` and the new constants `STAKE_MIN`, `PREMIUM_MAX`, `PRICE_CAP_RANGE` and `FORM_FROM_BASE`.
  - It also verifies by round trip: `settings_from_form(form)` must equal `s` apart from the range, market and holdout. That check catches a fill, `latency_s`, the gate fields (`trend_filter`, `vol_filter`, `min_strength`, `first_touch_only`), a hidden section's non-default value, and a non-canonical filter.
  - Fix, not asked for: `drilldown_timeframes` crashed the app after a baseline Run, because the bet's tfs text is "baseline:up". It now falls back to the largest offered timeframe. A test row was added in tests/test_ui_model.py.
- app/streamlit_app.py
  - Every sidebar widget now has an explicit key equal to its form key (asset, duration, start_date, end_date, holdout_pct included). Defaults and labels are unchanged. The bounds are the new constants.
  - Sidebar top: `preset_picker` renders the "Strategy" selectbox (key "preset") and `list_presets` warnings as `st.warning`.
    - A preset is applied only when the selection differs from `applied_preset`, so later widget edits are not overwritten.
    - `apply_preset_to_sidebar` writes the widget keys of the visible controls and drops the keys of hidden ones, so a hidden section later starts from its defaults.
    - A ValueError from `form_from_settings` becomes an `st.error` and leaves the sidebar alone.
  - An expander "Save as preset…" with a name, a description and Save (source user), and "Delete preset" for a selected non-built-in. Save errors go to `st.error`. After a save or delete a `pending_preset` is set and the app reruns.
  - `reset_if_stale`: keyed widgets keep their value when options or bounds change. Before this, a duration change reset them, so `tfs`, `smt_tfs`, `rule_n`, `smt_rule_n`, `smt_min_corr` and `max_minute` go back to the default only when the kept value no longer fits.
  - Carry-over (c): one-line comment in `clear_after_finished_syncs`.
- tests/test_app.py
  - (a) The weak baseline round-trip test is replaced by a real settings -> `form_from_settings` -> `settings_from_form` round trip per baseline kind.
  - (b) `open_app` sets `PO3BT_JOBS=<cache>/jobs` and `PO3BT_STRATEGIES=<cache>/strategies`, a copy of the repo `strategies/` folder, so tests never write into the repo.
  - New `form_from_settings` tests: all 8 built-ins, base-form precedence, filters and intrabar, 19 refusals.
  - New app tests:
    - picker contents
    - picking Baseline: Always Up sets the signal widget to Baseline
    - Run bets only Up
    - no snap-back after editing a widget
    - switching presets, and Custom
    - hidden-section defaults
    - Save writes the file into `PO3BT_STRATEGIES`
    - a saved preset can be picked again
    - save errors: built-in name, empty name, unrunnable form
    - Delete removes a user preset
    - a built-in has no Delete
    - an invalid preset file shows a warning
    - an unholdable preset shows an error
    - stale timeframe and N resets
- tests/test_ui_model.py: one new parametrize row for the baseline drill-down.

## Notes and concerns
- The weak test was in tests/test_app.py, not tests/test_ui_model.py. The new `form_from_settings` tests live next to the `settings_from_form` tests in test_app.py.
- I do not call `st.rerun()` after applying a preset. The widgets are built after the picker in the same run, so they pick up the written values at once. After a save or delete it does rerun.
- Reselecting the already selected preset after manual edits does not re-apply it. The user goes through Custom. This follows from "apply only when the selection changes".
- Streamlit logs (not in the UI) "widget tfs created with a default value but also had its value set via the Session State API" for the multiselect once its value was set through session state. It is harmless. Silencing it means dropping `default=` and seeding session_state instead.
- `max_minute` kept in range now survives a duration change. Before, it reset to the new default.
- A preset with a non-default hidden section (for example an SMT config in a mid preset) loses that section when loaded, because hidden widgets use defaults. `form_from_settings` itself raises for it.
- `form_from_settings` is strict about non-canonical settings (a sessions filter listing every value, `dr_width` set with a fixed PO3). These raise ValueError instead of being normalised.
- Not touched, as instructed: settings.py, sim/backtest.py, tests/sim, tests/test_settings.py, search/. No failures appeared in them.

## Fix round 1
- Correction: the note above that no `st.rerun()` follows applying a preset is wrong. `preset_picker` calls `st.rerun()` right after `apply_preset_to_sidebar`.
- Important (bounds): `follow_bound(key, bound)` in app/streamlit_app.py stores the bound a number input was set under as `_<key>_bound`.
  - When the bound changes, the key is dropped and the widget starts from its new default.
  - A value typed under the current bound survives reruns.
  - It covers `max_minute`, `rule_n`, `smt_rule_n` and `smt_min_corr`. It replaces the number-input `reset_if_stale` calls; those for `tfs` and `smt_tfs` stay.
  - `apply_preset_to_sidebar` stores the bounds of the preset's own form (`ui_model.widget_bounds`), so a preset's N and minute are not reset on the rerun.
  - New AppTests: untouched minute follows the duration (5m to 1h), untouched N follows the timeframe count (mid and SMT), typed values survive an unrelated rerun, and a preset keeps its N and minute.
- Minor 2: `shown_keys` and the form-key constants moved to ui_model.
  - `form_from_settings` fills hidden keys from `default_form`, so the probe refuses a non-default hidden section with a message naming the differing fields.
  - New refusal rows: mid with `min_corr=2`, mid with `confluence_k=2`, smt with non-default `tfs`, `mid` or `po3`, baseline `baseline_n` on a kind that ignores it, a hidden `baseline`, a `rule_n` without "atleast".
  - The `*_controls` functions still carry their own visibility branches. Removing that duplication would mean restructuring them.
- Minor 3: the dead `max_minute is None` branch is removed. `form_from_settings` resolves an intrabar `max_minute=None` to `default_max_minute` before the probe (new test).
- Minor 4: the Save tests assert the exact error texts ("Name the preset first." and the "The sidebar cannot run yet" prefix). Every refusal row has a `match=`.
- Tests: tests/test_ui_model.py and tests/test_app.py 297 passed; full suite 1908 passed, 1 skipped.

## Fix round 2
- Bounds: `follow_bound(key, bound, default)` now assigns the default to the existing key when the bound changed instead of popping it, so the rerun sends `set_value=True` with the new value. A first render only records the bound. Typed values under an unchanged bound are not pushed (`set_value` False).
- `smt_min_corr` is no longer bound-followed (its default does not depend on the bound; Streamlit resets out-of-range values itself). It is gone from `widget_bounds` too.
- Tests assert the outgoing proto (`set_value`, `value`) for: minute 5m to 1h, N 1 to 2 (mid and SMT), N 3 to 2 timeframes (value 2, max 2), and a typed value surviving.
- Error text: "the sidebar has no control for [...] yet" for `NO_CONTROL` fields (fill, latency_s, max_wait_s, fill_window_s, trend_filter, vol_filter, min_strength, first_touch_only); the "hides ... reads as its defaults" suffix only for fields whose widgets are in a hidden section.
- Tests: `differing()` matches whole field names (`tfs` no longer matches `smt_tfs`); added `has_no_control` and `hidden_section` matchers.
- New parametrized test `test_shown_keys_are_the_widget_keys_the_app_renders` (26 signal/mode/rule/smt_rule/baseline combos) checks `shown_keys` against the keys the app renders. `open_app` takes optional session presets.
- Tests: tests/test_ui_model.py and tests/test_app.py all pass.
