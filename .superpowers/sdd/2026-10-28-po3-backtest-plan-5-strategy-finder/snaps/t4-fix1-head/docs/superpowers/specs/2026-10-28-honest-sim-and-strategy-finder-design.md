# Honest simulation and strategy finder — design

Date: 2026-10-28. Builds on `2026-10-21-polymarket-candle-backtest-design.md` (plans 1-3, all done).
Owner decisions are marked *(owner)*; everything else is the designer's call, marked *(call)*.

## Why

A long BTC 5m run showed that the backtester can report profits that do not exist:

- **Stale entry quote.** `entry_quote` (`src/po3bt/sim/fees.py`) prices a bet from the last
  prices-history point at or before the decision. That point is a median 38 s old.
  - Since 2026-08-14 for 5m (and 2026-08-07 for 15m), the start price of a window is the
    Chainlink 60 s TWAP at t0. That is the average of the minute before t0.
  - So spot-vs-TWAP at t0 is known at the decision and predicts the outcome. On 702 October
    bets the outcome followed it 57.4% of the time (p = 1e-4).
  - The signal reads the bar close at t0, which already contains that move. The quote, taken
    38 s earlier, does not.
  - The market reprices fast. The price of the bet's side went from 0.507 before t0 to 0.553 at
    the first point after t0 (+23 s). Repriced there, the October PnL fell from +6,370 to −1.
- **No edge under the old rule.** Under the single-price rule (March 2026, 4,020 bets) the
  same signal won 49.8% against a 51.9% break-even, i.e. a coin flip.
- **Intrabar is worse.** It prices from a quote up to 120 s old while the window is live and
  the market moves with every tick. That leaks in every regime.
- **Partial data ran silently.** A sync stopped after 9,000 slugs, and a run then covered
  16% of its range. The only warning was at the bottom of the page.
- **What the owner wants.** *(owner)* The bot should find the best strategy and settings
  automatically. It should make it quick to pick, switch and test strategies. And it should
  include "everything best" the designer judges worthwhile.

## Goals

1. **Honest pricing.** Every bet is priced from market data at or after the moment its
   decision was made, plus a latency.
2. **A strategy finder.**
   - It searches the settings space on its own.
   - It reports only what survives out-of-sample validation and gives a plain verdict.
   - "No proven edge" is a valid answer.
3. **Strategy presets.** Named, saved, loaded in one click. Finder results can be saved as
   presets.
4. **Baselines.** Baseline strategies, priced the same way, that every candidate has to beat.
5. **Data that cannot silently mislead.**
   - a coverage gate and per-month coverage;
   - a sync that survives UI reruns;
   - more assets (XRP, DOGE).
6. **Statistics that respect clustered bets.** Day-block bootstrap.
7. **"No lookahead" as a tested property** of every signal, mode and fill model.

## Non-goals

- Live trading or order execution. That is a later plan.
- New indicator families beyond simple baselines.
- Strategies that act before t0 on Binance 1 s data, i.e. the latency game the TWAP rule
  invites. This is listed under "Later".
- Variable staking (Kelly, martingale). The stake stays fixed.

## Anti-goals

- A finder that ranks by in-sample PnL and calls the top row "best".
- Any price older than the information its decision used.
- A run on partial data that looks like a normal run.

## Constraints

- **Python and dependencies:** Python ≥ 3.12 and the current dependencies.
  - No optuna, vectorbt or other heavy additions *(call)*.
  - Parallel work uses `concurrent.futures` from the standard library.
- **Git:** the owner handles git. Tooling never commits *(owner)*.
- **Tests:** existing tests keep passing, except where this design changes behaviour on
  purpose. Then the test is updated with the change.
- **Long jobs run as subprocesses.** The app runs on Windows under Streamlit, and a Streamlit
  rerun stops in-process work. So sync and the finder run as detached subprocesses that the
  app polls.
- **Regimes:** the resolution cutovers in `timeutil.py` stay as they are. Each bet still carries
  its regime.

## Design

### 1. Fill models (entry pricing)

New settings on `BacktestSettings`:

- `fill: str = "next_quote"` — one of `next_quote`, `trades`, `last_quote`.
- `latency_s: int = 2` — seconds from decision to order.
- `max_wait_s: int = 90` — how long after decision + latency a fill may come.
- `fill_window_s: int = 10` — `trades` only.

The fill models:

- **`next_quote` (default).**
  - It uses the first prices-history point with `t ≥ decision_ts + latency_s` and
    `t ≤ decision_ts + latency_s + max_wait_s`.
  - Price = the side's price (`p_up`, or `1 − p_up` for Down) + `premium`, capped at
    `price_cap`. Otherwise `no_price`.
  - The cached points already cover [start − 300 s, end + 60 s].
  - This model is conservative. With 1-minute points the fill lands about 20-60 s after the
    decision, so it also absorbs some genuine post-decision moves. That is acceptable: it can
    only understate an edge.
- **`trades` (most realistic).** It uses Polymarket Data API taker trades, which have second
  timestamps.
  - The trades are the BUY trades of the bet's outcome token in
    [decision_ts + latency_s, decision_ts + latency_s + fill_window_s], walked in time order
    until their notional reaches the stake.
  - Fill price = notional / shares. `premium` is not added, because these prices already
    crossed the spread.
  - Too little volume in the window is `no_fill`.
  - It needs synced trades (§3). Windows without synced trades are `no_trades`.
- **`last_quote`.** The old behaviour, kept only for comparison. The UI labels it "optimistic —
  invalid for TWAP regimes and intrabar". Results under it carry a red banner, and the finder
  never uses it.
- **Fees** are computed at the fill price (unchanged).

Bet columns:

- `entry_age_s` is replaced by:
  - `entry_delay_s`: `quote_ts − decision_ts`, signed, so it is negative only under `last_quote`;
  - `quote_ts`;
  - `fill`.
- New counts: `no_fill` and `no_trades`.
- The UI's stale-quote note is replaced by a note on the fill delay.

### 2. Lookahead guard

A test helper in `tests/` builds a synthetic cache, runs the backtest, and then corrupts:

- every 1m candle (chart and correlates) with `ts ≥ decision_ts`;
- every price point and trade before `decision_ts + latency_s`.

It runs the backtest again and asserts that every bet's `dir`, `decision_ts` and decision fields
are unchanged.

- For `next_quote` and `trades`, it also asserts that entries ignore everything before
  decision + latency.
- It runs for every signal × mode × fill model.

The candle corruption already holds today. The quote side fails today and must pass after §1.

### 3. Data

- **Coverage gate.** `run_backtest` reports per-month coverage (stored windows ÷ expected).
  - Below `COVERAGE_MIN = 0.95` for the range, the app blocks the run with an error at the
    top. The error links to Sync and offers a "Run anyway on partial data" checkbox.
  - A run on partial data shows a red banner over its results.
  - The finder refuses partial data *(call)*.
- **Background jobs.** A new `po3bt/jobs.py` starts detached subprocesses (`python -m ...`).
  - Each job writes `runs/jobs/<id>.json`: kind, args, state (`running`, `done`, `failed`,
    `stopped`), done, total, message, pid, started, finished, error.
  - The app starts sync and finder jobs this way, shows them in a Jobs panel and polls them
    every 2 s (`st.fragment(run_every=2)`).
  - Each (asset, duration) holds a lock, so it has one sync at a time. A dead pid with
    `running` state is shown as `stopped`.
  - The sync CLI's `--asset` and `--duration` take several values for one batch job.
- **Trades sync.** `PolymarketClient.fetch_trades(condition_id)` pages
  `https://data-api.polymarket.com/trades?market=<conditionId>&takerOnly=true&limit=500&offset=…`,
  newest first.
  - It stops once the oldest trade is older than `start_ts − 120`.
  - It keeps the trades in [start_ts − 120, end_ts]: slug, t, outcome_index (0 = Up,
    1 = Down per the event's `outcomes`), side, price, size.
  - Storage: `polymarket/<asset>_<duration>/trades.parquet`, plus a set of synced slugs.
  - Probe on 2026-10-27: a BTC 5m market has about 3,000 taker trades, i.e. 7 pages, with
    second timestamps and dozens of trades in the last minute before t0.
  - Rate limit: a token bucket of 10 requests/s *(call)*. Retry as the existing client does.
  - Trades are synced on demand for chosen windows (the bet windows of a run, or a finder
    shortlist), not for whole ranges *(call: about 7 requests per window)*.
- **More assets.** `SYMBOLS` and `LONG_NAMES` gain `xrp` (XRPUSDT, "xrp") and `doge`
  (DOGEUSDT, "dogecoin"). Their SMT correlates are BTC, ETH and SOL.
  - Gamma has `xrp-updown-5m-…`, `xrp-updown-15m-…` and `doge-updown-5m-…`.
  - The hourly slugs of the new assets must be verified against Gamma during implementation.
    If they do not follow the pattern, those assets support 5m/15m only.

### 4. Baseline signals

`signal` gains `"baseline"`, with `baseline: str = "momentum"` (one of `up`, `down`, `momentum`,
`mean_reversion`, `drift`) and `baseline_n: int = 1`. After-close only: baseline with intrabar
is a `ValueError`.

- **`up` / `down`:** always that side.
- **`momentum`:** the sign of Binance close at t0 minus the open at t0 − n·window. Zero is
  no signal. **`mean_reversion`:** the opposite sign.
- **`drift`:** the sign of close at t0 minus the mean of (O + H + L + C) / 4 of the 1m candle
  just before t0. That candle is a proxy for the pre-t0 TWAP. It tests whether honest pricing
  removes the TWAP head start; with `next_quote` and `trades` it should not profit.
- Reads only candles with `ts < t0`, like every other after-close signal.

### 5. Statistics

- **Bootstrap.** `stats.metrics.summary` adds day-block bootstrap values:
  - `p_boot`: the share of 2,000 resamples (days with replacement, seed 0) whose total
    PnL ≤ 0;
  - `edge_ci_low` / `edge_ci_high`: the 2.5 / 97.5 percentiles of win rate − break-even.
- **Breakdowns.** `BREAKDOWN_BY` gains `month`, and the regime breakdown stays. The tiles show
  `p_boot` next to the binomial p.
- **`edge_at(bets, extra)`:** the PnL and edge if every entry were `extra` dearer, with the fee
  recomputed.

### 6. Strategy presets

- **Storage.** `strategies/*.json` in the repo. Each file holds name, description, source
  (`builtin`, `user` or `finder`), created and settings. The settings are `BacktestSettings`
  without asset, duration, range and holdout.
- **Built-in presets:** each baseline, plus the default Mid reaction, SMT and Confluence.
- **Sidebar.** A "Strategy" selectbox at the top: Custom plus the presets.
  - Choosing a preset fills the form.
  - "Save as preset…" saves the current form under a name.
  - User and finder presets can be deleted. Built-in ones cannot.
- **Module:** `po3bt/presets.py` with `list_presets`, `load_preset`, `save_preset` and
  `delete_preset`.

### 7. Strategy finder

Package `po3bt/search/`, CLI `python -m po3bt.search`, and an app page.

**Inputs (`FinderSpec`):**

- `asset`, `duration`, `start_ts`, `end_ts`;
- `regime`: `current` (default for 5m and 15m: the start is clipped to the latest cutover) or
  `all`;
- `holdout_frac` (default 0.2) and `families` (default mid, smt, confluence, baseline);
- `modes` (default after_close; intrabar optional, because it is slow);
- `budget`: signal configurations, default 300;
- `fill` (`next_quote` or `trades`), `premium`, `latency_s` and `seed`;
- `min_bets_per_fold`, default 20.

**Search space, in two layers:**

- **The signal layer** is expensive, because each configuration is one backtest. It covers:
  - family and mode;
  - A's timeframe subset and rule;
  - `MidReactionCfg` (kinds subset, touch, close_rule, direction), `po3` (Auto or a ladder
    value) and `dr_width`;
  - SMT cycle subsets from a fixed menu, plus state, min_corr and tol_pct ∈ {0, 0.01, 0.05};
  - `confluence_k` ∈ {0, 1, 2}, intrabar `max_minute`, and the baseline kind and n.

  The finder samples `budget` distinct configurations at random (seeded). It always includes
  each family's default and all baselines.
- **The filter layer** is cheap, because it is applied to a configuration's bets:
  - sessions: all, Asia, London, NY, or all without "none";
  - `price_cap` ∈ {0.99, 0.60, 0.55, 0.52}.

  A candidate is one signal configuration × one filter.

**Per signal configuration:**

- One backtest over the whole range with no filters. Its bets are saved to
  `runs/search/<id>/bets/<settings_hash>.parquet`.
- A rerun with the same data stamp reuses the bets, so jobs resume.
- Workers are `ProcessPoolExecutor(os.cpu_count() − 1)`.
- Expensive per-timeframe series are memoised inside a worker, so configurations that share
  them compute them once: PO3 per (tf, po3, dr_width), and SMT per (tf, cycles, tol_pct).
  Configurations are dispatched grouped by these keys *(call)*.

**Walk-forward:** on pre-holdout data only.

- Folds are calendar months if the pre-holdout span is ≥ 6 months, otherwise ISO weeks.
- Each fold from the third on is a test fold. Its training data is all earlier folds
  (expanding).
- For each test fold, every candidate is scored on the training bets and the top score is
  picked. The OOS result is that candidate's bets in the test fold.
- **Score:** the Wilson 90% lower bound of the win rate minus the mean break-even. A candidate
  needs at least `min_bets_per_fold` × training folds bets to be eligible. Ties go to the higher
  PnL.
- **The recommendation** is the top-scoring candidate on all pre-holdout data.

**Report** (`runs/search/<id>/report.json`, rendered by the page):

- **Leaderboard:** the top 25 candidates by pre-holdout score. Columns:
  - description, n, win rate, break-even, edge, PnL, ROI;
  - `p_boot`, and Holm-adjusted p over all evaluated candidates;
  - folds positive / total;
  - edge at +1¢.
- **Walk-forward:**
  - OOS summary (with `p_boot`);
  - OOS equity chart;
  - the candidate picked per fold, and a stability figure: the share of folds that picked the
    same signal configuration as the recommendation.
- **Baselines:** each baseline's pre-holdout and OOS rows. In the OOS rows each baseline is
  scored as if it were picked in every fold.
- **Holdout:** locked.
  - "Reveal holdout" evaluates only the recommendation on the holdout, and records the reveal
    in the run log.
  - After the first reveal the page shows "revealed N times — no longer clean".
- **Verdict:**
  - **"Tradeable candidate"** needs all of these:
    - walk-forward OOS edge > 0 with `p_boot` < 0.05 and at least 200 OOS bets;
    - OOS PnL above every baseline's OOS PnL;
    - the recommendation's pre-holdout edge at +1¢ > 0;
    - the recommendation positive in ≥ 60% of folds;
    - once revealed, a holdout edge > 0.
  - **Before the reveal, when the other checks pass:** "Passed pre-holdout checks — reveal the
    holdout to confirm".
  - **Otherwise:** "No proven edge", with the failed checks listed.
- **Verify with real trades:** syncs trades for the recommendation's bet windows (the holdout
  windows only once it is revealed) and reruns it with `fill = "trades"`.
- **Actions:** "Open in backtester" loads the recommendation, or any leaderboard row, into the
  form. "Save as preset" stores it with source `finder`.

**App:** Streamlit multipage via `st.navigation`, with the "Backtest" page (existing) and a
"Strategy finder" page. The finder page has the inputs, a Start button (a background job), the
jobs list and the results of the selected run.

### 8. Docs

The README gains:

- the fill models;
- the coverage gate;
- presets;
- the finder workflow;
- why `last_quote` is invalid in TWAP regimes.

## Delivery

- **Plan 4, "Honest simulation":** §1-§6, plus the README parts for them.
- **Plan 5, "Strategy finder":** §7, plus the README part for it.

Plan 5 depends on Plan 4's fill models, baselines, bootstrap statistics, jobs and presets.

## Left to the builder

- Module-internal layout beyond the names above.
- Exact progress-message wording.
- Chart styling, following the existing app palette.
- The exact ladder of `po3` values sampled. It is read from `po3.py`.

## Later (not in these plans)

- A pre-t0 TWAP-drift experiment on Binance 1 s klines and Data API trades.
- Live paper trading.
- Then live execution.
