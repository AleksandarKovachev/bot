# Task 8a report

Status: DONE (8a only).

Files: new src/po3bt/signals/baseline.py, tests/signals/test_baseline.py. Modified src/po3bt/settings.py
(SIGNALS + "baseline", BASELINES, baseline/baseline_n after fill fields, validation incl. baseline+intrabar),
src/po3bt/sim/backtest.py (_baseline_after_close registered in _AFTER_CLOSE_SIGNALS; warm-up =
baseline_n windows for baseline; min_corr check now `signal in _SMT_SIGNALS`, same behaviour for existing signals),
tests/test_settings.py (signal message updated, hash, validation), tests/sim/test_backtest.py (baseline up bets,
count invariant, no_data).

Mapping: none -> no_signal, no_data -> no_data via existing NOT_A_SIGNAL. Bet tfs = "baseline:<kind>" (decision fired
list), kind None, mid NaN, no SMT.

Tests: full suite 759 passed (149s). No presets.py/settings_from_dict present. test_ui_model unaffected in this run.
Concerns: none; the invariant test with synthetic cache covers up/down; momentum/mean_reversion/drift covered in
unit tests and a no_data backtest test.
