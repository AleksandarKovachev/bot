# SDD ledger — plan: docs/superpowers/plans/2026-10-28-po3-backtest-plan-6-diagnostics.md
Spec: docs/superpowers/specs/2026-10-28-diagnostics-and-profiles-design.md (reachable). Snapshots via .superpowers/sdd/snaptool.py.
Order: T3 (diagnostics.py) and T4 (health.py) are new modules → may run in parallel with Plan 4/5 once Plan 4 T9a (day_block_bootstrap, p_boot) is in. T1, T2 after Plans 4-5 (backtest/settings). T5 after T3/T4 + Plan 5. T6 after Plan 5. T7 last.
Pre-flight scan (plan 6):
| Pair / task | Produces → consumes | Found |
|---|---|---|
| T1→T2 | FeatureSource, trend_rel, vol_bucket, warmup_s, strength/first_touch columns | consistent |
| T1→T3 | add_features vol_bucket/trend_rel; strength, first_touch | consistent; T3 tests use hand-made frames |
| T3/T4→T5 | accuracy/condition_table/horizon_table, Check list | consistent |
| T3→T4 | flagged_groups count | consistent |
| T6 ← P5 | score/walk_forward/recommend/candidates gain profile | consistent |
| T7 ← all | UI wiring | consistent |
| T3 self | bh example → [0.03, 0.04, 0.04] | verified by hand |
| T2 self | lookahead with gates needs finder_cache (Plan 5 T5) | T2 runs after Plan 5: consistent |
- Task 3 + Task 4: implementers dispatched in parallel (sonnet), bases t3-base/t4-base (new files only)
- Task 3: implementer DONE (17 new pass; full 1419 pass/1 fail = known month-tab; test_health collection error = T4 running). Concerns: ruff not runnable; accuracy synthesises pnl when absent. Review dispatched (sonnet) on review-t3.diff
- Task 4: implementer DONE (34 pass; full 1453 pass/1 fail = known month-tab). Concerns: significance = p < 0.05 & p_boot ≥ 0.05 (NaN never fires); range share computed inline (coverage.range_share not yet there — Plan 4 T5a running); lost_signals = no_price + no_fill only.
- Ruling: lost_signals counts no_price + no_fill + no_trades — spec §D is binding over the brief's wording; message unchanged — cost if wrong: warning fires slightly more often on trades fills.
- Ruling: health uses po3bt.data.coverage.COVERAGE_MIN and range_share instead of inline copies, in the fix round after Plan 4 T5a lands — cost if wrong: a duplicated 0.95 constant.
- Ruling: significance thresholds p < 0.05 and p_boot ≥ 0.05 as spec §D — matches spec.
- Task 4: review dispatched (sonnet) on review-t4.diff (two ruled findings pre-listed)
- Task 3: review (sonnet) ✅ Approved, 0 Critical/Important.
- Task 3: minor (deferred): accuracy synthesises pnl (only for fixtures) — require the real bet schema, add pnl to make_bets
- Task 3: minor (deferred): strength_bucket duplicate "all" fallback; TABLE_COLUMNS[:6] cryptic; CI pinned only as bracket; no k=3 n>0 horizon case; no bh tie case
- Task 3: minor (deferred): group values keep numpy dtypes — JSON/UI callers (T5 run report, T7 UI) must convert
- Task 3: complete (snapshots t3-base..t3-head, review clean)
- Task 4: review (sonnet) ❌ Needs fixes — Important: few_big_wins uses < 0, spec §D says ≤ 0 (test pins the wrong edge); plus the two ruled items.
- Task 4: minor (deferred): local _edge mirrors metrics break-even (keep; docstring says so)
- Task 4: minor (deferred): message literals ("minimum 95%", "200+", 60, 10) not built from constants — accepted as exact brief text
- Task 4: fix round 1 dispatched (resume implementer) — few_big_wins ≤ 0, lost_signals + no_trades, coverage.COVERAGE_MIN/range_share, first_touch NaN explicit, ordering test with last_quote + coverage_month
- Ruling: split Task 1 into 1a (features.py + test_features.py + strength in mid_reaction/intrabar + test_mid_reaction — disjoint now) and 1b (strength/first_touch bet columns in backtest + test_backtest/test_lookahead, after Plan 4 T3/T4 fix rounds) — cost if wrong: one extra review.
- Task 1a: implementer dispatched (sonnet) — base t1a-base (path-filtered)
- Task 4: fix round 1 done (36 pass; full 1485/3 skip/1 fail = known month-tab). Re-review dispatched (sonnet) on review-t4-fix1.diff
- Task 4: re-review (sonnet) ✅ all findings addressed, 0 new Critical/Important.
- Task 4: minor (deferred): no test for NaN first_touch (fillna(True)) — add when Task 1b produces the column
- Task 4: complete (snapshots t4-base..t4-head + fix1, review clean)
- Task 1a: implementer DONE (274 signals/stats + 111 intrabar_mode pass; full 1520/3 fail before fixing its 2 intrabar_mode detail expectations; known month-tab). Also edited tests/sim/test_intrabar_mode.py (detail gained strength). Concern: features imports SYMBOLS from backtest inside add_features (cycle). Review dispatched (sonnet) on review-t1a.diff
- Task 1a: review (sonnet) ✅ Approved, 0 Critical/Important; causality verified (close_ts ≤ decision_ts, spike tests).
- Task 1a: controller applied review's recommendation: features uses top-level po3bt.data.sync.BINANCE_SYMBOLS[asset][0] instead of the lazy backtest.SYMBOLS import (27 pass). Plan 4 T7 must add xrp/doge to BINANCE_SYMBOLS too.
- Task 1a: minor (deferred): TREND_BARS/VOL_LOOKBACK count bars, not time (gaps stretch them) — docstring note; test_intrabar.py lines >100 cols; trend_rel comprehension one-liner
- Task 1a: complete (snapshots t1a-base..t1a-head, review clean)
- Ruling: split Task 5 into 5a (run_report.py + runlog report_path + test_run_report/test_runlog — disjoint now) and 5b (write_finder_markdown in search/report.py + job.py, after Plan 5) — cost if wrong: one extra review.
- Task 5a: implementer dispatched (sonnet) — base t5a-base (path-filtered)
- Task 5a: implementer DONE (24 pass; full 1535/3 skip/1 fail = known month-tab). Concerns: test imports make_bets from test_metrics; Settings adds UTC range + hash; BacktestResult has no coverage note; missing breakdown column → 'none'. Review dispatched (sonnet) on review-t5a.diff
- Task 5a: review (sonnet) ✅ Approved, 0 Critical/Important.
- Task 5a: minor (deferred → final review): run_report atomic write duplicates jobs._write (shared atomic_write_text helper)
- Task 5a: minor (deferred): same-second same-hash overwrite (cosmetic); '|' not escaped in table cells; np.float32 NaN; make_bets imported from sibling test_metrics (move to tests/fixtures); no exact-cell/NaN-row/missing-column assertions
- Task 5a: complete (snapshots t5a-base..t5a-head, review clean)
- Task 1b: implementer dispatched (sonnet) — strength/first_touch bet columns + test_lookahead fields + (from Plan 4 T8 ruling) the baseline signal param in test_lookahead — base t1b-base
- Task 1b: implementer DONE (tests/sim 424 pass; full 1631/1 skip/1 Windows PermissionError flake, passes on rerun). Concern: unresolved/fee_unknown windows skipped before decide → not touches; touch pair only under next_quote on the fixture. Review dispatched (sonnet) on review-t1b.diff
- Task 1b: review (sonnet) ✅ Approved, 0 Critical/Important; mid float key exact (same PO3 range → same float).
- Ruling: unresolved/fee_unknown windows must still record touches (brief: "every window whose decision is a signal"; causal, cheap) — carried into the Task 2 dispatch with 1b's formatting minors (BET_DTYPES 132-col line, test_backtest:62/438 lengths, import order, docstring reflow, a first_touch=True-after-3-windows edge test) — cost if wrong: none.
- Task 1b: complete; Task 1: complete (1a + 1b reviewed clean)
- Task 2: implementer dispatched (sonnet) with the 1b carry-overs — base t2-base
- Ruling: Task 2's lookahead parametrisation with all four gates needs Plan 5's tests/fixtures/finder_cache.py (P5 T5, not built yet) → T2 covers min_strength + first_touch_only in test_lookahead on the synthetic cache now; the all-gates finder_cache parametrisation becomes "Task 2c" right after Plan 5 T5 — cost if wrong: vol/trend lookahead coverage arrives later.
- Ruling: new settings fields change every settings_hash (canonical_json = asdict) — accepted as with Plan 4's fill/baseline fields; caches just recompute — cost if wrong: run-log config counts restart.
- Task 2: implementer DONE_WITH_CONCERNS (full 1800 pass/1 skip; then cosmetic reflows, test_backtest 180 pass). Carry-overs a-c done. Concerns: trend/vol gate tests use clipped_warmup + fake FeatureSource (fixture too short); ui_model outcomes table lacks gated. Review dispatched (sonnet) on review-t2.diff
- Task 2: review (sonnet) ✅ Approved, 0 Critical/Important; causality and counts partition verified.
- Task 2: minor → Task 2c (after Plan 5 T5 finder_cache): a real-FeatureSource test where trend/vol gates pass bets (gated + bets vs add_features on an ungated run), with the all-gates lookahead case
- Task 2: minor (deferred → final review): run_backtest docstring paragraph reflow; two ~101-104-col lines (test_intrabar_mode OUTCOMES, test_backtest BET_COLUMNS)
- Task 2: complete (snapshots t2-base..t2-head, review clean); Task 2c pending Plan 5 T5
- Task 2c: implementer dispatched (sonnet) — all-gates lookahead on finder_cache + real-FeatureSource pass-path test — base t2c-base
- Ruling: batch Task 5b (write_finder_markdown) with Task 6 (profiles) — both edit search/report.py and job.py; the markdown names the profile — cost if wrong: one larger review.
- Ruling: baselines are always compared via all|0.99 (pre) and like-for-like (OOS), whatever the profile; the profile's filters steer only selection (leaderboard, walk-forward, recommendation). Conservative has no all|0.99 candidate, so the plumbing must supply baseline candidates separately — implementer's design — cost if wrong: conservative runs without baselines (verdict would fail "no baselines").
- Task 6 + 5b: implementer dispatched (sonnet) — base t6-base
- Task 2c: implementer DONE (7 new tests; tests/sim 469 pass). All four gates at the exact values yield bets (mid 34, baseline 1188); real-FeatureSource: trend "with" 173 pass/176 gated, vol "high" 95/254 of 349 — gated == ungated filtered by add_features. Tests start at START_TS + 3 d (fixture has 26 h warm-up, gates need ~7 d).
- Controller: told the Task 6 implementer it may extend finder_cache's warm-up to ≥ 8 d via a separate RNG stream (existing verdicts byte-identical) if sampled gates hit the no-network guard.
- Task 2c: review dispatched (sonnet) on review-t2c.diff
- Task 2c: review (sonnet) ❌ Needs fixes — Important: ×1.5 candle corruption keeps ATR/close (vol percentile) and only shifts upward, so a vol leak is ~undetectable and a trend leak caught only for some bets. Real-FeatureSource test solid.
- Task 2c: minor (deferred): START_TS + 3 d constant duplicated (finder_cache owned by the T6 implementer now); quote-corruption variant redundant for gates
- Task 2c: fix round 1 dispatched (resume implementer) — gate-adversarial corruptions + a sanity check that the corruption would flip the features if read
- Task 2c: fix round 1 done (test_lookahead 42 pass; tests/sim 478). "calm" (flat from the decision) and "reverse" (0.1 %/min against dir, ≤ 360 min) corruptions; each checked bet proves the corruption would flip its gate if read (probe at decision + 2 h vs its clean pass value). Controller reviewed the diff (tests-only, small): the strength proof compares the leaked read with the pass condition the gate tests — correct.
- Task 2c: complete; Task 2: complete (2 + 2c reviewed clean)
- Task 6 + 5b: implementer DONE (tests/search 188 pass). E2E: momentum → momentum n1 pre_holdout_pass under all 3 profiles; noise → no_edge (aggressive: 'no candidate had enough bets'). baseline_cands via evaluate.baseline_candidates; finder_cache +7 d early candles from a separate RNG (seeds 0-3 byte-identical); verdict_banner in report.py. Review dispatched (opus) on review-t6.diff
- Task 6 + 5b: review (opus) ❌ Needs fixes — verdict profile-free ✓, baselines ✓, fixture re-checked byte-identical on full report.json ✓. Important: aggressive Holm family drops the −inf candidates (2.5× too-small p_holm — weaker evidence shown, anti-goal). Minors: misleading "no candidate had enough bets" when none passes the bound; min_strength no-op under outside_band (strength > 1) and ~empty 1.0 under inside_band; no gated config bets in e2e; .4g money format; style; duplicated profile checks; PROFILE_NOTES duplicates caps; weak "balanced" assert; build_report baseline fallback.
- Ruling: one neutral message for every profile: "no eligible candidate (too few bets or below the profile's bound)" — cost if wrong: pinned-test churn.
- Ruling: baseline_cands becomes a required build_report argument (fail-loud over silent "no baselines") — cost if wrong: callers pass one more argument.
- Task 6 + 5b: fix round 1 dispatched (resume implementer)
- Task 6 + 5b: fix round 1 done (tests/search 223 pass). min_strength per close rule: outside 0 only; inside 0/0.25/0.5; beyond_mid/any all four. finder_page.py:181 still shows the old 'no candidate' text → carried to Plan 5 T6's fix. Re-review dispatched (sonnet) on review-t6-fix1.diff
- Task 6 + 5b: re-review (sonnet) ✅ all findings addressed, 0 new Critical/Important.
- Task 6 + 5b: minor (deferred → final review): no direct _fmt unit test with a large value
- Task 6: complete; Task 5b: complete; Task 5: complete (5a + 5b reviewed clean)
- Remaining in Plan 6: Task 7 (UI: Health panel, Diagnostics tab, gate widgets, profile, README) — after Plan 5 Task 6 (finder page) is through review
- Ruling: batch Plan 6 Task 7 (UI + README) with Plan 5 Task 7 (README finder section) and Plan 5 T6's UI minors — same files (app, ui_model, README) — cost if wrong: one larger review.
- Task 7 (+ Plan 5 T7): implementer dispatched (sonnet) — base t7-base
- Task 7: implementer stalled (stream watchdog, no progress 600 s) mid-task — WIP snapshot t7-wip (app, ui_model, README, tests changed; no report yet); no leftover processes. Resuming via SendMessage.
- Task 7 (+ Plan 5 T7): implementer DONE after resume (test_app 251; ui_model+finder page/view 150; full 2108 pass/1 skip; pipeline 1.2 s on 50k bets; headless / and /strategy-finder 200, tree killed). Note: features need ~2016 bars before the first bet → a Run may download up to ~84 d extra for 1h; a failed load leaves Diagnostics with a warning. Review dispatched (opus) on review-t7.diff
- Task 7: review (opus) ❌ Needs fixes — pipeline/gates/entry/finder/README (20+ claims) ✓. Important: (1) describe_settings drops the gates → run caption, report Settings, finder leaderboard/picks and "Acting on" read the same for gated/ungated; (2) the conditions table and flagged count use holdout bets, then the README says "judge it on the holdout" — the holdout already chose the group.
- Ruling: every diagnostic (accuracy, conditions, horizon) and the flagged count feeding worth_a_gate are computed on in-sample bets (before the holdout) and labelled so in the tab, the report and the README — the holdout stays the judge — cost if wrong: fewer bets in diagnostics.
- Ruling: the feature warm-up download is documented (README + Sync caption: Run may fetch up to ~7/21/85 d of candles before the range for 5m/15m/1h), not moved into Sync — cost if wrong: one-off fetch on the first Run.
- Task 7: fix round 1 dispatched (resume implementer) — Important 1-2 + minors 3-7
- Task 7: fix round 1 done (test_app 257; others 156; full 2120/1 skip; headless ok, tree killed). Partial-data banner now always replaced by Health coverage; features_unavailable warning in Health. Controller added run_report.IN_SAMPLE_NOTE under '## Accuracy' (+ test; 'none' conditions body unchanged). Re-review dispatched (opus).
- Task 7: re-review (opus) — all addressed except README wrapping (2 prose lines) → controller wrapped them and moved IN_SAMPLE_NOTE to the module constants; 0 new Critical/Important.
- Task 7: minor (deferred → final review): cached_tables error overwrites the features' problem text; README Health table lacks a features_unavailable row (and its message casing differs); dead partial_data_banner branch in show_results; fill_delay warning + late-fill info both show at the same thresholds
- Task 7: complete; Plan 6 all tasks complete (1-7). Plan 5 Task 7 (README) complete within this batch → Plan 5 all tasks complete (1-7).
- Final review: combined whole-branch review dispatched (opus) on plan-4 workspace review-final.diff (final-base = pre-Plan-4 + data dirs, final-head = now; 83 files, +15.7k/−1.2k)
- Final review (opus): needs fixes — 0 Critical, 5 Important (I1 Save-as-preset bypasses the holdout lock; I2 Open-in-backtester labels finder training data as Holdout + tried=1; I3 trades-fill finder gives a false no_edge when trades aren't synced; I4 Windows store writer has no PermissionError retry → Sync dies "stopped"; I5 finder parent memory unbounded), 20 Minor; 7 deferred minors "fix now". No lookahead path found; 2121 pass; 115,200 finder rows round-trip.
- Ruling: one final fix dispatch per final-fix-brief.md (I1 (a) disable Save until reveal; I2 origin warning + run_finder logs its configs; I3 refuse trades fill below 95 % trade coverage; I4 shared fsutil atomic writer + sync CLIs fail loudly + cross-kind locks; I5 FINDER_COLUMNS + no per-filter copies + Workers input; 7 fix-now minors + M1/M4/M8/M9/M10/M11/M12/M14/M15(display only)/M17/M18/M13) — cost if wrong: one more fix pass.
- Final fix: dispatched (opus) — base final-fix-base
- Final fix: DONE (opus) — 45 files (new fsutil.py, markdown.py, tests/conftest.py, tests/test_fsutil.py); 2197 pass/1 skip in chunks; e2e verdicts unchanged; headless ok. Deviations: I2 post-reveal wording; candidates() returns a lazy Mapping; run_configs status=; conftest isolates PO3BT_* paths. Scoped re-review dispatched (opus) on review-final-fix.diff
- Final re-review (opus): all brief items ADDRESSED (2197 pass; finder parent peak 1472 → 309 MB); new Important R1 (Backtest page's own Save as preset after Open bypassed the I1 lock) + minors R2 (store retry vs a reader holding the file open — mitigated by cross-kind locks + loud failure, accepted), R3/R4 (README overclaims; trades sync not refused during a finder).
- Controller fixed R1 (Backtest Save disabled with view.SAVE_LOCKED while an unrevealed finder origin holds; test), R4 (sync_trades.launch_job raises FinderRunning while a finder of the market runs; both pages warn; test) and the README wording (R3/R4) — finder page 33 pass, launch_job 2 pass, app preset/sync 36 pass.
- Owner (2026-10-29): commit and push everything with the configured git user once done; no further full-suite run needed.
- Committed and pushed (owner's request): 2bc91e9 on main, rebased onto the owner's 047689c 'Add data' (its 10 data files equal the pre-Plan-4 base; conflicts resolved with the new versions; .gitignore kept root-anchored /data/). Tree identical to the pre-rebase commit.
