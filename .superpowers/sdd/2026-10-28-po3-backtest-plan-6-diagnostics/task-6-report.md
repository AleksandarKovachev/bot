# Task 6 report (profiles and gates) + part 5b (finder report.md)

Status: done. `tests/search` 188 passed; the rest of the suite (`--ignore=tests/search`) passes too.

## Design
- spec: `PROFILES`, `FinderSpec.profile` (last, validated; old JSON without it loads as balanced).
- space: `filters_for(profile)` (10/20/10), `FILTERS = filters_for("balanced")`, `BASELINE_FILTER` (all|0.99). Sampled gates per brief (trend/vol on every family; min_strength and first_touch p=0.5 only for mid and confluence). Fixed and baseline configs keep gates off.
- evaluate: `Z_ONE_SIDED_99`, `Z_AGGRESSIVE`; `_score_from(n, wins, be_sum, pnl, profile)` is the single formula used by `score`, `walk_forward` and `recommend`. `-inf` is skipped in `_best_of`, so an aggressive candidate below the bound on every fold is never picked and the result is `no_edge`. `min_bets_factor`, `candidates(..., filters=None, profile)`, `baseline_candidates(bets_by_hash, settings_by_hash, holdout)`.
- Baseline plumbing: `build_report(..., baseline_cands=None)`. `run_finder` passes `baseline_candidates(...)`, which is every baseline on all|0.99, whatever the profile. If it is omitted, they are taken from `cands`. Both sets are pre-holdout checked. The like-for-like OOS logic is unchanged. All profile filter ids are a subset of FILTERS, so `_FILTERS_BY_ID` covers them (tested).
- Aggressive candidates scored -inf are left off the leaderboard (and the Holm family).
- report: `"profile"` key; `verdict_banner` (kept in report.py, for view.py to re-export); `write_finder_markdown(run_dir, report)` (atomic write, creates the dir, same replace-retry as `write_json`; pipes in cells are escaped). Called from `run_finder` after report.json and from `reveal_holdout` after the rewrite. The verdict is unchanged for every profile.

## Fixture (coordinator request)
`tests/fixtures/finder_cache.py` gained `_early_candles`: 7 days of 1m candles before the existing 26 h, from a separate RNG stream (seed+10000) and ending at START_PRICE. With `WARMUP_S` that is 8+ days before START_TS, and it adds a 2024-12 parquet. The main walk is untouched. Verdicts and recommendations for noise and momentum, seeds 0-3, balanced, are byte-identical before and after (`diff` of the full printed lines: SAME). Before and after, my sampled gates were already in place, and the original expectations (noise no_edge, momentum pre_holdout_pass with the same hash) hold.

## E2E (momentum seed 0, noise seed 0, one seed per profile)
- balanced momentum 0-3: pre_holdout_pass, momentum n=1 (hash 2b6ad444...), e.g. filter Asia|0.52.
- conservative: momentum seed 0 pre_holdout_pass, 2b6ad444...|Asia|0.52; noise 0 no_edge (baselines beat it); 9 baselines.
- aggressive: momentum seed 0 pre_holdout_pass, 2b6ad444...|all|0.60; noise 0 no_edge with "no candidate had enough bets" (no pick at -inf).
- Balanced noise seeds 0-3 are all no_edge.

## Tests added
spec (profiles, validation, JSON without profile); space (filters_for sizes/caps, subset of balanced, gates only on A families, fixed gates off); evaluate (three scores on hand-made bets, aggressive -inf, factor 2, conservative doubling in walk_forward and recommend, aggressive no pick, aggressive highest PnL, candidates by profile, baseline_candidates; the reference-loop equivalence and the speed guard are parametrized over all profiles); report (profile key, aggressive no_edge, conservative 9-style baselines on all|0.99 even with caps {0.55, 0.52}, a baseline beating on the same filter still fails, holdout bets in baseline_cands rejected, banner strings, markdown section order / verdict text / escaped pipes / no_edge / dir with spaces / rewritten on reveal); cli (per-profile momentum e2e, report.md written).

## Concerns
- Part 5b is implemented only for the finder; the backtest `run_report` part of Task 5 is not mine.
- A leaderboard that excludes -inf candidates can be empty in aggressive runs; consumers (UI) must tolerate that (the recommendation is None then anyway).

## Fix round 1
- Holm now runs over every candidate with bets, for every profile; only the leaderboard order drops -inf candidates. Test: aggressive p_holm equals balanced p_holm on the shared rows.
- One message for no recommendation: `report.NO_ELIGIBLE` = "no eligible candidate (too few bets or below the profile's bound)"; pinned tests updated.
- `min_strength` draw: outside_band forces 0.0; inside_band draws {0, 0.25, 0.5}; beyond_mid and any keep all four (strength is unbounded there). Test per close rule.
- Warm-up pinned: gated baseline and mid configs (trend, vol, min_strength) run through `run_backtest` on the fixture cache with bets and no network (tests/search/test_finder_cli.py).
- `_fmt` uses fixed formats (int with thousands separator, money 2 decimals, percent, p 3 decimals).
- Style: space.py blank lines, import order, long lines in job.py and tests.
- `spec.check_profile` is the one profile check (spec, space, evaluate); PROFILE_NOTES caps come from PROFILE_CAPS; exact Profile line asserted; `baseline_cands` is now required in `build_report` (job.py and tests updated).
- `tests/search`: 223 passed (before the last edit to one assertion line in test_finder_report.py, which was rerun below).
