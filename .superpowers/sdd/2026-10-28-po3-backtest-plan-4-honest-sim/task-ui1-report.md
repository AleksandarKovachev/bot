# task-ui1 report (Task 9b + Task 5b UI parts)
Status: DONE. Full suite 1545 passed, 1 skipped; test_ui_model + test_app 195 passed.

Changes
- src/po3bt/ui_model.py: p (day bootstrap) tile after p-value; ("month","Month") in BREAKDOWN_TABS; coverage_block_message(share); COVERAGE_WARN_BELOW removed (uses COVERAGE_MIN).
- app/streamlit_app.py: sidebar checkbox allow_partial; coverage computed on Run; blocked -> st.error (old last_run dropped); ticked -> runs, results open with the Partial data st.error banner; "Data coverage" expander with per-month table; old low-coverage st.warning removed (Coverage caption kept); tile grid widened to 4+4 columns (8 tiles).
- tests: test_ui_model (tiles, message), test_app (run_button ticks allow_partial; strict_run_button; blocked and run-anyway tests; real_errors helper; Month tab; warning test now checks banner).
Concerns: none beyond the 4+4 tile grid change.
