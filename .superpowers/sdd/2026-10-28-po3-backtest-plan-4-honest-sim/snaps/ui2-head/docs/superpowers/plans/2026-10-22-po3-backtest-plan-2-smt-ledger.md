# SDD ledger — plan: docs/superpowers/plans/2026-10-22-po3-backtest-plan-2-smt.md
Spec: docs/superpowers/specs/2026-10-21-polymarket-candle-backtest-design.md (reachable). Runs in parallel with plan 3 (sibling workspace 2026-10-22-po3-backtest-plan-3-intrabar).
Setup:
- No worktree/branch/commit (owner rule). Review packages = snaptool.py snapshots, diff limited to the task's Files paths (both plans share one working tree).
- uv: export PATH="/c/Users/aleksandarnikolaev/AppData/Roaming/Python/Python39/Scripts:$PATH". Python: /c/Users/aleksandarnikolaev/AppData/Roaming/uv/python/cpython-3.12-windows-x86_64-none/python.exe
- Baseline: 630 tests green (end of plan 1).
- Pre-execution: Ruling: controller fixed the Pine SMT catch-up bug as v27.11 (owner-approved 2026-10-22): catch-up = ≥1 diverging slot with a protected level and every such slot has taken it; inverted correlates protect/compare the opposite extreme; prot_b_*/prot_u_* arrays removed. Both Pine copies identical. Plan 2 Task 2 ports the FIXED rule; Task 3 adds parity export into the same v27.11 — cost if wrong: owner sees fewer stale protected SMT lines than before (intended).
Pre-flight scan (plan 2):
| Pair / task | Produces → consumes | Found |
|---|---|---|
| T1→T2 | CYCLES, NC, runs_on, cycle_ids, cycle_id_matrix | consistent |
| T2→T3 | smt_series, CORRELATES; chart bit = brf or prot not na | consistent with Pine f_chart_bits |
| T2→T4 | SmtStep/SmtSeries fields (n_*, chart_n_*, line_*) | consistent |
| T4→T6 | SmtCfg, smt_signal_series columns line_id,x1..y2 → bets smt_x1..y2 | consistent |
| T5→T6 | confluence_decide signature | consistent |
| T5 vs P3-T1 | decide_arrays (P3-T1 refactors internals, signature stable) | Ruling: dispatch T5 only after P3-T1 complete — avoids testing against a half-refactored combine.py — cost: none (T5 is late anyway) |
| T6→T7 | settings fields → form keys | consistent |
| T6 | counts gains `overlap` | Ruling: overlap is informational (a subset of bets), NOT an outcome key — the "every stored window lands in exactly one outcome" invariant and OUTCOME_LABELS stay as is — cost: trivial |
| T1 self | ISO week ruling vs test Monday rollover | consistent |
| T2 self | tests vs fixed catch-up rule | updated after the Pine fix |
| T3 self | round-trip test uses port_frame_from_candles (not the shared fixture) | fixed in plan before execution |
| T6/T7 | after P3-T3 / P3-T4 (cross-plan order) | enforced by controller |
- Task 1: implementer dispatched (sonnet) — base snapshot t1-base
- Task 1: implementer DONE (53 new; full 765 incl. plan 3 in-progress). Concern: Pine yr = calendar year → Dec 31 session splits at Jan 1 (ported verbatim, pinned). Review dispatched (sonnet) on review-t1.diff
- Task 1: review (sonnet) ✅ Approved, 0 Critical/Important.
- Task 1: minor (deferred): W id multiplier yr*60 not pinned by an absolute assert
- Task 1: minor (deferred): window_parts test helper copies the 1140 sess_day rule (not an independent oracle)
- Task 1: minor (deferred): mfo test has 10-minute resolution (boundary tests cover it)
- Task 1: minor (deferred): cycle_id_matrix has no input shape/dtype guard
- Task 1: note for Task 3: ISO-week ruling for Pine weekofyear is the first suspect if W parity fails; Pine yr = calendar year (Dec 31 session split) ported verbatim
- Task 1: complete (snapshots t1-base..t1-head, review clean)
- Task 2: implementer dispatched (opus) — base snapshot t2-base (adds mfo_of to cycles.py if needed)
- Task 2: implementer DONE — 83 focused passed (21 brief tests verbatim); mutation checks 7/7 killed; independent Pine transliteration matched on 62k bars. Full suite failures only in plan 3 in-progress files. Timings: 180d 5m 1.40 s (budget 20 s); 30d 1m 1.77 s; step ≈32 µs, peek ≈34 µs.
- Task 2: Pine quirks found (ported literally, to report to owner): (a) after a REVERSE divergence (chart lower-high, correlate higher-high) the protected levels go to the correlates that agreed with the chart, not the diverging one; (b) with tolerance > 0 a correlate inside the tolerance still gets a protected level; (c) SESS has a 16:00–19:00 window that Asia compares against, AM/PM has 2 extra windows. f_clamp (5000-bar line x clamp) not ported — affects line x only.
- Task 2: review dispatched (opus) on review-t2.diff
- Task 2: Ruling (controller, Pine v27.11 amended): REVERSE divergence at rollover stores NO correlate protected levels (_rev_b = c_hi < p_hi; _rev_u = c_lo > p_lo) → no correlate catch-up, only the protected close-break / a new SMT ends it. Reason: the original stored the AGREEING correlates' levels; with the catch-up fix their higher highs (which strengthen the SMT) would have deleted the line (the old all-three bug had masked this). Lines shifted +5 from L2820 (f_smt_cycles now L2794). Port must follow; carried into the T2 fix round — cost if wrong: reverse-divergence protected lines live until a close break
- Task 2: review (opus) ❌ Needs fixes — 1 Important: port predates the controller's reverse-divergence Pine amendment (_Side.roll still stores levels for reverse SMT). Literal-port verdicts on the other quirks confirmed; 62k-bar transliteration + 7/7 mutants reproduced by reviewer. Ledger correction: line shift is +4 through L2825, +7 for L2826–2840, +8 from L2841 (not "+5").
- Task 2: minor (deferred): positional tuples (_SideResult 5-tuple, line 6-tuple, r[4][5]) hurt readability
- Task 2: minor (deferred): NaN checks via x == x idiom — a named na() helper would read closer to Pine
- Task 2: minor (deferred): _n_diverging comment could map Pine's g/rg branches
- Task 2: fix round 1 dispatched (resume implementer): Important #1 + folded Minors 1–3 (stale L-citations, count-refresh test, bull-side protection/close-break/catch-up tests)
- Task 2: fix round 1 implementer DONE — reverse rule ported; citations updated; count-refresh test reshaped (n can only fall within a window — correlate max is monotone); bull tests added; 896 full; cross-check vs amended transliteration exact; 11/11 mutants. Scoped re-review dispatched (sonnet) on review-t2-fix1.diff (incl. reference/ to show the Pine amendment)
- Task 2: fix round 1/5 (4 addressed, 0 open — reverse-divergence protection, citations, count-refresh pin, bull tests; snapshots t2-head..t2-fix1)
- Task 2: minor (deferred): count RISE on a standing SMT (n_corr=3 reverse→regular switch inside a window) not pinned — a min(old,new) mutant would survive
- Task 2: minor (deferred): cycles.py docstring/MIN_OK comment cite pre-amendment Pine lines (should be 1121–1131, 2683–2700, L2688)
- Task 2: complete (snapshots t2-base..t2-fix1, review clean after 1 fix round)
- Task 3: implementer dispatched (opus) — base snapshot t3-base
- Task 3: implementer DONE — 924 passed + 1 skipped (no TV exports yet); port+CLI smoke on real BTC 15m (192 bars) exit 0. Both Pine copies identical (controller cmp). Concerns: CE10295 main-scope risk + data-window plots possibly absent from export (docs fallback); Pine lines from old L1111 shifted +5 → smt.py/cycles.py citations off again; parity imports SYMBOLS from sim/backtest (pulls plan 3 code); last-row-only mismatch = xfail/CLI exit 1; extras ParityReport.last_row_only/ok/summary, check_export, exit 2.
- Task 3: review dispatched (opus — Pine without compiler) on review-t3.diff
- Task 4: implementer dispatched (sonnet) while Task 3 is in review — Ruling: run T4 concurrently with T3's review — disjoint files, T4 depends only on T2 — cost if wrong: none (a T3 fix touches only parity/Pine files)
- Task 4: implementer DONE — 91 focused, full 1040+1 skipped; 4/4 mutations caught. Review dispatched (sonnet)
- Task 5: implementer dispatched (sonnet) concurrently with T3/T4 reviews (disjoint files; depends only on decide_arrays — P3-T1 complete)
- Task 5: implementer DONE — 16 focused, full 1056+1 skipped. Extra: ValueError for k<0. B 'conflict' at a j is not an opposite signal. Review dispatched (sonnet)
- Task 4: review (sonnet) ✅ Approved, 0 Critical/Important. Reviewer cross-checked against the real engine (6000 bars, 4 states × min_corr 1/2): identical.
- Task 4: minor (deferred): SMT_STATES literal and _STATE_READS keys can drift (add a set-equality test)
- Task 4: minor (deferred): smt_signal polish — dir via astype difference; comment on argmax over all-False rows; parenthesise (code >> ci) & 1; reword conflict/none docstring; NaN tol_pct rejection untested; cycles/reason str dtype not asserted
- Task 4: minor (deferred): make_series test helper copies smt_series layout (no integration test with the real engine — Task 6 covers)
- Task 4: complete (snapshots t4-base..t4-head, review clean)
- Task 3: review (opus) ✅ Approved, 0 Critical/Important (Pine edit minimal & statically valid; packing = port; mask correct at boundary; CE10295 risk low ~200 tokens main scope).
- Task 3: Ruling: fix 5 Minors now (follow-up round, resume implementer) — the owner's TV export is the next human step and these decide whether the check is trustworthy/usable: per-cycle compared-bar counts + "not compared"; forming last bar → exit 0 + NOTE / pytest warn (not xfail); drop SYMBOLS import from sim.backtest (use data.sync.BINANCE_SYMBOLS); doc: reload chart + export all loaded bars; error handling (utf-8-sig, OSError/RequestException → exit 2, dedicated export-validation error) — cost if wrong: one extra small round
- Task 3: minor (deferred): changelog bullet sits under the "FIXED (v27.11) — catch-up" heading; trailing period
- Task 5: review (sonnet) ✅ Approved, 0 Critical/Important.
- Task 5: minor (deferred): no test separates "k market windows" from "k B-TF candles" (all tests use 5m B with 300 s window)
- Task 5: minor (deferred): B decision that is itself conflict/no_data not pinned as "not opposite"; a_n forwarding untested (test name overstates); lazy b_rule/b_n validation; k<0 ValueError undocumented in docstring
- Task 5: complete (snapshots t5-base..t5-head, review clean)
- Task 6 [shared]: SHARED LOCK taken (P3-T3 complete; no other shared task running). implementer dispatched (opus) — base snapshot t6-base
- Task 3: follow-up round implementer DONE — parity 20+1 skipped, full 1070+1 skipped; ExportError; coverage per cycle; last-bar NOTE exit 0; no sim/signals import. Extra: rejects exports whose bars are not one tf apart (controller concern: real exports can have exchange gaps). Scoped re-review dispatched (sonnet)
- Task 3: follow-up round (6 addressed, 0 open; snapshots t3-head..t3-fix1). Gap risk not realised: check uses the minimum bar spacing, gapped exports pass (reviewer scratch-verified both gap cases).
- Task 3: minor (deferred): doc/docstring wording "bars not one timeframe apart" reads as if gaps fail; no test pins that a gapped export is accepted
- Task 3: minor (deferred): doc "W needs two full weeks after the first Monday" overstates (second Monday suffices); one-bar mismatching export passes via last_row_only
- Task 3: minor (deferred, end-of-plan cleanup): Pine L-citations in smt.py/cycles.py/global-constraints are ~5 lines off after the parity export edit
- Task 3: complete (snapshots t3-base..t3-fix1, review clean after follow-up round)
- Task 6: implementer DONE_WITH_CONCERNS — focused 208; full 1135+1 skipped, 7 failed (plan 3's test_intrabar_mode COUNT_KEYS lacks overlap); mid golden identical (8 configs); 16/16 mutations caught. Timing (6-month 5m random walk, BTC+3 corr): SMT 4.6 s, mid 2.6 s, confluence 5.1 s, SMT 1m+5m+15m 20.2 s.
- Task 6: Ruling: overlap = line identity (tf, highest fired cycle, line_id) for EVERY SMT state incl. forming (plan text claiming only on_chart states can overlap was wrong) — cost if wrong: some forming bets flagged correlated
- Task 6: Ruling: a TF bar whose own reason is "conflict" (SMT bull+bear across cycles; signal A both-sided bands) makes the decision "conflict" (counted), not no_signal — spec §7 "conflicting directions … are counted". Via combine.CONFLICT_DIR=2 sentinel in prepare (reason column) + combine_dirs; MidReactionIntrabar returns it too. Touches plan 3 files (combine.py, signals/intrabar.py) — allowed: plan 3 idle until after T7. Also fixes plan 1 deferred minor (band conflicts counted as no_signal) — cost if wrong: count labels only (bets unchanged)
- Task 6: Ruling: confluence_decide returns 5-tuple incl. b_decision_ts (removes duplicate loop in backtest) — cost: trivial
- Task 6: Ruling: add "overlap" to test_intrabar_mode COUNT_KEYS (plan 3 test file, idle) — cost: none
- Task 6: note for Task 7: drill-down raises for confluence tfs "A:..|B:.." and SMT bets whose TF not in s.tfs; OUTCOME_LABELS "conflict" should read "Signals disagree" (TFs, cycles or bands)
- Task 6: rulings round sent to implementer (pre-review)
- Task 6: rulings round DONE — full 1166+1 skipped; mutations 16/16 + 6/7 (survivor equivalent); golden: sentinel-off reproduces pre-task exactly; ruling-2 effects: single-TF bets unchanged (4–16 windows no_signal→conflict), multi-TF 3/316 bets lost, intrabar 6/255. On independent random walks ~all SMT windows conflict with 8 default cycles (real correlated pairs should be far fewer) — UI must show the conflict count.
- Task 6: Ruling: confluence keeps Task 5's rule (B's own conflict = neither agree nor opposite → "none") — cost if wrong: such windows counted as no_signal instead of conflict
- Task 6: review dispatched (opus) on review-t6.diff (t6-base..t6-head)
- Task 6: review (opus) ✅ Approved, 0 Critical/Important. Reviewer re-ran golden (reproduces), own lookahead mutants caught by prefix test, sentinel contained.
- Task 6: correction: ruling-2 (conflict sentinel) cost note "bets unchanged" holds for single-TF only — multi-TF 316→313 bets, intrabar 255→249 on random walks (intended: spec says conflicting directions mean no bet)
- Task 6: minor (carried into plan 3 Task 5, which owns backtest.py next): overlap key lacks direction (bull/bear lines created on one bar share line_id) → add dir; tf and cycle parts of the key not pinned by tests
- Task 6: minor (deferred): confluence cases alone weak in the prefix test (smt cases catch the mutants); per-signal knowledge in 3 places (_SMT_SIGNALS, _AFTER_CLOSE_SIGNALS, _warmup_s) and near-identical _mid/_smt deciders; _smt_bar unpacks detail positionally
- Task 6: complete (snapshots t6-base..t6-head, review clean). SHARED LOCK released.
- Task 7 [shared]: SHARED LOCK taken (P3-T4 complete). implementer dispatched (sonnet) — base snapshot t7-base
- Task 7: implementer DONE_WITH_CONCERNS — 162 UI tests, full 1224+1 skipped, headless served, no process left (controller verified). Concerns: switching Signal radio resets hidden section inputs (as rule_n/max_minute already do); conflict caption also for confluence; trades table lacks Cycles/Overlap columns. Review dispatched (sonnet)
- Task 7: review (sonnet) ❌ Needs fixes — 2 Important: "Level kind" tab says "No bets" on SMT runs (kind None dropped by groupby); trades table lacks per-bet SMT cycles / Overlap (user needs them). Concerns 1–2 acceptable.
- Task 7: minor (deferred): MID_FORM_KEYS/SMT_FORM_KEYS tuples duplicate block keys (drift → KeyError); _timeframes capitalisation hack; no test that hidden-block defaults hash equal across signal switches
- Task 7: fix round 1 dispatched (resume implementer): both Important + folded polish (N=1 grammar, conflict caption only when >0 and per-signal wording, page title, radio help about reset, intrabar caption placement)
- Task 7: fix round 1 implementer DONE — 176 UI tests, full 1238+1 skipped; revert-checks fail the new tests. Scoped re-review dispatched (sonnet)
- Task 7: fix round 1/5 (2 Important + polish addressed, 0 open; snapshots t7-head..t7-fix1)
- Task 7: minor (deferred): st.set_page_config page_title still "PO3 backtest"; README "Reading the results" doesn't mention SMT cycles/Overlap columns or the no-level caption
- Task 7: complete (snapshots t7-base..t7-fix1, review clean after 1 fix round). SHARED LOCK released. ALL 7 TASKS COMPLETE — final review after plan 3 Task 5 (combined final review of both plans, shared tree).
- FINAL: combined whole-branch review of plans 2+3 dispatched (opus) — package review-final.diff in this workspace (t1-base..final-head)
- FINAL REVIEW (opus): "With fixes" — 0 Critical. 2 Important:
  - I1: on_chart ≡ forming_or_on_chart (a duplicate state); "still on chart only" is missing. On real data, 12 configs gave identical bets.
  - I2: no overlap-free significance figure (604/683 bets overlap).
  - Minors M1–M10, triaged in the final review.
- Final: Ruling: I1 → states are ("new", "forming", "carried", "on_chart").
  - carried = protected carry-over only (chart & ~forming); on_chart = any drawn line.
  - forming_or_on_chart is removed; the default stays forming.
  - Why: the spec's "on chart" definition made the old pair identical, and the owner asked for "forming / still on chart".
  - Cost if wrong: one rename/relabel.
- Final: Ruling: I2 → tiles for bets[~overlap] per sample, under the overlap warning, headed "First bet per SMT line only (independent)". Cost: none.
- Final: Ruling: fold these minors into the fix wave:
  - M1: breakdown by the longest fired cycle, as a new smt_cycle column;
  - M2: citation sweep;
  - M3: parity doc wording, plus a gapped-export test;
  - M4: mask comment;
  - M5: M/Q/Y warm-up help;
  - M7: symbol-table consistency test;
  - M8: min_corr ≤ number of correlates validation;
  - M9: UI help, columns and caption polish.
- Final: Ruling: keep deferred:
  - M6: the correlates involved per bet (needs an engine change);
  - M10: the size of backtest/ui_model and the DECIDERS table simplification;
  - all minors the reviewer marked "keep deferred".
- Final fix wave: implementer dispatched (opus) on final-fix-brief.md; base snapshot final-fix-base.
- Final fix wave: implementer DONE — 1320 passed + 1 skipped; I1 mutation evidence; smoke: 5m SMT states new 758 / forming 683 (604 overlap) / carried 690 (689 overlap; one W line all week) / on_chart 77 (1939 conflict); overlap-free forming: in n57 wr .509 be .532 p .68, holdout n22 wr .364 p .97. Scoped re-review dispatched (opus)
- Final fix wave: scoped re-review (opus) → "All findings addressed, no new Critical/Important breakage"; deviations (M5 per-asset count, M2 citations, describe_settings casing, README) accepted.
- Final: controller fixed the residual wording: "Carried over: one from an earlier window" (it was "the window before"; protected lines persist across several rollovers) in app, test and README; related app tests 13 passed. Full suite at final-fix-head: 1320 passed + 1 skipped (controller run).
- Final: Ruling: deferred — po3.py Pine citations ~17 lines stale (outside M2 scope); a session left running across this update keeps an old last_run (restart the app).
- PLANS 2+3 COMPLETE.
