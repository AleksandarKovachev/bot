# Diagnostics, health checks, run reports and finder profiles — design

Date: 2026-10-28. Builds on `2026-10-28-honest-sim-and-strategy-finder-design.md` (Plans 4 and 5).

- *(owner)* marks the owner's asks; the rest is the designer's call.
- *(owner, 2026-10-28)* The owner asked for three things:
  - logs and reports that make gaps and improvement areas easy to see;
  - aggressive, balanced and conservative strategies, "but good, quality results";
  - an understanding of how the algorithm could be improved.

## Why

A run reports PnL and a few breakdowns. It does not answer the questions that decide what to
do next:

- Does the signal know the direction at all, ignoring prices?
- Does it know more than the market price already says?
- Under which conditions, if any, does it know more?
- Does it predict a later window rather than the next one?
- Is the run itself trustworthy?

The October episode was a stale-quote leak that a health check would have flagged:
- "prices predate the decision";
- "results mix resolution rules".

## Goals

1. **Signal diagnostics:**
   - direction accuracy without prices;
   - excess over the market price at the fill;
   - condition breakdowns with automatic flags, corrected for multiple comparisons;
   - a horizon check (windows 1, 2 and 3 ahead).
2. **Health checks on every run:** a ranked list of errors, warnings and notes on the
   page, with the same list in the report.
3. **A Markdown report per backtest run and per finder run**, in `runs/reports/`, so runs
   can be compared over time.
4. **Finder profiles** *(owner)*: conservative, balanced and aggressive.
   - They change how candidates are selected and which filters are searched.
   - The verdict checks are identical for every profile.
5. **New signal gates the backtester can apply and the finder can search.** They encode the
   most plausible improvements:
   - trend alignment;
   - volatility regime;
   - reaction strength;
   - first touch only.

## Non-goals

- Variable staking, and martingale in particular (anti-goal, as before).
- Betting on windows further ahead. The horizon is a diagnostic only.
- Machine-learning models. The gates are interpretable rules the finder validates.

## Anti-goals

- A profile that loosens the verdict. "Aggressive" means more trades, never weaker evidence.
- A diagnostic flag without a multiple-comparison correction.
- A feature that reads data at or after the decision.

## Design

### A. Bet features (causal, per bet)

`stats/features.py` computes, for each bet, from 1m candles with `ts < decision_ts` only:

- **`vol_pct`.** ATR(14) / close on the bars of the market's duration that closed by the
  decision. It is ranked against the previous 2,016 such values (7 days of 5m, or the same
  count on other durations) and gives a percentile in [0, 1].
  - `vol_bucket` is `low` (< 1/3), `mid` or `high` (≥ 2/3). Without enough history it is
    `unknown`.
- **`htf_trend`.** The sign of the close of the last 1h bar closed by the decision minus the
  close 12 bars earlier.
  - `trend_rel` is `with` (same sign as the bet), `against` or `flat` (zero or no history).
- **`strength`** (mid-reaction bets only, otherwise NaN): |close − band.mid| / (band.hi − band.mid)
  of the signal bar. The mid reaction records it as a new `strength` column of its series.
- **`first_touch`.** True when no signal on the same `mid` and direction fired in the 3
  windows before.

### B. Signal gates (settings, backtest, finder)

`BacktestSettings` gains these fields:

- `trend_filter: str = "off"`: one of `off`, `with`, `against`;
- `vol_filter: str = "off"`: one of `off`, `low`, `mid`, `high`;
- `min_strength: float = 0.0`;
- `first_touch_only: bool = False`.

How a gate applies:

- A gate runs after the decision and before pricing.
- A gated window counts `gated`. It is a new outcome count, added to the invariant.
- `min_strength > 0` and `first_touch_only` apply to mid-reaction bets (A, or confluence's
  A). On other signals they are ignored.
- The features come from §A's functions, so the backtest and the diagnostics agree by
  construction.
- The lookahead guard covers every gate.

### C. Diagnostics

`stats/diagnostics.py` turns the bets plus their features into tables:

- **Accuracy:** n, hit rate and its two-sided binomial p against 0.5, then
  `excess = hit rate − mean(entry)`, which is the edge before fees, with its day-block
  bootstrap CI.
  - Reading: hit ≈ 0.5 means the signal has no information. Hit > 0.5 with excess ≤ 0 means
    the market already prices it.
- **Condition breakdowns** over `vol_bucket`, `trend_rel`, strength terciles, `first_touch`,
  `session`, `hour`, `weekday`, `kind`, `tfs` and `regime`. Each group gets:
  - n, hit rate and excess;
  - the binomial p of its hit rate against the pooled hit rate of the other groups;
  - Benjamini-Hochberg q over all groups of all conditions.

  A group is **flagged** when q < 0.10 and n ≥ 100.
- **Horizon:** for k = 1, 2, 3, the hit rate of the bet's direction against the stored
  outcome of the market that opens at `t0 + (k − 1)·window`. A missing market is skipped.

### D. Health checks

`stats/health.py` has `health_checks(...) -> list[Check]`, where
`Check(level: "error" | "warning" | "info", code: str, message: str)`. They are ordered
errors first. The checks and their thresholds:

- **Coverage:** < 95% is an error. Any month < 80% is a warning.
- **`fill == "last_quote"`:** error.
- **Fill delay:** more than 20% of bets with `entry_delay_s > 60` is a warning.
- **Lost signals:** `(no_price + no_fill + no_trades) / signals > 10%` is a warning.
- **Few big wins:** PnL without the 10 best bets ≤ 0 while the total PnL > 0 is a warning.
- **Clustered bets:** more than 20% of bets repeat a level and side within 3 windows (info).
  If the first-bet-per-run edge has the opposite sign to the full edge, that is a warning.
- **Mixed resolution rules** in one run: warning.
- **Too few bets:** n < 200 is a warning.
- **Significance only from clustering:** binomial p < 0.05 while `p_boot` ≥ 0.05 is a
  warning.
- **Small holdout:** holdout n < 50 is a warning.
- **`fee_unknown` > 0:** warning. **`unresolved` > 0:** info.
- **A flagged diagnostics group:** info, "worth a gate".

### E. Run reports

`stats/run_report.py` writes `runs/reports/<UTC stamp>-<asset>-<duration>-<hash8>.md`. It
holds:

- the settings description and the range;
- the in-sample, holdout and all-bets summaries;
- the health checks;
- the accuracy, flagged groups and horizon tables;
- the breakdowns;
- the coverage by month.

Every backtest run writes one, and the run-log line gets its path. The finder writes
`run_dir/report.md` from `report.json` (verdict, leaderboard, walk-forward, baselines).

### F. Finder profiles

`FinderSpec.profile: str = "balanced"` takes `conservative`, `balanced` or `aggressive`.

| | Conservative | Balanced | Aggressive |
|---|---|---|---|
| Selection score | Wilson lower bound, z = 2.326 (one-sided 99%), minus break-even | z = 1.645, minus break-even | Total training PnL, among candidates whose Wilson lower bound at z = 1.0 exceeds break-even |
| Filter caps | {0.55, 0.52} | {0.99, 0.60, 0.55, 0.52} | {0.99, 0.60} |
| Min bets per fold | ×2 | ×1 | ×1 |

- **Verdict:** identical for all profiles (§7 of the previous spec).
- **The search space** also samples the §B gates.
- **The report** names the profile.

## Delivery

Plan 6. It starts after Plans 4 and 5. Tasks A and B touch the backtest and settings, and F
touches the finder.

## Left to the builder

- Table formatting in the reports.
- The UI layout of the Health panel and the Diagnostics tab, following the app palette.
