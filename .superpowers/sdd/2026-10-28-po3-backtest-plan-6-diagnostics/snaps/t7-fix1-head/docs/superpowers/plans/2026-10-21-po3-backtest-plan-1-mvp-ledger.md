# SDD ledger — plan: docs/superpowers/plans/2026-10-21-po3-backtest-plan-1-mvp.md

Spec: docs/superpowers/specs/2026-10-21-polymarket-candle-backtest-design.md (reachable).

## Environment
- Repo C:\Users\aleksandarnikolaev\IdeaProjects\bot, branch main, no tracked files; everything is untracked.
- uv 0.13.4 at C:\Users\aleksandarnikolaev\AppData\Roaming\Python\Python39\Scripts\uv.exe (installed by the controller via `pip install --user uv`; not on PATH).
  Use: `export PATH="/c/Users/aleksandarnikolaev/AppData/Roaming/Python/Python39/Scripts:$PATH"` before running uv.
- Managed CPython 3.12.15 installed by uv.
- BASE/HEAD = file snapshots (snaptool.py snap/pkg), not commits.

## Setup rulings
- Ruling: no worktree, branch, commit, stash or push, by the controller or any agent. Work happens in place in the working tree; review packages diff file snapshots via `git diff --no-index` (read-only). — Owner rule ("git handled manually") outranks the skill's commit-based flow. — Cost if wrong: none to code; the owner commits manually at the end.
- Ruling: the implementer template step "Commit your work" is replaced with "Do NOT commit; leave files in the working tree". Reports list changed files instead of SHAs. — Same rule. — Cost if wrong: none.

## Pre-flight scan

| Rows | Produces → consumes | Finding |
|---|---|---|
| T1 → all | package `po3bt`, deps (incl. tzdata) | ok |
| T2 → T11 | ny_hour/ny_weekday/session_of/regime_of | ok |
| T3 → T4 → T6/T11 | load_1m frame (ts,o,h,l,c,v) → resample | ok |
| T5 → T6 | Market, slug_for, window_starts, parse_event, PolymarketClient | ok; default rps 40/80 = 80% of the limits |
| T6 → T11/T13/T14 | store.load_markets / load_prices (slug,t,p_up) | ok |
| T7 → T11 | fee_per_share, entry_price(points list), bet_result, break_even | ok |
| T8 → T9 | Band, bands_in, po3_series, dr_low_for, auto_mult | ok |
| T9 → T10 | per-TF frame (close_ts, dir, kind, mid, reason) | ok |
| T10 → T11 | decide → (dir, tfs, reason) | ok |
| T11 → T12 | bets columns | **conflict**: T12 `roi = pnl/(n·stake)`, but T11 has no `stake` column. `tfs` as a list is unhashable for T12 `breakdown(by="tfs")`. |
| T11 → T13 | BacktestSettings → runlog | ok |
| T13 proxy | proxy_disagreement(markets, df_1m) per regime | **gap**: regime_of needs the duration, which is not in the signature |
| T11 → T14 | synthetic cache for AppTest | **gap**: T14 reuses "the Task 11 synthetic cache", but T11 doesn't say where it lives |
| T1..T14 self-consistency | tests vs code, files created vs touched | each task's tests match its own interface text (values re-derived: T7 fees, T8 ladder 415.2493→243 / ×3→729, T9 bars, T12 Wilson 0.4524–0.6439, p≈0.2914) |

- Ruling: T11 bets include a `stake` column (float) and store `tfs` as a "+"-joined string sorted by TF length ("1m+3m+5m"). — T12 needs both; strings are hashable for groupby. — Cost if wrong: trivial rename.
- Ruling: T13 signature becomes `proxy_disagreement(markets: pd.DataFrame, df_1m: pd.DataFrame, duration: str) -> pd.DataFrame`. — regime_of needs the duration. — Cost if wrong: one param.
- Ruling: T11 puts its synthetic-cache builder in `tests/fixtures/synthetic_cache.py::build_synthetic_cache(cache_dir: Path) -> BacktestSettings`; T14 reuses it. — Avoids a duplicated fixture. — Cost if wrong: test-only refactor.

## Progress
- Task 1: dispatched implementer (sonnet), base snapshot t1-base
- Task 1: implementer DONE_WITH_CONCERNS (observations only: uv editable cache quirk after early sync; README streamlit cmd precedes app; .superpowers self-ignored). Review dispatched (sonnet) on review-t1.diff (t1-base..t1-head)
- Task 1: minor (deferred): no `.python-version` pin (requires-python >=3.12 only) — uv may pick 3.13+ elsewhere
- Task 1: minor (deferred): smoke test only asserts the version constant (by design)
- Task 1: complete (snapshots t1-base..t1-head, review clean)
- Task 2: Ruling: regime_of raises ValueError for durations other than 5m/15m/1h (plan silent) — fail loudly on an unsupported market rather than mislabel — cost if wrong: one branch
- Task 2: dispatched implementer (sonnet), base snapshot t2-base
- Task 2: implementer DONE (14/14 + smoke). Review dispatched on review-t2.diff (t2-base..t2-head)
- Task 2: review Approved with 1 Important (tests miss post-midnight wrap and end-exclusive boundaries) → fix round 1 sent to the implementer
- Task 2: minor (deferred): DEFAULT_SESSIONS is a mutable dict default (never mutated); degenerate start==end window matches nothing (undocumented); regime_of has three if branches (a mapping would be tidier); DST test asserts only ny_hour
- Task 2: fix round 1/5 (1 addressed, 0 open — post-midnight wrap and end-exclusive boundary tests; snapshots t2-head..t2-fix1)
- Task 2: minor (deferred): test_session_asia_wraps_midnight name covers only 19:00; 15:59/18:59 not parametrised
- Task 2: complete (snapshots t2-base..t2-fix1, review clean)
- Task 3: Ruling: load_1m gets a mocked-download unit test (range filter + cache hit = no second download) beyond the plan's parse-only tests — load_1m is non-trivial I/O logic the backtest depends on — cost if wrong: one extra test
- Task 3: Ruling: current-month data = daily zips cached per day + REST for today (not cached); complete months cached as monthly parquet; REST base https://data-api.binance.vision (public market-data mirror) — plan names only api.binance.com — cost if wrong: one URL constant
- Task 3: implementer DONE (25 passed; live smoke 32,397 rows). Concerns (observations): pre-listing days re-requested; empty monthly zip would be cached. Review dispatched on review-t3.diff
- Controller fix: snaptool ignored ANY dir named "data" (dropped src/po3bt/data, tests/data from packages); now only the top-level cache data/ is skipped. Earlier packages (T1, T2) had no data dirs, so they were unaffected.
- Task 3: minor (deferred): empty monthly zip cached permanently (binance.py:188, no `if not frame.empty` guard like the daily path); no negative caching for pre-listing days; isdigit() silently drops malformed rows; fixed temp filename (concurrent writers); daily/REST/today-not-cached paths untested; docstring nit; cache_dir must be Path
- Task 3: complete (snapshots t3-base..t3-head, review clean)
- Task 4: Ruling: resample raises ValueError for unknown TF; empty input → empty frame with exact columns ts,close_ts,open,high,low,close,volume,n_minutes — plan silent — cost if wrong: trivial
- Task 4: dispatched implementer (sonnet), base t4-base
- Task 4: implementer DONE (16/16, suite 41). Note for T10/T11: edge buckets are partial (n_minutes < full); decide() must use close_ts <= decision_ts so partial buckets are excluded. Review dispatched on review-t4.diff
- Task 4: minor (deferred): first/last skip NaN (Binance has none); unsorted input silently wrong (contract documented); empty-input test doesn't pin float dtypes via _empty_frame(); param TF test checks structure only; assign copies frame
- Task 4: complete (snapshots t4-base..t4-head, review clean)
- Task 5: Ruling: 1h window_starts = every UTC multiple of 3600 in [start,end) (NY offsets are whole hours, so every UTC top-of-hour is a NY top-of-hour; NY day 2026-11-01 → 25) — cost if wrong: none
- Task 5: Ruling: outcome = 1 iff closed and outcomePrices==["1","0"], 0 iff closed and ["0","1"], else -1; missing feeSchedule → rate 0, exponent 1, fees_enabled False — Global Constraints label rule — cost if wrong: small
- Task 5: Ruling: hourly slug hour = 12-hour clock, no leading zero, midnight "12am", noon "12pm" — matches the verified example "6am"; 12am/12pm not live-verified — cost if wrong: those 2 hours/day 404 → counted missing; Task 6 real smoke will reveal
- Task 5: dispatched implementer (sonnet), base t5-base
- Task 5: implementer DONE (50 new, suite 91). Ruling: "up to 5 tries" = first attempt + 5 retries with waits 1,2,4,8,16 (all five waits used) — matches the listed backoff sequence — cost if wrong: one extra attempt
- Task 5: review dispatched on review-t5.diff
- Task 5: review Needs fixes — 3 Important (malformed event crashes / untyped errors; limiter burst ~88% > 80%; ChunkedEncodingError not retried) → fix round 1 sent to implementer
- Task 5: Ruling: Global Constraint "Up iff ["1","0"]; anything else unresolved" is read as "anything other than a closed ["1","0"] (Up) or closed ["0","1"] (Down) is unresolved" — a literal reading would mark every Down market unresolved, which contradicts the spec's labels — cost if wrong: none
- Task 5: minor (deferred): label tests don't pin closed=False/None with ["0","1"] → -1 or near-extreme prices; limiter defaults 40/80 and retry-consumes-token not asserted; rate<=0 ZeroDivisionError; Retry-After ignored; events[0]/payload["history"] shape assumptions → KeyError not FetchError; test reads a private attr
- Task 6: Ruling (carry into dispatch): sync must RE-FETCH slugs stored with outcome -1 whose end_ts is in the past (an early unresolved record must not be frozen forever); skip only resolved slugs — reviewer's downstream note on T5 — cost if wrong: unresolved markets permanently missing from backtests
- Task 5: fix round 1/5 (3 addressed, 0 open — MalformedEvent + total _outcome; limiter no burst; Chunked/ContentDecodingError retried; snapshots t5-head..t5-fix1)
- Task 5: minor (deferred): OverflowError on 309+ digit numbers not caught; outcomePrices non-list shapes ('"10"', dict, [true,false]) can label 1 (require isinstance list); limiter exactly at 80% (zero margin); parse_event non-dict event → raw AttributeError; fetch_* raw KeyError on unexpected 200 shape; feesEnabled "false" string → True; TooManyRedirects/InvalidURL escape raw
- Task 5: complete (snapshots t5-base..t5-fix1, 1 fix round)
- Task 6: Ruling: SyncReport gains `malformed: int = 0` (MalformedEvent → skip + count); an exhausted FetchError aborts the sync after flushing what is written (rerun resumes) — Review Focus 5 — cost if wrong: one field
- Task 6: Ruling: cache dir = CLI --cache-dir, default env PO3BT_CACHE else ./data (same as T14); CLI dates are UTC YYYY-MM-DD at 00:00Z, end exclusive — cost if wrong: trivial
- Task 6: Ruling: live smoke also runs btc 1h for 2026-10-20 (expect fetched 24, missing 0) to verify the 12am/12pm hourly slug ruling — cost if wrong: none
- Task 6: dispatched implementer (sonnet), base t6-base
- Task 6: implementer session died (transient API DNS error ENOTFOUND) before the suite/smokes; network re-verified OK; resumed the same implementer
- Task 6: implementer DONE (23 new, suite 162). Live smoke: btc 5m 2026-10-20 fetched 288/missing 0; btc 1h fetched 24/missing 0 (12am/12pm slugs verified live); rerun skipped 24. Review dispatched on review-t6.diff
- Task 6: review Approved with 2 Important (atomic write not pinned by a discriminating test; prices-before-markets order untested) → fix round 1 sent to implementer
- Task 6: minor (deferred): resolved market with EMPTY price history stored as final and never repaired (not surfaced in SyncReport) — consider no_prices count; very recent windows can keep a short post-window price tail; prices.parquet not sorted by (slug,t); no progress output on long syncs; orphan prices possible between the two saves (benign: consumers join on markets); CLI doesn't print stored markets/prices row counts; fetch_prices raw KeyError (T5)
- Task 6: fix round 1/5 (2 addressed, 0 open — discriminating atomic-write tests + save-order crash tests; snapshots t6-head..t6-fix1)
- Task 6: minor (deferred): save-crash tests only cover a single flush (no crash after an earlier successful batch)
- Task 6: complete (snapshots t6-base..t6-fix1, 1 fix round)
- Task 7: Ruling: entry_price uses the point with the greatest t <= decision_ts (points may be unsorted); stale iff decision_ts - t > max_age; Up = p, Down = 1 - p; then + premium, then min(cap); a resulting price <= 0 returns None — plan silent on ordering/edges — cost if wrong: trivial
- Task 7: dispatched implementer (sonnet), base t7-base
- Task 7: implementer DONE (24 new, suite 189). Review dispatched on review-t7.diff
- Task 7: minor (deferred): duplicate-t tie depends on input order; NaN p passes through (use `not price > 0`); win/loss tests mirror the formula instead of literals 9.65/-10.35; no Down-side cap test; float timestamps untested
- Task 7: complete (snapshots t7-base..t7-head, review clean)
- Task 8: Ruling: Pine semantics to port — ta.atr(14) = ta.rma(ta.tr(true), 14): bar 0 TR = high−low; RMA seeded with SMA of the first 14 TRs (na for bars 0..12), then alpha 1/14; atr_smooth = ta.sma(atr,5) (na until 5 non-na ATRs) → nz → 0; mult = auto_mult(close) per bar; calc_price = close·mult (no spot/metals); bands_in dedups the shared RH/RL boundary line (one RHRL band per k·D) — needed for exact parity — cost if wrong: Auto PO3 tier differs in the first ~18 bars only
- Task 8: dispatched implementer (sonnet), base t8-base
- Task 8: implementer DONE (55 new, suite 244; po3_series 0.215 s on 260k bars). Ruling (correcting my own T8 ruling): RMA step must be Pine's literal `alpha*src + (1-alpha)*prev` (not `prev + (src-prev)/n`) for bit-exact TradingView parity — cost if wrong: ~1 ulp drift near ladder thresholds. Sent to implementer before review.
- Task 8: note for T9/T11: po3_series returns po3 only; dr_low_for must use the same per-bar auto_mult(close); mintick default 0.01 (irrelevant for crypto ≥ $1: min_dr_ticks = 0.05)
- Task 8: RMA correction applied (Pine literal form; 55/244 pass). Review dispatched (opus) on review-t8.diff
- Task 8: minor (deferred): RMA seed uses Python 3.12 compensated sum() vs naive loop (ulp-level; also drop "bit-for-bit" wording); bands_in grid uses dr_low + k·D instead of a fresh (partition·po3)/mult per range (ulp drift for sub-$1 symbols only); no test pins tf_factor≠1 (3600 s → 729) or mult≠1 plumbing in po3_series; NaN TR poisons ATR permanently (Pine re-seeds)
- Task 8: NOTE FOR PLAN 2 PARITY: ATR depends on history start — skip a warm-up of a few hundred bars (seed weight (13/14)^n) or start at TradingView's first bar; pass the real mintick per symbol
- Task 8: complete (snapshots t8-base..t8-head, review clean)
- Task 9: Ruling: mid_reaction_series output columns close_ts:int64, dir:int64 (0 when none), kind:str|None, mid:float (NaN when none), reason:str; per bar i≥1 the grid comes from bar i−1 (mult = auto_mult(prev_close), D = po3[i−1]/mult, dr_low = dr_low_for(prev_close, po3[i−1], mult)); a plain per-bar loop is acceptable for the MVP — cost if wrong: perf only
- Task 9: dispatched implementer (sonnet), base t9-base
- Task 9: implementer DONE (31 new, suite 275; 2.2 s / 100k bars). Review dispatched on review-t9.diff
- Task 9: minor (deferred): grid close[i-1] vs close[i] not pinned by a test (only matters across an auto_mult tier); from-below / inside_band / touch=band boundary cases untested (mutations survive); no series conflict-row test; __post_init__ lacks -> None; equidistant tie → lower mid (undocumented)
- Task 9: complete (snapshots t9-base..t9-head, review clean)
- Task 10: Ruling: per TF take last = last bar with close_ts <= decision_ts. MISSING if no such bar or last.close_ts <= decision_ts - window_secs - tf_secs; STALE (= not fired) if last.close_ts <= decision_ts - window_secs; else FRESH and dir != 0 → fired. no_data iff EVERY TF is missing. Non-signal results return (0, [], reason). tfs_fired sorted by TF seconds. Lookup via np.searchsorted — plan text "no bar for any TF" + stale-vs-gap distinction (a 1h TF on a 5m market is usually stale, not missing) — cost if wrong: no_data vs none counts shift
- Task 10: dispatched implementer (sonnet), base t10-base
- Task 10: implementer DONE_WITH_CONCERNS (perf: 70k×5 TFs = 13.6 s, pandas column access dominates). Ruling: add prepare(per_tf) + decide_arrays(arrays,...); decide() keeps the plan interface as a wrapper; T11 uses prepare once + decide_arrays per window — cost if wrong: none (additive API)
- Task 10: prepare/decide_arrays added (45 tests, suite 320; 70k×5 TFs 0.48 s). Review dispatched on review-t10.diff
- Task 10: minor (deferred): pytest.raises(match="n") vacuous; reuse/agreement test tautological without literal expectations; single-line docstrings on prepare/decide_arrays (owner prefers none); sorted-close_ts precondition undocumented; TfArrays alias unused in prepare signature
- Task 10: complete (snapshots t10-base..t10-head, review clean)
- Task 11: Ruling: warm-up = 300 × max(tf_secs of s.tfs) seconds of 1m data before start_ts (ATR seed weight negligible); asset→symbol btc→BTCUSDT, eth→ETHUSDT, sol→SOLUSDT
- Task 11: Ruling: per-window order: unresolved → decide (none/conflict/no_data counted) → signal counted → filters (session/hour/weekday on t0) → entry_price (None → no_price) → entry > s.price_cap → above_cap → bet. entry_price clamp cap stays 0.99 (Global Constraint); s.price_cap is the user's skip threshold — spec §7 vs Global Constraints both satisfied
- Task 11: Ruling: bet kind/mid taken from the LARGEST fired TF; tfs column "+"-joined in TF-seconds order; stake column; won = (dir=+1 & outcome=1) or (dir=-1 & outcome=0); session None → "none"
- Task 11: Ruling: lookahead test = run, then perturb every 1m row with ts >= t0 of a chosen bet, rerun, assert that bet's decision fields (dir, tfs, kind, mid, entry) unchanged; TF bars may be computed once over the full range because a bar with close_ts <= t0 only contains minutes < t0 and po3/mid_reaction are causal
- Task 11: dispatched implementer (sonnet), base t11-base
- Task 11: implementer DONE (74 new, suite 394; 6-month BTC 5m 1 TF = 10.6 s). Added pythonpath=["tests"] in pyproject for fixture imports. Review dispatched (opus) on review-t11.diff
- OWNER REQUEST (mid-run): a hung background pytest left by the T11 implementer (uv 49124 / python 42732, 40872, started 17:22) locked files the owner was moving → controller killed it. Owner had moved .git into bot/bot (a fresh empty repo, GitHub remote, no commits); per owner's choice the controller moved it back to bot/.git and removed the empty bot/bot. Repo-local identity set: user.name "Aleksandar Nikolaev Kovachev", user.email 18664824+AleksandarKovachev@users.noreply.github.com, credential.https://github.com.username AleksandarKovachev (owner-approved). GitHub remote currently has no branches.
- Task 11: review (opus) Needs fixes — 1 Important (no test with outcome 0: label-ignoring mutations pass) → fix round 1 sent to implementer (foreground tests only)
- Task 11: minor (deferred): holdout boundary not pinned (>= vs > survives); lookahead guard only on po3=81 (add Auto to the parametrize); bar lookup duplicated between backtest.py:100 and combine.py:105 (return bar index from decide_arrays or assert); wrong comment test_backtest.py:138 (holdout starts 15:12Z); 0.99 clamp means above_cap never fires at default price_cap and clamped near-certain quotes are bought below modelled cost (spec decision); settings_hash doesn't normalise 10 vs 10.0 or tfs order (inflates "configurations tried")
- Task 11: fix round 1/5 (1 addressed, 0 open — outcome-0 label test; snapshots t11-head..t11-fix1)
- Task 11: complete (snapshots t11-base..t11-fix1, 1 fix round)
- Task 12: Ruling: roi = pnl / stake.sum() (bets carry a stake column); max_drawdown = max(peak − equity) on cumulative pnl in start_ts order starting from 0; longest_losing_streak in start_ts order; empty → n 0, wins 0, rates/p/CI/break_even/avg_entry/roi NaN, pnl 0.0, max_drawdown 0.0, streak 0; breakdown returns a DataFrame with column `by` + the summary keys, sorted by group; entry buckets half-open [lo, hi): "<0.50","0.50-0.52","0.52-0.55","0.55-0.60",">=0.60"; Wilson z = 1.959963984540054 — plan silent on these details — cost if wrong: display only
- Task 12: dispatched implementer (sonnet), base t12-base
- Task 12: implementer DONE (38 new, suite 433). Ruling: breakdown groups sort by natural value (entry buckets cheapest→dearest, hour/weekday numeric) rather than alphabetically — more readable, "sorted by group" ambiguous — cost if wrong: display order. Review dispatched on review-t12.diff
- Task 12: review Approved with 1 Important (unsorted-drawdown test non-discriminating: both orders give 7.0) → fix round 1 sent to implementer
- Task 12: minor (deferred): stake.sum()==0 → RuntimeWarning (unreachable); split_summary/equity_curve KeyError on column-less frame; breakdown drops NaN group keys silently (groupby dropna); binomtest if break_even > 1 (unreachable under 0.99 cap)
- Task 12: fix round 1/5 (1 addressed, 0 open — discriminating drawdown-order test; snapshots t12-head..t12-fix1)
- Task 12: minor (deferred): order tests don't catch a DESCENDING sort (fixture gives the same result reversed)
- Task 12: complete (snapshots t12-base..t12-fix1, 1 fix round)
- Task 13: Ruling: proxy direction = Up iff close(last 1m in window) >= open(first 1m in window) (same tie rule as Polymarket "≥ → Up"); only resolved markets with every minute of the window present; output sorted by regime; runlog JSONL with NaN → null, timestamp UTC ISO, settings serialised the same way settings_hash canonicalises them; missing log file → count 0 — plan silent — cost if wrong: report-only
- Task 13: dispatched implementer (sonnet), base t13-base
- Task 13: implementer DONE (23 new, suite 456). Ruling: accept BacktestSettings.canonical_json() added to settings.py (one canonical serialisation for hash + log, as my T13 ruling asked) — cost if wrong: none. Review dispatched on review-t13.diff
- Task 13: review Approved with 1 Important (tie-rule test symmetric: passes under `>`) → fix round 1 sent to implementer
- Task 13: minor (deferred): duplicate-ts comment overclaims (duplicate + missing minute keeps the count); count_tried TypeError on a non-str hash; _json_safe numpy/tuple/inf branches and the `not complete.any()` guard untested, no direct canonical_json test; append not robust to a torn last line; NaN in settings makes append raise
- Task 13: fix round 1/5 (1 addressed, 0 open — asymmetric tie tests; snapshots t13-head..t13-fix1)
- Task 13: complete (snapshots t13-base..t13-fix1, 1 fix round)
- Task 14: Ruling: run log at cache_dir/runs/runs.jsonl; app defaults = btc, 5m, last 7 full UTC days, tfs ("5m",), Auto PO3; TF multiselect limited to TFs <= market duration; sync runs inline behind a spinner with a duration warning; drill-down = plotly candlestick of 1m bars ±60 min around the trade with the chosen TF's bands (bands_in around the trade's price range) and decision/entry markers; AppTest drives the synthetic cache (2025-01) by setting the date inputs + po3=81 (build_synthetic_cache's settings) — plan leaves UI detail to the builder — cost if wrong: UI only
- Task 14: dispatched implementer (sonnet), base t14-base
- Task 14: implementer DONE_WITH_CONCERNS (67 new incl. test_ui_model.py, suite 524; headless start OK). Concerns: selectbox not row-click; UTC-day dates; drill-down warm-up 300 bars; entry marker at Binance price; streamlit unpinned (lock 1.66). Review dispatched on review-t14.diff
- Task 14: review Needs fixes — 1 Important (proxy_table load end + WINDOW_S pulls today's partial day via REST: Run fails offline with a warm cache; extra REST per settings hash) → fix round 1 sent to implementer (bounded load + separately cached proxy + offline test)
- Task 14: minor (deferred): holdout formula duplicated (ui_model.holdout_from vs backtest.py:69); once-per-Run log append not pinned by a rerun test; RequestException branches untested; stale results shown after a Sync (last_run in session_state); no max_value on date inputs (far-future sync loops); empty band kinds accepted (Run can never signal); drill-down caption printed even when >80 bands suppressed / highlight only meaningful for the largest TF; Sync doesn't prefetch the warm-up window; streamlit unpinned in pyproject (needs >= the version providing width="stretch"/on_click="ignore"; lock 1.66)
- Task 14: fix round 1/5 (1 addressed, 0 open — bounded proxy load + separate proxy cache + offline test; snapshots t14-head..t14-fix1)
- Task 14: minor (deferred): no test that cached_proxy recomputes on a data-stamp change; Binance candle files not in the cache stamp (pre-existing)
- Task 14: complete (snapshots t14-base..t14-fix1, 1 fix round)
- ALL 14 TASKS COMPLETE. Final whole-project review next.
- FINAL REVIEW (opus): Ready "With fixes" — 1 Critical (missing feeSchedule / null feesEnabled → zero fee), 5 Important (bad slug blocks sync; sequential sync no progress; count_tried exact-range only; coverage gaps invisible; no real-data run yet), minors triaged.
- Final: Ruling: C1 → Market.fee_known + strict feesEnabled parse; fee_unknown windows skipped+counted; SyncReport fee_unknown/fee_suspect; old caches without fee_known raise a clear "re-sync" error (no real caches exist yet) — reviewer's Critical — cost if wrong: a few markets excluded
- Final: Ruling: I1 → PermanentFetchError (non-429 4xx + bad 200 shape) skipped per slug and counted `failed`; only exhausted retries abort — overrides my T6 ruling (reviewer disagreed, correctly)
- Final: Ruling: I2 → ThreadPoolExecutor (8 workers) sharing the token buckets; default limits lowered to 70% (35/70 rps); progress callback + CLI/UI progress
- Final: Ruling: I3 → count distinct config_key (settings minus start/end/holdout_frac) over runs with same asset+duration whose range OVERLAPS; run log moved out of the market cache to PO3BT_RUNLOG default <repo>/runs/runs.jsonl (git-ignored) — overrides my T14 ruling (reviewer disagreed)
- Final: Ruling: I4 → counts expected/missing via window_starts; UI coverage % + warning < 98%
- Final: Ruling: I5 (real-data run) → done by the fixer as a smoke run into ./data (btc 5m + 1h, last 7 days) and reported, not judged
- Final: Ruling: cheap folds → README, streamlit>=1.66, .python-version, clear last_run after Sync, Auto-PO3 prefix-invariance test, breakdown multiple-testing caption. All other minors stay deferred per the reviewer's triage.
- Final fix wave: implementer dispatched (opus) on final-fix-brief.md; base snapshot final-fix-base; report → final-fix-report.md
- Final fix wave: implementer DONE_WITH_CONCERNS — 609 passed; mutations C1/I1 verified; smoke run into ./data btc 2026-10-14..21: 5m 2016 mkts / 1h 168, 0 failed/fee_unknown/fee_suspect, coverage 100%, 5m proxy disagreement 15.5%, 1h 0.0%.
- Final: Ruling: sync throughput ~26-33 slugs/s (70k ≈ 35-45 min) accepted; keep 70% limits for 429 margin — spec's 25-35 min is a target, not a constraint — cost if wrong: first long sync ~10 min slower
- Final: Ruling: feeSchedule present but rate missing/null/non-numeric → fee_unknown (same class as C1) — resumed the fix implementer for it within the same wave — cost if wrong: such markets excluded instead of priced
- Final: Ruling (fixer's calls accepted): fee-unknown stored as rate/exponent None; fee_suspect excludes fee-unknown; expected counts distinct slugs (DST hour once); on exhausted retries only slugs before the failing one are flushed; prefix-invariance cut at bet open
- Final fix wave addendum: feeSchedule rate/exponent missing/null/non-numeric → fee_unknown; 627 passed
- Final fix wave: scoped re-review dispatched (opus) on review-final-fix.diff (final-fix-base..final-fix-head)
- Final fix wave: scoped re-review (opus) → "All findings addressed, no new Critical/Important breakage". Minors only.
- Final: controller fixed residual minors directly: fee_unknown wording ("no usable feeSchedule"); fee_warning → sync_warning, now also warns on failed > 0 (systemic 403 case); progress(0, 0) when nothing to fetch + UI bar guard; test_runlog nit. 630 passed (foreground).
- Final: Ruling: deferred to Plan 2 (non-blocking): futures list holds O(todo) results (~100 MB at 70k); Ctrl+C during submit waits for queued fetches; Streamlit rerun mid-sync stops after flush without a message; runlog default path assumes editable install (parents[3]); prices-history NaN/out-of-range p not rejected (pre-existing); negative fee rate/exponent accepted; ./data rows synced before the rate/exponent addendum not re-validated (6 live probes all fine). Plus the original final-review minors: band-level conflicts counted as no_signal; spec §8 "assumed 0.51" column; Auto-tier grid parity (Plan 2); regime from hard-coded cutovers vs resolutionSource; 0.99 clamp must change for mode 2.
- PLAN 1 COMPLETE. Ledger copied to docs/superpowers/plans/2026-10-21-po3-backtest-plan-1-mvp-ledger.md before deleting the workspace.
