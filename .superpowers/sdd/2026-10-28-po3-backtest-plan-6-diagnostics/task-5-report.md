# Task 5a report: run reports
Status: DONE.
Files: src/po3bt/stats/run_report.py (new), src/po3bt/stats/runlog.py (report_path), tests/stats/test_run_report.py (new), tests/stats/test_runlog.py.
Tests: new+runlog 24 passed; full suite 1535 passed, 3 skipped, 1 failed (known test_ui_model form_options).
Notes: ruff is not installed, so no lint was run. Test imports make_bets via `from test_metrics import` (rootdir prepend mode, no packages). The Settings section adds an explicit UTC range line and the hash although describe_settings already shows the range. BacktestResult has no coverage note, so none is rendered. Breakdowns with a missing column print "none".
