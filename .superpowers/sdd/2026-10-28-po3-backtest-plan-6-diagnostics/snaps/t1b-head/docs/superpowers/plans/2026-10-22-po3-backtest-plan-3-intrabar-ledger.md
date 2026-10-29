# SDD ledger — plan: docs/superpowers/plans/2026-10-22-po3-backtest-plan-3-intrabar.md
Spec: docs/superpowers/specs/2026-10-21-polymarket-candle-backtest-design.md (reachable). Runs in parallel with plan 2 (sibling workspace 2026-10-22-po3-backtest-plan-2-smt).
Setup:
- No worktree/branch/commit (owner rule). Review packages = snaptool.py snapshots, diff limited to the task's Files paths (both plans share one working tree).
- uv: export PATH="/c/Users/aleksandarnikolaev/AppData/Roaming/Python/Python39/Scripts:$PATH". Python: /c/Users/aleksandarnikolaev/AppData/Roaming/uv/python/cpython-3.12-windows-x86_64-none/python.exe
- Baseline: 630 tests green (end of plan 1).
Pre-flight scan (plan 3):
| Pair / task | Produces → consumes | Found |
|---|---|---|
| T1→T2 | MinuteArrays, PartialBar, forming_bar | consistent |
| T1→T3 | combine_dirs | consistent |
| T2→T3 | IntrabarSource, TfReading, MidReactionIntrabar | consistent |
| T3→T4 | mode, max_minute, max_minute_for, bet cols decision_ts/minute/entry_age_s | consistent |
| T3 self | uses Plan 1 private `_points_by_slug` | fixed in plan text |
| T5 ← P2 T2/T4/T6/T7 | SmtEngine.step/peek, smt_dir, settings signal/smt*, ValueError + UI block to remove | consistent with plan 2 interfaces |
| T1 vs P2-T5 | combine.py refactor must keep decide_arrays signature | Ruling (see plan 2 ledger): P2-T5 waits for T1 |
| T3/T4 before P2-T6/T7 | cross-plan order | enforced by controller |
- Task 1: implementer dispatched (sonnet) — base snapshot t1-base
- Task 1: implementer DONE (82 new; full 765). Concerns minor: combine_dirs equivalence test partly circular (existing decide tests are the guard). Review dispatched (sonnet) on review-t1.diff
- Task 1: review (sonnet) ✅ Approved, 0 Critical/Important.
- Task 1: minor (deferred): test_combine.py:390 pytest.raises(match="n") nearly vacuous — use "n must be at least 1"
- Task 1: minor (deferred): combine_dirs↔decide_arrays parity test partly self-referential; atleast only n=2; no validation-order test for bad rule + bad tf
- Task 1: minor (deferred): forming_bar does not validate tf_secs / sorted ts (caller contract, undocumented)
- Task 1: minor (deferred): no test for a partial bar when data ends mid-bar (n_minutes low, no staleness flag)
- Task 1: minor (deferred): frozen dataclass MinuteArrays has array __eq__/__hash__ traps (eq=False would avoid)
- Task 1: complete (snapshots t1-base..t1-head, review clean)
- Task 2: implementer dispatched (sonnet) — base snapshot t2-base (may add a private grid helper to mid_reaction.py)
- Task 2: implementer DONE (12 new; full 777). Added public mid_reaction_on_prior_grid in mid_reaction.py (series calls it). Concern 'single-use per sweep' is moot: decision times increase across windows, so one source per TF per run works. Review dispatched (sonnet)
- Task 2: review (sonnet) ✅ Approved, 0 Critical/Important.
- Task 2: minor (deferred): test_source_satisfies_the_intrabar_protocol only asserts .tf (Protocol not runtime_checkable) — name over-promises
- Task 2: minor (deferred): mid_reaction docstring still says "Judge one closed bar" though now used on forming bars too
- Task 2: minor (deferred): no source-level truncation (no-lookahead) test at this layer — Task 3's lookahead tests cover the end-to-end path
- Task 2: complete (snapshots t2-base..t2-head, review clean)
- Task 3 [shared]: SHARED LOCK taken (no other [shared] task running). implementer dispatched (opus) — base snapshot t3-base
- Task 3: Ruling: plan named tests/sim/test_intrabar.py, which clashes by basename with tests/signals/test_intrabar.py (no __init__.py, default import mode) → renamed to tests/sim/test_intrabar_mode.py (messaged the T3 implementer) — cost if wrong: none
- Task 3: implementer DONE — full 889 passed; mode-1 before/after capture identical (9 scenarios); mutation checks 2/2; mode 2 timing 6.3 s for 180d 5m tfs 1m+5m N=2 (budget 120 s). Concerns: settings_hash changes (run-log keys reset once — accepted, expected); _load_candles rounds end_ts up to the window grid (aligned UI ranges unchanged); entry_price error text changed; duplicate start_ts would raise (unique slugs prevent).
- Task 3: review dispatched (opus) on review-t3.diff
- Task 3: review (opus) ❌ Needs fixes — production path clean (order, aggregation, clamp, entry_quote, columns, _load_candles rounding argued harmless); 1 Important: lookahead/prefix tests only guard 1m (a forming-bar leak on >1m survives — only hard-coded minute-2 expectations catch it).
- Task 3: minor (deferred): entry_price error text changed "side must be" → "direction must be"
- Task 3: minor (deferred): mode 1 with unaligned end_ts not pinned by a test (argued harmless)
- Task 3: minor (deferred): _Decision built positionally (keywords would read better)
- Task 3: note: _Decision hard-codes signal A kind/mid — Plan 2 T6 / Plan 3 T5 will widen it
- Task 3: fix round 1 dispatched (resume implementer): I1 + folded Minors 1 (entry_quote age truncation before stale check), 3 (largest-TF test ordering), 4 (partial-gap e2e + count partition on random walk)
- Task 3: fix round 1 implementer DONE — 918 full; leak mutant now kills 28 tests (was 6); Minor 1/3/4 done. Scoped re-review dispatched (sonnet) on review-t3-fix1.diff
- Task 3: fix round 1/5 (4 addressed, 0 open — I1 lookahead strength, entry_quote raw-age check, largest-TF ordering, partial-gap e2e + partitions; snapshots t3-head..t3-fix1). Re-reviewer reproduced the mutant: 28 failed.
- Task 3: minor (deferred): chosen_bets(bets, tfs[-1]) assumes ascending tfs order in parametrizations; mid compared with default float tolerance
- Task 3: complete (snapshots t3-base..t3-fix1, review clean after 1 fix round). SHARED LOCK released.
- Task 4 [shared]: SHARED LOCK taken. implementer dispatched (sonnet) — base snapshot t4-base
- Task 4: implementer DONE — focused 104, full 949+1 skipped (ignoring plan 2's in-progress test_smt_signal.py); headless start served 200, no process left (controller verified). Extras: grid_at(forming=...) so intrabar drill-down draws the grid of the bar before the forming one; approximate-notice in both modes. Review dispatched (sonnet)
- Task 4: review (sonnet) ✅ Approved, 0 Critical/Important. grid_at(forming=...) judged correct for both modes.
- Task 4: minor (deferred): no app test drives the "Last decision minute (N)" input into a run (mutation ignoring the widget value would pass)
- Task 4: minor (deferred): default_max_minute builds a throwaway BacktestSettings; window-minutes math repeated in ui_model._max_minute and sim.intrabar.max_minute_for
- Task 4: minor (deferred): unrequested "window start" dotted line for intrabar drill-down (harmless, tested)
- Task 4: minor (deferred): drill-down caption "Fewer than two closed {tf} bars" stale for intrabar; forming-bar shade spans past the decision
- Task 4: complete (snapshots t4-base..t4-head, review clean). SHARED LOCK released.
- Task 5: waiting for Plan 2 Task 7 (cross-plan order)
- Task 5 [shared]: unblocked (plan 2 Task 7 complete). SHARED LOCK taken. implementer dispatched (opus) — base snapshot t5-base. Carried in: overlap key gains direction + tests pinning tf and cycle parts (plan 2 T6 minors); page_config title; README mentions intrabar for all signals.
- Task 5: implementer stalled at the end (stream watchdog, 600 s no progress) without writing a report; no leftover processes; resumed same agent to verify + run suite + write report
- Task 5: implementer resume died on an expired AWS token (403). Controller verified: 11 files changed, full suite 1297 passed + 1 skipped (165 s), no processes. Controller wrote a stub task-5-report.md stating there is no implementer evidence. Review dispatched (opus) on review-t5.diff
- Controller real-data smoke (./data, BTC 2026-10-14..21, defaults, tfs = smt_tfs = duration): all 6 signal×mode combos run on 5m and 1h without error. First SMT run 48.7 s (downloads 15-day correlate warm-up), later runs ≤2 s. 5m SMT after-close: conflict 1282/2016 windows, overlap 604/683 bets (default 8 cycles, state forming). 5m confluence after-close: 144 bets, wr in 0.629 / holdout 0.673 (overlap 109) — reported, not judged.
- Task 5: review (opus) ✅ Approved, 0 Critical/Important. Reviewer ran the missing evidence: focused 134+59 passed; mutants corr-leak / chart-leak / fallback / step-not-peek all killed; timing 30 days 5m intrabar SMT 12.3 s (8 cycles), 3.5 s (30M only); engine.step called once per bar per TF.
- Task 5: minor (deferred): _step_until builds full SmtStep per bar but keeps only the last (~30% of intrabar SMT time)
- Task 5: minor (deferred): parity test only forming/on_chart (step_not_peek survives forming — add "new"); correlate fallback guarded by one test; prefix test structurally misses correlate leak (perturbation test catches); IntrabarDecision carries confluence-only fields
- Task 5: complete (snapshots t5-base..t5-head, review clean). SHARED LOCK released. ALL 5 TASKS COMPLETE.
- FINAL: combined whole-branch review of plans 2+3 (shared working tree) dispatched (opus) on plan 2 workspace review-final.diff (t1-base..final-head)
- PLAN 3 COMPLETE (final review combined with plan 2 — see plan 2 ledger).
