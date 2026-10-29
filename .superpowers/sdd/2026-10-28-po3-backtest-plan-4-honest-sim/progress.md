# SDD ledger — plan: docs/superpowers/plans/2026-10-28-po3-backtest-plan-4-honest-sim.md
Spec: docs/superpowers/specs/2026-10-28-honest-sim-and-strategy-finder-design.md (reachable).
Setup:
- No worktree/branch/commit (owner rule). Review packages = `.superpowers/sdd/snaptool.py` snapshots (snap WS NAME / diff WS BASE HEAD OUT).
- uv: export PATH="/c/Users/aleksandarnikolaev/AppData/Roaming/Python/Python39/Scripts:$PATH"; `uv sync` done.
- Baseline: 1320 passed, 1 skipped (278 s).
Pre-flight scan (plan 4):
| Pair / task | Produces → consumes | Found |
|---|---|---|
| T1→T3 | Fill, next/last/trades_fill, settings fill/latency_s/max_wait_s/fill_window_s | consistent |
| T2→T3 | load_trades (slug,t,outcome,side,price,size), load_trade_slugs | consistent (T3 builds slug→tuples) |
| T1+T3→T4 | fixture trades=True, fill names, quote_ts | consistent |
| T3→T9 | fee_rate/fee_exponent bet columns → edge_at | consistent |
| T3/T5/T6/T8/T10/T11 | all edit tests/test_app.py | sequential; each owns its part |
| T5→T6/T11 | app main area gating vs sync/job UI | consistent |
| T8→T4 | baseline added to test_lookahead.py | listed in T8 Files |
| T1+T8→T10 | settings_from_dict covers fill + baseline fields | T10 after T8: consistent |
| T10→T11 | form_from_settings gains fill keys in T11 | consistent |
| T2+T6→T11 | sync_trades CLI + --job-file → trades job button | consistent |
| T1 self | Fill == Fill(approx) via dataclass tuple eq | works |
| T2 self | paging test: 2 calls, stop on oldest<since | consistent |
| T3 self | next_quote numbers 0.91/0.51/0.91, delays 30/10/20; trades 31/51≈0.6078 | verified against fixture |
| T5 self | fixture 4/12 windows = 33% → blocked | consistent |
| T8 self | baseline up on fixture (last_quote) → WIN, LOSS Up | consistent |
| T10 self | app test names "Baseline: Always Up" but names not pinned | Ruling below |
- Ruling: built-in preset names = "Baseline: Always Up", "Baseline: Always Down", "Baseline: Momentum", "Baseline: Mean reversion", "Baseline: Pre-start drift", "Mid reaction (default)", "SMT (default)", "Confluence (default)" — the plan's app test uses the first; cost if wrong: renaming 8 JSON files.
- Ruling: review diffs exclude .superpowers/ and runs/ (ignored) — cost if wrong: none.
- Task 1: implementer dispatched (sonnet) — base snapshot t1-base
- Task 1: implementer DONE (full 1339 passed/1 skipped). Extras: ValueError on bad direction; trades_fill skips non-positive price/size. Review dispatched (sonnet) on review-t1.diff
- Task 1: review (sonnet) ✅ Approved, 0 Critical/Important. ⚠️ last_quote_fill quote_ts = decision_ts - age: resolved by controller (entry_quote returns int(decision_ts - t), ints in → exact t).
- Task 1: minor (deferred): fees.py trades_fill window comprehension ~100 chars (line length)
- Task 1: minor (deferred): trades_fill has no stake <= 0 guard (callers pass stake > 0)
- Task 1: minor (deferred): no test for trades_fill same-second input-order tie / invalid direction / last_quote_fill None
- Task 1: complete (snapshots t1-base..t1-head, review clean)
- Task 2: implementer dispatched (sonnet) — base snapshot t2-base
- Task 2: implementer DONE_WITH_CONCERNS: full run 92 min with 1 app-test failure (load flake). Controller re-ran full suite: 1350 passed, 1 skipped in 139 s → flake dismissed. No CLI test (brief didn't ask). Review dispatched (sonnet) on review-t2.diff
- Controller: .gitignore `data/` matched src/po3bt/data and tests/data (never committed by owner!) → changed to root-anchored `/data/` and `/runs/`; tell owner to `git add src/po3bt/data tests/data`. t2-base rebuilt from t1-head + the 2026-10-22 backup's data dirs (verified identical to untouched files bars/binance/tests).
- Ruling: .gitignore anchored to repo root (/data/, /runs/) — the cache lives only at the root; cost if wrong: a stray non-root data/ folder becomes visible to git.
- Task 2: review (sonnet) ✅ Approved, 0 Critical/Important. ⚠️ exit codes = sync.main (1 on FetchError, 0 ok): verified by controller.
- Task 2: minor (deferred): no test that sync_trades calls progress / data bucket paces at max_rps_data
- Task 2: minor (deferred): sync_trades CLI main untested; read_text() without encoding (sync_trades.py)
- Task 2: minor (deferred): synced-but-not-in-markets slug counts skipped_existing (unspecified)
- Task 2: complete (snapshots t2-base..t2-head, review clean)
- Task 3: implementer dispatched (opus) — base snapshot t3-base
- Owner (2026-10-28): "run everything in parallel" + approved a Plan 6 (diagnostics, health checks, run reports, finder profiles, new signal dimensions).
- Ruling: parallel only on disjoint files: T3 (running) ∥ T6a (jobs.py + CLI --job-file + test_jobs/test_sync; NOT app/test_app) ∥ T9a (metrics.py + test_metrics only). App/UI parts of T6 and T9 become T6b/T9b after T3. Reviews use path-filtered snapshot diffs. Full-suite failures in files another running task owns are reported, not fixed — cost if wrong: transient red runs, re-run at the end.
- Task 6a: implementer dispatched (sonnet) — base snapshot t6a-base (= t2-head; only its files are diffed)
- Task 9a: implementer dispatched (sonnet) — base snapshot t9a-base (= t2-head; only its files are diffed)
- Plan 6 written (spec + plan); ledger at /c/Users/aleksandarnikolaev/IdeaProjects/bot/.superpowers/sdd/2026-10-28-po3-backtest-plan-6-diagnostics/progress.md
- Task 9a: implementer DONE (test_metrics 57 pass; other failures belong to running T6a/T3). Known: test_form_options_are_exactly_what_the_engine_accepts red until BREAKDOWN_TABS gains ("month","Month") in T9b (ui_model owned by T3 now).
- Ruling: accept that one red UI test until T9b (right after T3) — cost if wrong: one transiently red test in other implementers' full runs (told to report, not fix).
- Task 9a: review dispatched (sonnet) on review-t9a.diff
- Task 6a: implementer DONE (focused 59 pass; full 1398 pass/1 fail = the known month-tab test). Concerns: progress per pair; lock check not atomic across concurrent start_job; runs/ already ignored (/runs/). Review dispatched (sonnet) on review-t6a.diff
- Task 9a: review (sonnet) ✅ Approved, 0 Critical/Important. ⚠️ speed test: in the implementer's passing focused run (57 incl. speed); bet_result(stake, price, fee_ps, won) matches fees.py — both resolved by controller.
- Task 9a: minor (deferred): test_metrics day_bets docstring says "1 h spacing" (is 1 day); rng_won misnamed; speed test doesn't assert 250 days / exercise summary
- Task 9a: minor (deferred): edge_at loops in Python over fee_per_share/bet_result (fine now; vectorise if the finder calls it a lot)
- Task 9a: complete (snapshots t9a-base..t9a-head, review clean)
- Task 6a: review (sonnet) ❌ Needs fixes — 2 Important: (1) stop_job POSIX killpg(0) when pid 0 / PermissionError uncaught; (2) starting job (pid 0) reads stopped and doesn't hold its lock.
- Task 6a: minor (deferred): parent pid read-modify-write can clobber a very fast child's finish; stop_job overwrites a just-finished job / raises on unreadable file
- Task 6a: minor (deferred): POSIX zombie keeps lock until reaped; temp name per pid only (two threads)
- Task 6a: minor (deferred): sync CLI: no progress during Binance phase; non-FetchError leaves job running (reads stopped, no fail()); reporter write error crashes sync
- Task 6a: minor (deferred): test_jobs cosmetics (long import, inline import os, ignored wait_for result, uncleaned "other" job)
- Task 6a: fix round 1 dispatched (resume implementer) — findings 1, 2
- Task 6a: fix round 1 done (63 passed in test_jobs+test_sync). Re-review dispatched (sonnet) on review-t6a-fix1.diff
- Task 3: implementer DONE_WITH_CONCERNS (tests/sim 377, test_ui_model 79, test_app 112; full 1398/1 fail = known month-tab). Concerns: OUTCOME_LABELS lacks no_fill/no_trades rows; approximation note now dead under next_quote; README stale; walk_settings/auto-po3 tests pinned to last_quote.
- Ruling: OUTCOME_LABELS rows for no_fill/no_trades (and later gated) go to Task 11 with the fill UI — cost if wrong: skip table missing two rows until T11.
- Task 3: review dispatched (opus) on review-t3.diff
- Task 4: implementer dispatched (sonnet) in parallel with T3 review (new test file only; any leak fix is reported back first) — base t4-base
- Task 6a: re-review (sonnet) ✅ both findings addressed, 0 new Critical/Important.
- Task 6a: minor (deferred): stop_job during "starting" (pid 0) marks stopped but the later-spawned child keeps running (starter should re-check state before writing pid / kill if stopped) — narrow race
- Task 6a: minor (deferred): PermissionError killpg test has no assertion (exercises except only)
- Task 6a: complete (snapshots t6a-base..t6a-head + fix1, review clean)
- Ruling: split Task 5 into 5a (coverage.py + tests/data/test_coverage.py — disjoint, runs now) and 5b (ui_model/app gate, after T3) — same pattern as T6/T9; cost if wrong: one extra review.
- Task 5a: implementer dispatched (sonnet) — base t5a-base
- Task 3: review (opus) ✅ Approved, 0 Critical/Important. ⚠️ spec §1 "capped at price_cap, otherwise no_price" vs brief's 0.99 + above_cap: Ruling: keep above_cap (same effect, clearer count) — cost if wrong: a count label.
- Ruling: a fill whose quote_ts ≥ the window's end_ts is not a fill (no_price for quote models, no_fill for trades) — a late intrabar minute could otherwise fill on a near-settled price (review minor 1); honesty beats the plan's silence — cost if wrong: a few late-minute bets dropped.
- Task 3: fix round 1 dispatched (resume implementer) — window-end bound + review minors 2 (trades above_cap test; unsynced+filtered order test), 3 (assert not at.exception), 4 (Literal pricer result)
- Task 4: implementer DONE_WITH_CONCERNS (23 pass/2 skip in test_lookahead; full 1476 pass/3 skip/1 fail = known month-tab). No leak found. Concern: smt × intrabar × trades has no bet (fixture trades timed from minute 2, intrabar SMT decides at minute 1) → skipped with reason.
- Ruling: the skipped smt×intrabar×trades case gets fixture trades at minute 1 in a Task 4 fix round after the Task 3 fix round (synthetic_cache.py is owned by it now) — spec §2 says every signal × mode × fill — cost if wrong: one more fixture branch.
- Task 4: review dispatched (sonnet) on review-t4.diff
- Task 4: review (sonnet) ❌ Needs fixes — Important: (1) last_quote test passes vacuously if the bet disappears; (2) quote-corruption test asserts only entry/quote_ts, not the decision fields / bet set. Minor: unused one_minute_path import, no-op dataclasses.replace, CASES noqa helper → parametrize product. (Reviewer's TypeGuard NameError = T3 fix round mid-edit, not T4.)
- Task 4: fix round 1 queued until the Task 3 fix round finishes (fixture owner) — will include minute-1 trades for smt×intrabar×trades
- Task 4: implementer kept re-notifying with leftover background work → stopped by controller (TaskStop); resume via SendMessage for fix round 1
- Task 5a: implementer DONE_WITH_CONCERNS (7 coverage tests; full 1482/3 skip/2 fail: known month-tab + shifting test_intrabar_mode failures = concurrent T3-fix / Plan 6 T1a edits — re-check after they land). Review dispatched (sonnet) on review-t5a.diff
- Task 5a: review (sonnet) ✅ Approved, 0 Critical/Important (2-year 5m range in 0.86 s).
- Task 5a: fix round 1 (polish, controller's call — cheap and disjoint): boundary tests (open at end_ts excluded, close at now_ts included, stored outside range ignored), single-pass month map, misleading comment, unknown duration ValueError, typed empty frame
- Task 5a: fix round 1 done (12 pass). Controller checked the diff; renamed polymarket._window_seconds → public window_seconds (coverage imported a private) — tests/data 248 pass.
- Task 5a: complete (snapshots t5a-base..t5a-head + fix1, review clean)
- Task 3: fix round 1 done. Controller: tests/sim+signals+test_app 767 pass/2 skip (after Plan 6 T1a landed). Re-review dispatched (sonnet) on review-t3-fix1.diff
- Task 4: fix round 1 dispatched (resume implementer) — review Important 1-2 + minors + minute-1 trades for smt×intrabar×trades (additive fixture option, existing numbers unchanged)
- Task 3: re-review (sonnet) ✅ all findings addressed, 0 new Critical/Important; no existing expected number changed.
- Task 3: minor (deferred): LateSource fixture assumes 5m; no explicit test that last_quote ignores the end bound (provably no-op)
- Task 3: complete (snapshots t3-base..t3-head + fix1, review clean)
- Task 7: implementer dispatched (haiku — values all in brief) — base t7-base
- Ruling: batch Task 9b (summary_tiles p_boot tile + BREAKDOWN_TABS month) with Task 5b (coverage_block_message, COVERAGE_WARN_BELOW → COVERAGE_MIN, app gate + allow_partial + banner + coverage expander) as one UI dispatch "ui1" — same files (ui_model/app/test_ui_model/test_app), small same-shape edits — cost if wrong: one larger review.
- Task 9b+5b (ui1): implementer dispatched (sonnet) — base ui1-base
- Task 4: fix round 1 done (test_lookahead 25 pass, no skips; tests/sim 410 pass; test_app 73 fail = ui1 mid-edit of app, fixture change default-off). Deviation: quote corruption limited to the bet's own market (global corruption drops earlier bets legitimately).
- Ruling: corrupt globally (spec §2: every point/trade before decision+latency) and assert per bet under test only — present, decision fields and entry unchanged; other bets may legitimately change — stronger than own-market, no false failures — cost if wrong: one more round.
- Task 4: fix round 2 dispatched (resume implementer) — global corruption, per-bet assertion
- Task 7: implementer DONE (test_polymarket+test_backtest 309 pass; full 1539/1 skip/6 fail all test_app = ui1 mid-edit; test_app alone 114 pass). Two tests used "doge" as unsupported → "ada".
- Ruling: Task 7 reviewed by the controller (pure table diff, 4 entries + 3 slug tests, values verbatim from the brief, which records the Gamma verification) instead of a reviewer dispatch — cost if wrong: a typo in a table, caught by the slug tests.
- Task 7: complete (snapshots t7-base..t7-head)
- Ruling: split Task 8 into 8a (baseline.py, settings, backtest + test_baseline/test_settings/test_backtest — now) and 8b (ui_model labels/form/describe, app Signal section, test_lookahead baseline param — after ui1 and the T4 fix) — cost if wrong: one extra review.
- Task 8a: implementer dispatched (sonnet) — base t8a-base
- Task 4: fix round 2 done (test_lookahead 25 pass; tests/sim 410 pass). Re-review (rounds 1+2) dispatched (sonnet) on review-t4-fix.diff
- Task 9b+5b (ui1): implementer DONE (ui_model+app 195 pass; full 1545 pass/1 skip — the month-tab test is green now). Notes: tile grid 4+4; blocked run drops last_run; old low-coverage warning removed; run_button ticks allow_partial, strict_run_button doesn't. Review dispatched (sonnet) on review-ui1.diff
- Task 4: re-review (sonnet) ✅ all findings addressed (rounds 1+2), 0 new Critical/Important; 25 pass, no skips; fixture default path unchanged.
- Task 4: minor (deferred): smt_minute_trades silently ignored without intrabar (documented); redundant ids lambda
- Task 4: complete (snapshots t4-base..t4-fix2-head, review clean)
- Task 8a: implementer DONE ('full suite 759 pass' — a subset, controller re-runs full later). Notes: min_corr check now 's.signal in _SMT_SIGNALS'; warm-up baseline_n·window_s; registered in _AFTER_CLOSE_SIGNALS; none/no_data via NOT_A_SIGNAL. Review dispatched (sonnet) on review-t8a.diff
- Task 8a: implementer left background work → stopped by controller (TaskStop); resume via SendMessage if fixes are needed.
- Task 9b+5b (ui1): review (sonnet) ✅ Approved, 0 Critical/Important. ⚠️ spec "links to Sync" → text "Press Sync data" (Streamlit can't link a sidebar button): accepted. test_form_options red again = T8a's new 'baseline' signal until 8b adds its label.
- Task 9b+5b (ui1): minors carried into the 8b UI dispatch: partial_data_banner + coverage_view into ui_model; import order; full-coverage unticked strict-run test; blocked run writes no run log / no last_run.
- Task 9b+5b (ui1): minor (deferred): share 0.0 with nothing expected yet blocks with the Sync copy (Sync can't help) — brief fixes the copy; blocked run drops last_run (deliberate)
- Task 9b: complete; Task 5b: complete; Task 5: complete (5a + 5b reviewed clean)
- Ruling: the test_lookahead baseline parameter moves from 8b to Plan 6 Task 1b (it edits test_lookahead anyway; after the 8a review) — keeps 8b to ui_model/app — cost if wrong: none.
- Task 8b (+ ui1 minors): implementer dispatched (sonnet) — base ui2-base
- Task 8a: review (sonnet) ✅ Approved, 0 Critical/Important. Controller applied the 4 minors (run_backtest docstring + _warmup_s comment for baseline, test_settings line wrap, unused reason param) — 245 pass.
- Task 8a: complete (snapshots t8a-base..t8a-head, review clean)
- Ruling: split Task 10 into 10a (settings_from_dict, presets.py, strategies/*.json, test_presets, test_settings — now) and 10b (ui_model.form_from_settings, app Strategy selectbox/save/delete, test_ui_model/test_app — after 8b) — cost if wrong: one extra review.
- Task 10a: implementer dispatched (sonnet) — base t10a-base
- Task 8b (+ui1 minors) (ui2): implementer DONE (ui_model+app 221 pass; full 1624/8 fail all test_intrabar_mode = Plan 6 T1b mid-edit). Notes: Signal radio before Decision; settings_from_form forces after_close for baseline and resets baseline fields for other signals; SMT-cycle requirement only smt/confluence. Review dispatched (sonnet) on review-ui2.diff
- Task 10a: implementer DONE (presets+settings 96 pass; full 1624/8 fail all test_intrabar_mode = T1b mid-edit). Notes: public write_preset_file; save refuses source builtin; lookups by in-file name; delete unknown → FileNotFoundError. Review dispatched (sonnet) on review-t10a.diff
- Task 8b (ui2): review (sonnet) ✅ Approved, 0 Critical/Important; hash stability for non-baseline settings verified; test_form_options green.
- Task 8b: minor → Task 10b: replace the weak baseline "round-trip" test with a real settings→form→settings round trip once form_from_settings exists
- Task 8b: minor (deferred): describe_settings repeats "signal: Baseline | Baseline: …"; mode_controls returns default max_minute for baseline (None clearer)
- Task 8b: complete; Task 8: complete (8a + 8b reviewed clean)
- Task 10a: review (sonnet) ❌ Needs fixes — Important: save_preset silently overwrites a different preset whose file has the same slug (user "My test" vs "my-test"; "Baseline Up" → baseline-up.json destroys a built-in).
- Ruling: duplicate preset names across files — the built-in wins, otherwise the first file by name; the others are skipped with a warning — cost if wrong: a hidden duplicate.
- Task 10a: fix round 1 dispatched (resume implementer) — slug collision guard + tests, duplicate-name warning, field type checks, fill-field round trip, nested mid unknown key, validation via settings_from_dict, excluded-key/invalid-source/missing-settings files, top-level imports. (.gitignore diff = controller's ruling, not 10a.)
- Task 6b: implementer dispatched (sonnet) — app Sync job + Jobs panel — base t6b-base
- Task 10a: fix round 1 done (presets+settings 112 pass). Re-review dispatched (sonnet) on review-t10a-fix1.diff
- Task 10a: re-review (sonnet) ✅ all findings addressed, 0 new Critical/Important; no path modifies or deletes a built-in.
- Task 10a: minor (deferred): case-only lookalike names coexist; unreadable built-in skipped lets a user take its name; _scan re-reads per call; TOCTOU (accepted, single-user, atomic writer)
- Task 10a: complete (snapshots t10a-base..t10a-head + fix1, review clean)
- Task 6b: implementer DONE (ui_model+app 229 pass; full 1656 pass/1 skip). Notes: handled_jobs once-per-id + st.rerun; Stop shows on next 2 s poll (no fragment rerun — AppTest raises); tests patch po3bt.jobs.start_job. Review dispatched (sonnet) on review-t6b.diff
- Task 6b: review (sonnet) ✅ Approved, 0 Critical/Important (argv/lock exact; --end exclusive matches the field; no rerun loop).
- Task 6b: minors carried into 10b: open_app sets PO3BT_JOBS to a tmp dir for every app test; comment that a failed/stopped sync also clears last_run (partial data changed)
- Task 6b: minor (deferred): Stop shows on the next 2 s poll (no fragment rerun; AppTest limitation)
- Task 6b: complete; Task 6: complete (6a + 6b reviewed clean)
- Task 10b: implementer dispatched (sonnet) — form_from_settings, sidebar Strategy selectbox/save/delete, + 8b carry-over (real settings→form→settings round trip) + 6b minors — base t10b-base
- Ruling: OUTCOME_LABELS also gains a 'gated' row in Task 11 (with no_fill/no_trades) — cost if wrong: one missing skip row until T11.
- Task 10b: implementer DONE (full 1821 pass/1 skip). Notes: every sidebar widget keyed = form key, reset_if_stale restores option/bounds resets (max_minute keeps an in-range value across duration change); drilldown fix for baseline tfs; form_from_settings strict (all-sessions filter / fixed dr_width with fixed po3 raise). Review dispatched (opus — broad app change) on review-t10b.diff
- Task 10b: review (opus) ❌ Needs fixes — Important: keyed max_minute / rule_n / smt_rule_n keep an untouched default across bound changes (5m→1h keeps N=2 instead of 30; atleast N=1 with 3 tfs ≡ any) → same clicks, different backtest. Minors: hidden-section non-defaults pass form_from_settings and are silently dropped (move shown_keys into ui_model, fill hidden keys from default_form); dead max_minute None branch; weak test assertions; report says no rerun but there is one. 90,000 finder rows (4,500 configs × 20 filters) all round-trip ✓.
- Ruling: finder rows with fill="trades" / non-default latency are unrepresentable until Task 11 adds the fill/latency widgets — Task 11 must make them representable (form_from_settings gains the fill keys) — cost if wrong: Open-in-backtester refuses trades runs.
- Task 10b: fix round 1 dispatched (resume implementer) — bound-tracking reset, hidden keys from default_form + shown_keys in ui_model, dead branch, exact test assertions, intrabar max_minute None → default
- Task 10b: fix round 1 done (ui_model+app 297 pass; full 1908/1 skip). follow_bound markers per number input; apply_preset writes the markers too. Re-review dispatched (opus) on review-t10b-fix1.diff
- Task 10b: re-review (opus) — open: follow_bound pops the key → Streamlit 1.66 keyed number_input keeps its id, sends set_value=False, the browser keeps the stale value (AppTest reads server state, so tests pass); also undoes the native out-of-range reset. Fix verified on a C:\tmp copy: assign st.session_state[key] = new_default. Hidden sections, dead code, assertions ADDRESSED; 24,000 finder rows round-trip; 28 combos shown_keys == rendered keys.
- Task 10b: fix round 2 dispatched (resume implementer) — assign instead of pop + proto set_value/value assertions; smt_min_corr not bound-followed; error suffix only for widget fields; exact differing() matches; shown_keys-vs-rendered test (template C:\tmp\t10b_rr\probe_shown.py)
- Task 10b: fix round 2 done (ui_model+app 324 pass). Assign instead of pop, proto set_value asserted; smt_min_corr not followed; error text per field kind; exact differing(); shown_keys vs rendered over 26 combos. Re-review dispatched (opus) on review-t10b-fix2.diff
- Task 10b: re-review round 2 (opus) ✅ all findings addressed, 0 new Critical/Important — browser model (useBasicWidgetState) agrees with the server on every step; 28-combo probe 0 mismatches (test runs 26; the 2 missing = baseline+intrabar, equivalent).
- Task 10b: minor (deferred → final review): hidden-section suffix wording for mode/rule-hidden fields; follow_bound defaults repeat each widget's value= expression; '.*name' regexes in tests; Streamlit "default value but also set via Session State" log line
- Task 10b: complete; Task 10: complete (10a + 10b reviewed clean)
- Plan 5 Task 2 ruling applied by controller: app imports store.data_stamp (4-tuple; trades changes now invalidate the run cache); local copy removed — test_app 223 pass.
- Task 11: implementer dispatched (sonnet) with carry-overs (OUTCOME_LABELS no_fill/no_trades/gated + no_price label now says max wait; fill keys out of NO_CONTROL so trades-fill finder rows round-trip; dead approximation_note/stale-quote code removed) — base t11-base
- Task 11: implementer DONE (full 1995 pass/1 skip on 2nd run; 1st run's 14 fails were search/memo mid-edits). Headless app health ok, process tree killed, nothing left. Notes: max_wait_s shown only under next_quote, fill_window_s only under trades (finder rows keep both at defaults → fine); slugs file <stamp>-<hex>-slugs.txt; README presets/jobs text from code. Review dispatched (sonnet) on review-t11.diff
- Task 11: review (sonnet) ✅ Approved, 0 Critical/Important (README spot-checks accurate).
- Task 11: minor (deferred → final review): slug-join via chr(10); slugs files never cleaned after success; redundant `not texts(at.info) or` assertion; brittle [2:5] slice in the skip-table test; no test for the button hidden without bets
- Task 11: complete. ALL Plan 4 tasks complete (1-11).
- Ruling: one combined final whole-branch review over Plans 4-6 at the end (Plans 5/6 rewrote shared files after Plan 4, so a Plan 4-only review would review a moving target) — cost if wrong: findings land later.
- Final review: combined whole-branch review dispatched (opus) on plan-4 workspace review-final.diff (final-base = pre-Plan-4 + data dirs, final-head = now; 83 files, +15.7k/−1.2k)
- Final review (opus): needs fixes — 0 Critical, 5 Important (I1 Save-as-preset bypasses the holdout lock; I2 Open-in-backtester labels finder training data as Holdout + tried=1; I3 trades-fill finder gives a false no_edge when trades aren't synced; I4 Windows store writer has no PermissionError retry → Sync dies "stopped"; I5 finder parent memory unbounded), 20 Minor; 7 deferred minors "fix now". No lookahead path found; 2121 pass; 115,200 finder rows round-trip.
- Ruling: one final fix dispatch per final-fix-brief.md (I1 (a) disable Save until reveal; I2 origin warning + run_finder logs its configs; I3 refuse trades fill below 95 % trade coverage; I4 shared fsutil atomic writer + sync CLIs fail loudly + cross-kind locks; I5 FINDER_COLUMNS + no per-filter copies + Workers input; 7 fix-now minors + M1/M4/M8/M9/M10/M11/M12/M14/M15(display only)/M17/M18/M13) — cost if wrong: one more fix pass.
- Final fix: dispatched (opus) — base final-fix-base
- Final fix: DONE (opus) — 45 files (new fsutil.py, markdown.py, tests/conftest.py, tests/test_fsutil.py); 2197 pass/1 skip in chunks; e2e verdicts unchanged; headless ok. Deviations: I2 post-reveal wording; candidates() returns a lazy Mapping; run_configs status=; conftest isolates PO3BT_* paths. Scoped re-review dispatched (opus) on review-final-fix.diff
- Final re-review (opus): all brief items ADDRESSED (2197 pass; finder parent peak 1472 → 309 MB); new Important R1 (Backtest page's own Save as preset after Open bypassed the I1 lock) + minors R2 (store retry vs a reader holding the file open — mitigated by cross-kind locks + loud failure, accepted), R3/R4 (README overclaims; trades sync not refused during a finder).
- Controller fixed R1 (Backtest Save disabled with view.SAVE_LOCKED while an unrevealed finder origin holds; test), R4 (sync_trades.launch_job raises FinderRunning while a finder of the market runs; both pages warn; test) and the README wording (R3/R4) — finder page 33 pass, launch_job 2 pass, app preset/sync 36 pass.
- Owner (2026-10-29): commit and push everything with the configured git user once done; no further full-suite run needed.
- Committed and pushed (owner's request): 2bc91e9 on main, rebased onto the owner's 047689c 'Add data' (its 10 data files equal the pre-Plan-4 base; conflicts resolved with the new versions; .gitignore kept root-anchored /data/). Tree identical to the pre-rebase commit.
