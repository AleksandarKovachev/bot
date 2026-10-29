# Task 8b (UI) + coverage follow-ups report

Status: DONE (UI parts). Files: src/po3bt/ui_model.py, app/streamlit_app.py, tests/test_ui_model.py, tests/test_app.py (CRLF kept).

## Task 8b
- ui_model: SIGNAL_LABELS["baseline"], BASELINE_LABELS (verbatim), BASELINES_WITH_N, form keys baseline/baseline_n in default_form and settings_from_form.
- settings_from_form: baseline forces mode after_close (max_minute None); baseline kind/n kept only for signal baseline, n only for momentum/mean_reversion (else 1), so equal choices hash equally; SMT-cycle requirement now only for smt/confluence.
- describe_settings: "signal: Baseline | Baseline: Momentum (n=2)"; "Baseline: Always Up" (no n); no mid/SMT parts for baseline.
- App: Signal radio now renders before Decision (so the mode radio is replaced by a caption for baseline; intrabar cannot be chosen). baseline_controls: kind selectbox "Baseline", number input "n (look-back, market windows)" for momentum/mean_reversion; mid/SMT/confluence controls hidden.
- Tests: kind/n mapping, form round-trip (there is no settings->form function, so the test feeds the settings' values back through settings_from_form and compares), forced after_close, other signals ignore baseline fields, validation errors, describe_settings, app test (kind shown, n only for momentum/mean reversion, A/B and SMT expander and K hidden), app test (no Decision mode radio / minute input for baseline).
- test_form_options_are_exactly_what_the_engine_accepts green (also checks BASELINE_LABELS == settings.BASELINES).

## Follow-ups
a. ui_model.partial_data_banner(share) and ui_model.coverage_view(months); app uses them (COVERAGE_MIN import dropped from app). Unit tests added.
b. Import order fixed (po3bt.data.coverage before polymarket in the app; coverage_block_message/coverage_view alphabetical in tests).
c. New test_app_runs_a_fully_stored_range_without_the_partial_data_box (all 288 windows stored, allow_partial unticked, runs, no errors, last_run set, one run log line). Blocked test now asserts "last_run" not in session state and no run log file.

## Tests
tests/test_ui_model.py + tests/test_app.py: 221 passed. Full suite: 1624 passed, 8 failed, 1 skipped; all 8 failures are in tests/sim/test_intrabar_mode.py (engine side, not touched by me).
