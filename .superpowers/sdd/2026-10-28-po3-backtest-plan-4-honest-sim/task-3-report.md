# Task 3 report: the backtest prices by the fill model

Status: DONE_WITH_CONCERNS. My work is complete and green. The one full-suite failure comes
from another task's unfinished `metrics.py` edits in the same tree (see Full suite).

## What was implemented

`src/po3bt/sim/backtest.py`
- `COUNT_KEYS`: `no_fill` and `no_trades` come right after `no_price`.
- `BET_DTYPES`: `entry_age_s` is replaced by `entry_delay_s` (int64, `quote_ts - decision_ts`,
  signed). Then come `quote_ts` (int64), `fill` (object), `fee_ps`, `fee_rate` and
  `fee_exponent` (float64). The other columns keep their order.
- Dispatch on `s.fill` through a `PRICERS` dict (same style as `DECIDERS`). It is built once
  per run from `(s, cache_dir, slugs)`. Each entry returns a `Pricer`: `(slug, decision_ts,
  dir) -> Fill | str`, where the str is the count the window ends in.
  - `next_quote`: `next_quote_fill(points, decision_ts, dir, s.premium, QUOTE_CAP=0.99,
    s.latency_s, s.max_wait_s)`. None counts as `no_price`.
  - `last_quote`: `last_quote_fill(..., QUOTE_CAP, MAX_QUOTE_AGE_S=120)`. None counts as
    `no_price`.
  - `trades`: a slug that is not in `load_trade_slugs` counts as `no_trades`. Otherwise it
    calls `trades_fill(trades[slug], decision_ts, dir, s.stake, s.latency_s,
    s.fill_window_s)`, and None counts as `no_fill`. The trades are stored as a dict from
    slug to a list of `(t, outcome, side, price, size)` tuples (`_trades_by_slug`, using
    `store.TRADE_COLUMNS`).
  - Prices are loaded only by the quote pricers, and trades only by the trades pricer.
- Both modes use the same path, with `decision_ts = t0 + 60·minute`. A fill above
  `s.price_cap` is still `above_cap`. `fee_ps` is computed at the fill price.
- `_fee_schedule(window)` gives the market's `(fee_rate, fee_exponent)`, or `(0.0, 1.0)` when
  fees are off.
- The `run_backtest` docstring now covers the fill models, the new columns, the new counts and
  the invariant `signals == bets + filtered + no_price + no_fill + no_trades + above_cap`.

`tests/fixtures/synthetic_cache.py`
- `build_synthetic_cache(..., trades: bool = False)` now returns settings with
  `fill="last_quote"`.
- With `trades=True` it writes the brief's trades (`_TRADES`). They are timed from each
  decision: the open after close, open + 120 s intrabar. It also marks WIN, LOSS and NO_PRICE
  as synced (`save_trades`, `save_trade_slugs`).
- The module docstring, the function docstring and the price-point comments now give the
  numbers for next_quote, last_quote and trades.

`src/po3bt/ui_model.py` (only the `entry_age_s` uses)
- `stale_quote_share` is now the share of bets with `entry_delay_s < -60`.
- The trades column "Quote age (s)" becomes "Fill delay (s)" and shows `entry_delay_s`.

## TDD evidence

RED, after writing the new tests and the fixture's `trades=` and `fill="last_quote"`, before
touching `backtest.py`:

```
$ uv run pytest tests/sim -q
...
109 failed, 267 passed in 33.79s
$ uv run pytest tests/sim -q -k "next_quote or last_quote_keeps or trades_fill or no_trades or signal_outcomes or fee_rate_and_exponent"
FAILED tests/sim/test_backtest.py::test_next_quote_prices_from_the_first_point_after_decision_plus_latency
FAILED ...test_next_quote_waits_for_the_latency_and_at_most_max_wait[overrides1/overrides2]
FAILED ...test_last_quote_keeps_the_old_entries_with_negative_delays      (KeyError: 'quote_ts')
FAILED ...test_trades_fill_prices_the_synced_windows
FAILED ...test_trades_fill_adds_no_premium
FAILED ...test_trades_fill_reads_stake_latency_and_fill_window[x3]
FAILED ...test_window_without_synced_trades_counts_no_trades
FAILED ...test_trades_fill_without_any_synced_trades_counts_every_signal_no_trades
FAILED ...test_signal_outcomes_sum_to_the_signals[x5]
FAILED ...test_fee_rate_and_exponent_columns
FAILED tests/sim/test_intrabar_mode.py::test_intrabar_next_quote_waits_for_the_point_after_the_minute
FAILED tests/sim/test_intrabar_mode.py::test_intrabar_trades_fill_walks_the_buys_after_the_minute
19 failed, 8 passed, 349 deselected in 5.41s
```

The failures came from the missing columns and counts (`no_fill` and `no_trades` absent,
`KeyError: 'quote_ts'`) and from every fill still being priced by `entry_quote` (`Obtained:
0.56`, `{'no_price': 1} != {'no_price': 0}`).

GREEN, after the implementation:

```
$ uv run pytest tests/sim -q
377 passed in 87.87s
$ uv run pytest tests/test_ui_model.py -q
79 passed in 11.64s
$ uv run pytest tests/test_app.py -q -p no:cacheprovider
112 passed in 69.51s
```

Notes on the TDD order:
- `test_every_fill_model_has_a_pricer` (`set(PRICERS) == set(FILLS)`) was added while
  implementing, so I never saw it fail.
- The `ui_model` test renames and the `ui_model` rename were made in one step, as the brief
  asks: Step 1's RED is `tests/sim`.
- The `test_app.py` expectations were moved after seeing them fail under next_quote: 18
  failures, including `'3' == '2'` and the "Quote age (s)" lookup (StopIteration).

## Full suite

```
$ uv run pytest -q
FAILED tests/test_ui_model.py::test_form_options_are_exactly_what_the_engine_accepts
1 failed, 1398 passed, 1 skipped in 222.40s (0:03:42)
```

This failure is not caused by Task 3:
- It checks `{by for by, _ in BREAKDOWN_TABS} == BREAKDOWN_BY`. The set on the right has an
  extra `'month'`.
- That comes from `src/po3bt/stats/metrics.py`, which another task (Task 9, by its content:
  `p_boot`, the month breakdown, `edge_at`) is editing in this tree right now. `jobs.py`,
  `tests/test_jobs.py` and `tests/stats/test_metrics.py` also appeared while I worked.
- Task 9's own brief adds `("month", "Month")` to `BREAKDOWN_TABS`, which will fix it.
- I did not touch `metrics.py` or `BREAKDOWN_TABS`.
- Apart from that test, every test passes, including all of `tests/sim`, `tests/test_app.py`
  and `tests/test_ui_model.py`.

## Files changed (by this task)

- `src/po3bt/sim/backtest.py`
- `src/po3bt/ui_model.py`
- `tests/fixtures/synthetic_cache.py`
- `tests/sim/test_backtest.py`
- `tests/sim/test_intrabar_mode.py`
- `tests/test_ui_model.py`
- `tests/test_app.py`

## New tests

`tests/sim/test_backtest.py`
- `test_every_fill_model_has_a_pricer`
- `test_next_quote_prices_from_the_first_point_after_decision_plus_latency`: WIN, NO_PRICE and
  LOSS; dir `[1, 1, -1]`; entries `[0.91, 0.51, 0.91]`; delays `[30, 10, 20]`; `quote_ts`;
  fill; `fee_ps` at the fill price; `no_price == 0`.
- `test_next_quote_waits_for_the_latency_and_at_most_max_wait`, 3 cases: latency 20, so the
  lower end is inclusive; max_wait 15; latency 0 with max_wait 10, so the upper end is
  inclusive.
- `test_last_quote_keeps_the_old_entries_with_negative_delays`: `[0.505, 0.505]`,
  `[-30, -20]`.
- `test_trades_fill_prices_the_synced_windows`: WIN `10/(10+4/0.62)` at `t0+5`; LOSS 0.30 at
  `t0+4`; `no_fill == 1`; `no_trades == 0`; fee and pnl.
- `test_trades_fill_adds_no_premium`
- `test_trades_fill_reads_stake_latency_and_fill_window`, 3 cases.
- `test_window_without_synced_trades_counts_no_trades`: LOSS is dropped from the synced set,
  so `no_trades == 1`.
- `test_trades_fill_without_any_synced_trades_counts_every_signal_no_trades`
- `test_signal_outcomes_sum_to_the_signals`: one case each for next_quote and last_quote, and
  three for trades (all synced, NO_PRICE unsynced, WIN and NO_PRICE unsynced). Each case adds
  an hours filter and a 0.90 cap, so filtered, above_cap, no_price, no_fill and no_trades all
  occur. It checks the exact counts, the invariant and the partition.
- `test_fee_rate_and_exponent_columns`: fees on gives `(0.072, 1.0)`. Fees off gives
  `(0.0, 1.0)` and `fee_ps` 0, even though the stored rate is still 0.072.

`tests/sim/test_intrabar_mode.py`
- `test_intrabar_next_quote_waits_for_the_point_after_the_minute`: WIN 0.91, delay 30, at
  `t0+150`; LOSS 0.91, delay 10, at `t0+130`.
- `test_intrabar_trades_fill_walks_the_buys_after_the_minute`: the trades are timed from the
  +120 s decision.

`tests/test_ui_model.py`
- `test_stale_quote_share_does_not_count_fills_after_the_decision`

## Pre-existing tests changed, and why

`tests/sim/test_backtest.py`
- `BET_COLUMNS` (new column order), `COUNT_KEYS` and `OUTCOMES` (+`no_fill`, `no_trades`).
  These feed `test_bets_have_the_documented_columns_in_order`,
  `test_range_without_markets_returns_an_empty_typed_result_without_loading_candles` and
  `test_overlap_flags_repeat_bets_from_one_line_in_every_state`.
- `test_mode_1_unchanged`: `entry_age_s [30, 20]` becomes `entry_delay_s [-30, -20]`.
- `test_bets_have_numeric_dtypes_and_bool_flags`: `entry_age_s` becomes `entry_delay_s`, and
  the `quote_ts`, `fill`, `fee_rate` and `fee_exponent` dtypes are added.
- `test_mid_signal_results_unchanged`: in the golden frame, `entry_age_s` becomes
  `entry_delay_s [-30, -20]`, and `quote_ts`, `fill`, `fee_rate` and `fee_exponent` are
  added in column order.
- `walk_settings` helper: now `fill="last_quote"`, because `random_walk_cache` quotes each
  window only 30 s before its open, so next_quote would bet nothing. This affects
  `test_confluence_k_reads_b_from_an_earlier_window`, `test_overlap_tells_the_lines_apart`,
  `test_smt_cycle_is_the_longest_fired_cycle` and `test_smt_lookahead_prefix_invariance`.
- `test_auto_po3_decisions_up_to_a_bet_survive_dropping_every_candle_from_its_open`: now
  `fill="last_quote"`, for the same reason.

`tests/sim/test_intrabar_mode.py`
- `COUNT_KEYS` and `OUTCOMES` (+2). `DECISION_FIELDS`: `entry_age_s` becomes
  `entry_delay_s`, and `quote_ts` is added. `assert_partition` adds `no_fill` and `no_trades`.
- `walk_settings` helper: now `fill="last_quote"`. The lookahead and prefix tests here flip or
  drop the quotes after the decision and still compare `entry`, which only holds for
  last_quote. Task 4 adds the guards for next_quote and trades.
- `test_intrabar_bets_this_window_at_minute_k`: 30 becomes -30 (plus `quote_ts`), and 100
  becomes -100.
- `test_intrabar_minute_missing_from_1m_lets_5m_decide_alone`: 30 becomes -30.
- `test_smt_intrabar_bets_at_the_first_minute_the_smt_forms`: 40 becomes -40.
- `test_confluence_intrabar_bets_where_a_and_b_agree_at_the_same_minute`: 100 becomes -100.

`tests/test_ui_model.py`
- `bets_with_ages` becomes `bets_with_delays`, with negated values, in
  `test_stale_quote_share_counts_quotes_older_than_sixty_seconds`,
  `test_stale_quote_share_without_bets_is_nan` and
  `test_approximation_note_appears_only_above_the_warning_share`.
- `test_trades_view_is_one_readable_row_per_bet`: column "Fill delay (s)", values
  `[-30, -20]`.
- `test_trades_view_of_smt_bets_adds_the_smt_cycles_and_the_overlap`: column name.
- `test_trades_view_of_intrabar_bets_gives_the_decision_minute_and_the_quote_age` is renamed
  `..._and_the_fill_delay`, with values `[-30, -100]`.

`tests/test_app.py`: the form has no fill yet, so the app runs next_quote.
- `fixture_form` now sets `fill="next_quote"`, as the sidebar does. Run-log hashes match.
- The `trades_table` helper finds the table by "Fill delay (s)".
- `add_windows_that_repeat_the_smt` quotes each window at -30 s and +30 s, so next_quote
  prices the repeats. Used by `test_app_warns_when_bets_come_from_an_smt_that_already_triggered_one`.
- `test_app_run_on_synthetic_cache_shows_split_metrics_of_the_engine`: Holdout n 2 becomes 3,
  win rate 50.0% becomes 33.3%.
- `test_app_run_puts_the_bets_in_the_in_sample_column_by_default`: 2 becomes 3, 50.0% becomes
  33.3%.
- `test_app_run_on_a_range_ending_at_todays_midnight_needs_no_network`: 2 becomes 3.
- `test_app_keeps_the_last_results_and_flags_a_changed_sidebar`: 2 becomes 3.
- `test_app_run_lists_the_skips_and_the_proxy_disagreement`: Bet placed 2 becomes 3, and "No
  price within 120 s" 1 becomes 0.
- `test_app_run_draws_the_equity_curve_and_the_trade_drilldown`: 3 trade options.
- `test_app_trades_table_shows_minute_and_quote_age_after_close` is renamed
  `..._fill_delay_after_close`: minutes `[0, 0, 0]`, delays `[30, 10, 20]`, entries
  `[0.91, 0.51, 0.91]`.
- `test_app_intrabar_run_bets_at_the_decision_minute_on_the_quote_of_that_minute` is renamed
  `..._on_the_next_quote_after_it`: n 3, minutes `[2, 2, 2]`, delays `[30, 10, 10]`, entries
  `[0.91, 0.51, 0.91]`.
- `test_app_intrabar_run_says_prices_are_approximate_when_over_a_fifth_use_stale_quotes` is
  replaced by `test_app_intrabar_next_quote_run_uses_no_stale_quote`. Under next_quote no
  quote predates the decision, so the note is absent. The note's logic is still unit-tested
  in `test_ui_model`.
- `test_app_intrabar_smt_run_bets_at_the_first_minute_the_smt_forms`: Quote age `[40]` becomes
  Fill delay `[70]` (the +130 s point after the decision at minute 1).
- `test_app_sync_clears_the_results_of_the_last_run` and
  `test_app_sync_failure_is_reported_and_keeps_the_app_alive`: 2 becomes 3.
- Changed only through the `trades_table` helper, with the same expectations:
  `test_app_smt_run_renders_its_tiles`,
  `test_app_confluence_run_bets_where_the_mid_reaction_and_the_smt_agree`,
  `test_app_trades_table_of_an_smt_run_shows_the_smt_cycles_and_a_blank_overlap` and
  `test_app_intrabar_confluence_run_bets_where_a_and_b_agree`.

## Self-review

- The brief's numbers were checked by hand against the fixture and are all pinned in tests:
  - after close, next_quote: 0.91 / 0.51 / 0.91 and 30 / 10 / 20;
  - intrabar, next_quote: +150 s and +130 s, both 0.91;
  - trades: 10/(10+4/0.62) at +5 and 0.30 at +4;
  - NO_PRICE: no_fill.
- The counting order is unresolved, fee_unknown, signal, filtered, then the pricer
  (`no_trades`, `no_fill` or `no_price`), then `above_cap`, then bet. So the invariant holds
  by construction, and the parametrised test checks it.
- A slug that is synced but has no stored trades reads as an empty list and counts as
  `no_fill`, not `no_trades`. `points.get` and `trades.get` never mutate the defaultdicts.
- `QUOTE_CAP` (0.99) and `MAX_QUOTE_AGE_S` (120) are named module constants instead of
  literals. The cap passed to the quote fills is 0.99, as the brief says, and
  `s.price_cap` still decides `above_cap`. The spec says next_quote is "capped at price_cap";
  I followed the brief's exact call.
- The trades fill adds no premium (tested), as the spec says.
- No new line goes over 100 characters. Lines that were already longer are untouched.

## Concerns

1. **The skip table is incomplete under trades.** `ui_model.OUTCOME_LABELS` has no rows for
   `no_fill` and `no_trades`, because the brief limited the `ui_model` changes to the rename.
   Under next_quote, the only fill the app can run until Task 11, both counts are always 0, so
   nothing shows yet. But once Task 11 makes "trades" selectable, the table that claims
   "Every stored window lands in exactly one row" will miss those windows. No later brief
   adds these rows (checked tasks 4–11), so the controller should give them to Task 11.
2. **The stale-quote note never fires in the app now.** Under next_quote every delay is ≥ 0,
   so the "Entry prices are approximate" note cannot appear. Task 11's `fill_note` replaces
   it.
3. **The README is out of date.** It still describes last-quote pricing and the "Quote age
   (s)" column (README.md:45–59). Task 11 owns the README.
4. **Another task is editing the same tree.** Task 9 (by its content) is changing
   `metrics.py` and `test_metrics.py`, and `jobs.py` and `test_jobs.py` appeared too. This
   causes the one full-suite failure above. Task 9 will also edit `ui_model.py`
   (`BREAKDOWN_TABS`, `summary_tiles`), next to my 2-line change there.
5. **One new test case cannot fail under the old code.** The next_quote case `latency_s=20`
   passes under the old pricing too, by coincidence: last_quote also bets WIN and LOSS with
   one no_price. The other two cases in that test do fail under the old code.

## Fix round 1

### Changes

1. **Window-end bound (controller ruling).** This lives entirely in the pricer layer.
   - A `Pricer` is now `(slug, decision_ts, dir, end_ts) -> Fill | NoFill`. The loop passes
     `window["end_ts"]` and contains no new conditional.
   - Each pricer passes its fill through `_before_end(fill, end_ts)`, which drops a fill with
     `quote_ts >= end_ts`:
     - next_quote and last_quote then count `no_price`;
     - trades counts `no_fill`. Trades are walked in time order and `quote_ts` is the last
       trade the stake needed, so "completing the stake needs a trade at t >= end_ts" is
       exactly `quote_ts >= end_ts`.
   - last_quote goes through the same check; it can never trigger, since its quote is at or
     before the decision.
   - The `run_backtest` docstring and the pricer comments now describe the bound.
2. **Coverage gaps in the outcome tests.** `test_signal_outcomes_sum_to_the_signals` is now
   parametrised over `price_cap` too, with ids. Two cases were added:
   - `trades_above_cap`: cap 0.55, so WIN's trade fill of 0.61 counts `above_cap`;
   - `trades_unsynced_and_filtered`: LOSS is unsynced and outside hours={9}, and counts
     `filtered`, not `no_trades`. This pins the order: filter, then price.
3. **App exception check.** `test_app_intrabar_next_quote_run_uses_no_stale_quote` now also
   asserts `not at.exception`.
4. **Literal type.** `NoFill = Literal["no_price", "no_fill", "no_trades"]` types the
   non-fill result of every pricer.

### New tests (`tests/sim/test_intrabar_mode.py`)

Both tests use `LateSource` and `decide_late`, which monkeypatch `mid_reaction_sources` so that
every window fires Up at minute 4. The decision is then at t0+240, and next_quote may wait
until t0+332, past the end at t0+300.

- `test_intrabar_next_quote_never_fills_at_or_after_the_window_end`, with WIN's only quote at:
  - t0+299: fills at 0.51, `quote_ts` t0+299 (the edge);
  - t0+300: `no_price`;
  - t0+330: `no_price`.
- `test_intrabar_trades_fill_needing_a_trade_at_or_after_the_window_end_is_no_fill`, with
  `fill_window_s=60`:
  - the stake completes at t0+299: it fills;
  - the stake needs the trade at t0+300: `no_fill`;
  - the stake is done at t0+250 and the trade at t0+300 is not needed: it fills at 0.60.

### TDD evidence

RED: I replaced `_before_end`'s body with `return fill` (no bound), ran the new tests, then
restored the file (checked by grep).

```
$ uv run pytest tests/sim/test_intrabar_mode.py -q -k window_end
FAILED ...test_intrabar_next_quote_never_fills_at_or_after_the_window_end[at_the_end]
FAILED ...test_intrabar_next_quote_never_fills_at_or_after_the_window_end[after_the_end]
FAILED ...test_intrabar_trades_fill_needing_a_trade_at_or_after_the_window_end_is_no_fill[needs_a_trade_at_the_end]
3 failed, 3 passed, 105 deselected
```

The 3 cases that passed are the ones that must fill. The two new outcome cases are coverage
for behaviour that already existed, so they pass on either code.

### Runs

- `uv run pytest tests/sim -q`: 2 failed, 406 passed, 2 skipped (134 s). Both failures were
  `test_intrabar_minute_missing_from_1m_lets_5m_decide_alone[any/all]`. The cause was a
  `'strength'` key in the reading's detail, which another implementer is adding right now in
  `src/po3bt/signals/intrabar.py` and `mid_reaction.py` (plan 6 diagnostics). It is not from
  Task 3.
- `uv run pytest tests/test_app.py -q`: 112 passed.
- `uv run pytest -q`: 4 failed, 1524 passed, 3 skipped (237 s).
  - `test_form_options_are_exactly_what_the_engine_accepts`: as before, `'month'` from the
    concurrent `metrics.py` work.
  - The two gap tests above, and `test_intrabar_window_without_candles_counts_no_data`.
  - Run alone right after, all three intrabar tests passed. The concurrent edits under
    `src/po3bt/signals/` had moved on in the meantime.
  - A re-run of `tests/sim/test_intrabar_mode.py` and `tests/sim/test_backtest.py`: 254
    passed.
  - `tests/sim/test_lookahead.py` (another implementer's) was not red in the full run, and I
    did not touch it.

### Files changed in this round

- `src/po3bt/sim/backtest.py`
- `tests/sim/test_backtest.py`
- `tests/sim/test_intrabar_mode.py`
- `tests/test_app.py`

### Concerns

- The tree is changing under me: plan 6 is editing `signals/intrabar.py` and
  `mid_reaction.py`, and Task 9 is editing `metrics.py`. Their test fallout can land in my
  files: `test_intrabar_mode.py` pins `TfReading` details in the gap test, and
  `test_ui_model.py` pins `BREAKDOWN_TABS`.
- The concerns from the first round still stand: no skip-table rows for `no_fill` and
  `no_trades`, the stale-quote note can no longer appear, and the README is out of date.
