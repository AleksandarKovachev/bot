# Task 5 report: finder job, CLI, end-to-end fixture

Files created: src/po3bt/search/job.py, src/po3bt/search/__main__.py,
tests/fixtures/finder_cache.py, tests/search/test_finder_cli.py. Nothing else touched.

## Results (workers=1, seed 0, fixture 28 days BTC 5m, budget 12)
Random walk: 8.3 s. verdict no_edge (failed: OOS edge <= 0, p_boot >= 0.05, edge at +1c <= 0,
positive in <60% of folds). 4 folds, picks on folds 2 and 3: mid config 14f6dbdf (no-none|0.52),
then mean reversion n=3 (Asia|0.52). Recommendation mean_reversion n=3 Asia|0.52 (n=2070, edge -0.009).
Walk-forward OOS: n=234, edge -0.062, p_boot 1.0.

Momentum edge (persistence 0.7): 8.2 s. verdict pre_holdout_pass, failed []. Both picks and the
recommendation are momentum n=1 (2b6ad444; filters no-none|0.52 and Asia|0.52). Recommendation: n=2070,
edge +0.194, edge at +1c +0.184, 4/4 folds positive. Walk-forward OOS n=1944, edge +0.184, p_boot 0.0.
reveal_holdout -> tradeable.

Tests: tests/search/test_finder_cli.py 7 passed (~58 s). Next-quote fill got prices (bets exist).

## Findings
- First fixture draft gave every 1m step the window's sign, so the drift baseline (last 1m candle
  vs ohlc4) was identical to momentum n=1 and was recommended instead, failing the exemption. Fixed in
  the fixture, not the verdict: 1m steps are now noisy (window drift 0.5*STEP plus N(0, STEP) noise,
  resampled until the window's net sign is the intended one). Persistence stays 0.7.
- CLI has an extra optional --runs-root (default REPO_DIR/runs) because the bets cache lives under it;
  the subprocess test passes a tmp one. job.py imports report._write_json (private) as the atomic writer.
- run_finder calls reporter.finish("done").

## Suite
tests/search: 134 passed, 1 failed: test_finder_evaluate.py::test_walk_forward_is_fast_on_many_candidates
(timing assertion in a file I do not own; the machine was heavily loaded, the run took 22 min).

Full suite: not completed. It ran over 2.5 h without finishing (the machine is under load from parallel work) and I stopped it. Not verified: the rest of the suite beyond tests/search.

## Fix round 1
- report.py: `_baselines` now builds each baseline's `oos` per test fold with a pick, on that pick's filter
  (`apply_filter` + `FILTERS` entry), from the unfiltered pre-holdout bets; folds without a pick are skipped.
  Pre-holdout rows and the exemption rule are unchanged. `_write_json` renamed to public `write_json`.
- test_finder_report.py: 3 new tests (baseline unfiltered-better but same-filter-worse passes; baseline
  better on the same filter fails; folds without a pick excluded).
- job.py: coverage message floors to one decimal (94.96% -> "94.9%"); `effective_start` ValueError is now a
  FinderError (CLI exit 1).
- test_finder_cli.py: momentum test parametrized over seeds 0-3 (recommendation momentum n=1,
  pre_holdout_pass, tradeable after reveal on a copy of the run dir), random walk over seeds 0 and 1,
  recommendation_row read, no runs/ dir on coverage failure, recording-reporter step sequence,
  coverage floor, regime FinderError, in-process main() exit 1 and exit 2 (job failed).
- Result: all four momentum seeds pass with no verdict or fixture change. tests/search: 151 passed (150 s).
  Full suite not run, as instructed.
