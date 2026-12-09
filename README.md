# po3bt

Backtests TradingView indicator signals against Polymarket crypto Up/Down markets.

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

From a fresh clone:

```
uv sync
uv run pytest
uv run streamlit run app/streamlit_app.py
```

## Sync, then run

A backtest reads the local cache, so download a range before you run it. Sync also downloads
the 1m candles from before the range that the gates and the diagnostics read (about 7, 21 or 85
days for 5m, 15m and 1h; see Diagnostics and how to read them). Signals that read long SMT
cycles can need older candles still (up to about 15 days on 5m); a Run or a strategy finder
downloads any that are missing, once, so the first run after a sync may need the network.

1. Sync the Polymarket markets and prices and the Binance 1m candles of the range:

   ```
   uv run python -m po3bt.data.sync --asset btc --duration 5m --start 2026-10-14 --end 2026-10-21
   ```

   `--asset` is btc, eth, sol, xrp or doge and `--duration` is 5m, 15m or 1h; both take several
   values (`--asset btc eth --duration 5m 15m`). The dates are UTC days, and
   `--end` is exclusive. The Sync data button in the app does the same for the sidebar range.

   Running the same in the app starts a background job, so you can keep working (see Jobs
   below).

   The first sync of a long range takes a while: tens of minutes for months of 5m markets. It
   prints `fetched X/Y slugs` as it goes. Stopped or failed syncs resume where they left off when
   you run them again, and markets already stored as resolved are not fetched again.

2. Start the app, set the same range in the sidebar and press Run:

   ```
   uv run streamlit run app/streamlit_app.py
   ```

## Decision modes

The Decision mode radio in the sidebar sets when a window is decided. Either way there is at
most one bet per window, held to resolution.

- **After close** (default): the window is decided when it opens, from the timeframe bars that
  have closed by then, and priced as the Fill model sets (see Fill models).
- **Intrabar**: the window is replayed minute by minute. At minute k = 1..N every selected
  timeframe is read on its bar still forming at the window start plus k minutes, built only
  from 1m candles that ended before that moment (the chart's, and for the SMT those of the
  correlated assets too). The first minute at which the rule fires places the bet, priced as
  the Fill model sets, from that minute on. A window where no minute fires has no bet.
  All three signals work in this mode.

N is the Last decision minute. It defaults to half the window (5m: 2, 15m: 7, 1h: 30) and
cannot be more than the window length minus 1, so part of the window is always left to run.
The session, hour and weekday filters and the holdout go by the window start in both modes.

## Fill models

The Fill model select in the sidebar's Bet section sets the price a bet is filled at. The
bet is decided at the decision time, and the order reaches the market Latency (s) later
(default 2 s).

- **Next quote after the decision** (default): the first Polymarket quote at or after the
  decision plus the latency, no more than Max wait (s) later (default 90 s). Windows with no
  such quote have no bet ("No quote in time"). This is conservative: the price may include
  moves after the decision. When more than 20% of the bets are filled more than 60 s after the
  decision, the results page says so.
- **Real trades (Data API)**: the stake walks the real taker buys of the market in the Fill
  window (s) after the latency (default 10 s). Windows with too few buys have no bet ("Not
  enough real trades in the fill window"). It needs the trades of the markets in the cache;
  a window without them is "Real trades not synced". After a run on another fill, press Sync
  real trades for these bets to download the trades of the markets that run bet on, then run
  again with this fill. It starts a background job (`po3bt.data.sync_trades`).
- **Last quote before the decision**: the last quote at or before the decision. It is
  optimistic and not tradable: those prices predate the decision, and since the TWAP rule
  (5m markets from 2026-08-14, 15m from 2026-08-07) and in intrabar mode no order could have
  been filled at them. It is kept only to compare with older results; a run on it shows a red
  banner.

The Trades table shows the Fill delay (s) of each bet, from the decision to the fill.

## Coverage gate

A run needs the range's markets in the cache. Run refuses when fewer than 95% of the
range's expected windows are synced, and names the share, rounded down so it never reads as
95% below the minimum. A range none of whose windows has closed yet says "No window of this
range has closed yet." instead, as there is nothing to sync. Tick Run anyway on partial data
to run on what is stored: the Health panel then shows the `coverage` error above the results,
as they do not represent the range.

The Skipped windows table on the results page counts every window of the range, including
the ones not closed yet, so its coverage line can read lower than the gate's and Health's,
which count closed windows only.

## Jobs

Sync data and Sync real trades for these bets run in the background, as detached processes
that survive a closed browser tab. The Jobs panel in the sidebar lists them with progress
and a Stop button. Only one job of a kind runs per market and duration at a time. While a
strategy finder run of a market is running, Sync data and trades syncs of that market are
refused, and a finder is refused while one of them runs, so a search does not read data that
changes under it. Stopped or failed jobs resume where they
left off when you start them again; a job that fails says why in the panel. A finished sync or
trades sync clears the results on the page, as they predate the new data. Job files and logs
are in `runs/jobs` (`PO3BT_JOBS`); nothing prunes them, so delete old ones by hand.

The trades job can also be run by hand, with one market slug per line in a file:

```
uv run python -m po3bt.data.sync_trades --asset btc --duration 5m --slugs-file slugs.txt
```

## Presets

A preset is a named set of strategy settings (everything but the asset, duration, range and
holdout). Pick one in the sidebar to fill in the controls, or save the current controls under
a name. Built-in presets are in `strategies/`; those you save go there too, as JSON
(`PO3BT_STRATEGIES`). A preset holds the gates too (see Gates). A preset the sidebar cannot
hold, for example one that sets a section the signal hides to something other than its
defaults, shows an error and leaves the sidebar as it was.

## Signals

The Signal radio in the sidebar sets what a window bets on. Either way there is at most one bet
per window, held to resolution, and the mode, filters and holdout work the same.

- **Mid reaction** (default, signal A): a candle reacts at the mid line of a PO3 band. The
  Indicator timeframes, Rule, Mid reaction and PO3 sections set it.
- **SMT** (signal B): the chart makes a new high or low of a New York time cycle that its
  correlated assets do not confirm. A bullish SMT bets Up and a bearish one Down. The SMT section
  sets it, apart from the Indicator timeframes and Rule:
  - SMT timeframes, SMT rule and SMT N: the timeframes read and how many must fire.
  - SMT cycles: the windows compared. The default is the indicator's (3M to W). A cycle runs
    only on timeframes up to a limit, and the section names the selected cycles that run on none
    of the chosen timeframes.
  - SMT state: New (the line was created on the bar read), Forming (forming in the current
    cycle window, the default), Carried over (from an earlier window, protected and still on
    the chart) or Any SMT on chart (forming or carried over).
  - Minimum correlates: how many correlated assets must diverge. BTC is compared with ETH, SOL
    and ADA, ETH with BTC and SOL, SOL with BTC and ETH, and XRP and DOGE each with BTC, ETH
    and SOL.
  - Tolerance (%): a correlate diverges only if it misses the previous high or low by more than
    this percent of its price.
- **Confluence** (signal C): the mid reaction and the SMT point the same way. After close,
  Look-back K is 0 when the SMT must point that way as the window opens; above 0 it may have
  formed up to K windows earlier. In intrabar mode there is no K: both must point the same way
  at the same minute.

In intrabar mode the SMT is read on each SMT timeframe's bar still forming, against the
correlated assets' bars forming then, so it can fire before the bar closes, and on a bar
whose divergence is gone by its close. An asset without a candle yet in its forming bar keeps
its last value.

Reading the results of an SMT or Confluence run:

- **Signals disagree** in the skipped windows is a window whose signals point both ways, or
  whose own bar fired a bull and a bear SMT at once. With many cycles selected this can be most
  windows: pick fewer cycles or raise Minimum correlates.
- A warning says how many bets come from an SMT that already triggered an earlier bet. Those
  bets are not independent, so the p-value overstates the certainty. An SMT is one line: the
  same timeframe, longest fired cycle and direction, from the bar that created it. Under the
  warning, "First bet per SMT line only (independent)" repeats the n, win rate, break-even
  and p-value tiles for the first bet of every line, per sample.
- The Trades table adds two columns. SMT cycles lists the cycles that fired, and Overlap says
  "yes" on a bet whose SMT already triggered an earlier bet. An SMT run has no Level and Mid
  columns, as its bets carry no PO3 level.
- The Signal and SMT cycle breakdown tabs split the bets by signal and by the longest fired
  cycle, the one whose line is drawn.
- The trade drill-down draws the SMT line the bet reacted to, from the longest fired cycle.

The SMT engine is a port of the indicator's. [docs/parity.md](docs/parity.md) explains how to
check it against a TradingView export.

## Gates

Gates drop signals before they become bets. They are in the sidebar's Gates section, and a
strategy finder row can set them too. A window a gate drops is counted as "Gated by a signal
filter" in the skipped windows. Every gate is off by default.

- **Trend** (With the 1h trend / Against the 1h trend): keeps bets whose side is with or
  against the 1h trend. The trend is the sign of the last 1h close known at the decision
  minus the 1h close 12 bars earlier. A flat trend is neither with nor against, so it is
  dropped when this gate is on.
- **Volatility** (Low / Mid / High): keeps bets whose volatility sits in this third. The
  volatility is the ATR(14) / close of the last closed bar of the market's duration, ranked
  against the previous 2016 bars. With fewer than 504 bars of history it is unknown, and an
  unknown volatility is dropped when this gate is on.
- **Min strength**: drops mid reactions whose close is less than this far past the band mid,
  in half-band widths (1.0 is the band edge). 0 means no minimum.
- **First touch only**: keeps only the first signal on a level and side, so a level that
  fires again within the next 3 windows is dropped.

Trend and Volatility work with every signal. Min strength and First touch only work on the
signals that read the mid reaction (Mid reaction and Confluence): the sidebar hides them for
the others, and a hidden gate reads as off.

Every gate you try is one more configuration, so a gated result needs the holdout and the
"configurations tried" count even more.

## Diagnostics and how to read them

A run's results page has a Diagnostics tab. It is built from the in-sample bets only, the
ones before the holdout, and labelled so: the holdout must not help choose what to look at.
The report's Accuracy, Conditions and Horizon sections come from the same bets.

The volatility and trend conditions read candles from before the range: about 7, 21 or 85
days of 1m candles before the first bet for 5m, 15m and 1h markets. Sync downloads them with
the range (from the start minus the longest of these for the durations synced), and a Run
downloads any still missing. It is a one-off: complete months are cached for good. If they
cannot be loaded, the run goes on without those two conditions, and the Health panel and the
report say "Features unavailable" with the reason.

- **Accuracy**: the hit rate, `p vs 0.5` (two-sided binomial test of the hits against a coin
  flip), the **excess over price** (the hit rate minus the mean entry price, before fees) and
  its 95% interval (the day-block bootstrap of the bets with the fee set to 0).
  - A hit rate above 0.5 means the signal carries information about the direction.
  - It is not yet an edge: the market price already knows part of it. The excess over the
    price is the edge before fees, and it must be positive with the interval clear of zero,
    and then survive the fees, before the signal can pay.
- **Conditions**: the hit rate and excess of every group of a condition (volatility bucket,
  trend relative to the bet, strength bucket, first touch, session, hour, weekday, level
  kind, timeframes, regime), tested against the hit rate of the other groups of the same
  condition. The p-values are corrected over all rows (Benjamini-Hochberg, `q`). A group
  **stands out** when q < 0.10 and it has at least 100 bets. Flagged rows come first.
  - A flagged group is worth a gate, not proof. With dozens of groups a few will stand out
    by chance, and you chose which to look at after seeing the data. Gate it, run again, and
    let the holdout judge the gated strategy: it never saw the choice.
- **Horizon**: the hit rate of the bet's direction against the market k - 1 windows later
  (k = 1 is the bet's own window). A hit rate that fades to 0.5 by k = 2 is a signal that
  reads a move the market has priced in by the next window; one that stays above 0.5 reads
  something that lasts.

## Health checks

Above the results, the Health panel lists what is wrong or worth knowing about the run,
errors first, then warnings, then notes. An empty panel says no problems were found. The same
list is in the run's report.

| Code | Level | Meaning |
| --- | --- | --- |
| `coverage` | error | Less than 95% of the range's windows are synced (the run was forced with Run anyway on partial data), or none of its windows has closed yet. |
| `coverage_month` | warning | A month of the range has under 80% of its windows synced. |
| `last_quote` | error | Prices come from quotes before the decision: not tradable under TWAP or intrabar. |
| `fill_delay` | warning | More than 20% of the bets were filled more than 60 s after the decision. |
| `lost_signals` | warning | More than 10% of the signals got no price or no fill. |
| `few_big_wins` | warning | The run is profitable, but not without its 10 best bets. |
| `clustered` | note | More than 20% of the bets repeat a level and side within 3 windows. |
| `cluster_flip` | warning | The first bet per level has the opposite edge to all bets, so repeats drive the result. |
| `mixed_regimes` | warning | The range mixes resolution rules (regimes). |
| `few_bets` | warning | Fewer than 200 bets. |
| `clustered_significance` | warning | Significant per bet (p < 0.05) but not per day (the day bootstrap p), because bets cluster in days. |
| `small_holdout` | warning | The holdout has fewer than 50 bets. |
| `fee_unknown` | warning | Windows were skipped for want of a usable fee schedule. |
| `unresolved` | note | Windows are not resolved yet. |
| `worth_a_gate` | note | Condition groups stand out in Diagnostics. |
| `features_unavailable` | warning | The volatility and trend features could not be built (candles missing offline, a damaged file) or a diagnostics table failed; the reasons follow. |

## Reports

Every Run writes a Markdown report next to the run log: the settings and their hash, the
summary of each sample, the health checks, the accuracy, the conditions that stand out, the
horizon, breakdowns by session, level kind and month, and the coverage. The results page shows
the report's path and a Download report button. Reports are in `runs/reports`
(`PO3BT_REPORTS`) as `<UTC time>-<asset>-<duration>-<hash8>.md`, where `<hash8>` is the first 8
characters of the settings hash, and the run log line of the run (`PO3BT_RUNLOG`) names its
report. Reports are for comparing runs; the log is for
counting them.

A strategy finder run writes its own `report.md` into its run folder (see below).

## Strategy finder

The Strategy finder page searches many configurations on a range and tells you whether any
of them has an edge you should believe. Most of the time the answer is that none does.

**What it searches.** The search space is the signals (Mid reaction, SMT, Confluence,
Baseline), the decision modes, and each signal's settings: timeframes and rules, the mid
reaction and PO3 settings, the SMT cycles, state, correlates and tolerance, the confluence
look-back, the gates, and the intrabar minute. Nine baselines (always Up, always Down, pre-start
drift, and momentum and mean reversion at 1, 2 and 3 windows) are always run. Budget sets how
many configurations are sampled at random (Seed makes the sample repeatable). Each is
backtested once, and then looked at under a few filters on the session and the price cap,
which do not need another backtest.

**Regime.** `current` (the default) searches only the windows under today's resolution rule,
the TWAP rule: 5m markets from 2026-08-14 and 15m markets from 2026-08-07, so it moves the
start of an older range up (1h markets keep the whole range). `all` searches the whole range,
whatever rule each window resolved by. Under the Regime select the page names the date the
search really starts on.

**Walk-forward on unseen folds.** The range before the holdout is cut into folds, weeks for
a range under six months and calendar months for a longer one. For every fold from the third,
the finder picks the best candidate using only the bets before that fold, and then scores
that pick on the fold, which it has not seen. The out-of-sample bets of all the picks form the
walk-forward result. A configuration that was chosen because it looked good in the past is
judged on the future it did not see.

**Baselines.** The walk-forward result is compared with each of the 9 baselines like for
like: in every fold, the baseline is taken on the same session and price-cap filter as that
fold's pick. A baseline that makes more money than the walk-forward beats the finder, because
a simple rule would have done better.

**The locked holdout.** The last part of the range (Holdout, 20% by default) is never used to
select anything and is hidden until you press Reveal holdout, after ticking the confirmation.
Until then, Open in backtester hands over settings that end at the UTC midnight at or before
the holdout's start, so a backtest of them cannot show it, and Save as preset is disabled with
the caption "Saving is locked until the holdout is revealed — a preset has no date range, so
it could run on the holdout." After a reveal it saves as usual. Each reveal is logged
(`runs/reveals.jsonl`, `PO3BT_REVEALS`) per asset, duration and range, and the page says
"Holdout revealed N times on this range or an overlapping one". From the second reveal on it
warns that the holdout is no longer clean: you have looked at it before, perhaps tuned
against it, so its answer counts for less. Pick the range and the holdout once, and reveal
once.

**In the backtester.** The handed-over range is the search's own data, so its Holdout column
is not a holdout for the finder's choice. While the sidebar holds exactly the handed-over
settings, the Backtest page warns above the tiles: "Selected by the strategy finder on this
range: the Holdout column here is in-sample for that search (the finder scored N
configurations × M filters). The finder's own holdout from <date> is locked." (after a reveal
it names the In-sample column instead, and says revealed). The warning goes as soon as a
setting changes. A finished search also logs every configuration it scored in the run log
(`PO3BT_RUNLOG`), so the page's "configurations tried" count includes the search.

**How to read the verdict.** The banner at the top is one of:

- **No proven edge** (red), with the checks that failed. This is the expected answer for most
  ranges, and it is a result, not a failure: the market is hard to beat and a search over
  hundreds of configurations finds lucky ones that do not last.
- **Passed pre-holdout checks — reveal the holdout to confirm.** (yellow).
- **Tradeable candidate** (green): it passed everything, including the holdout. The holdout's
  number of bets and edge are shown beside it (and in `report.md`): an edge on a handful of
  holdout bets is weak evidence.

The checks are: the walk-forward edge is above 0; its day-bootstrap p-value is below 0.05; at
least 200 walk-forward bets; no baseline made more money; the recommendation still has an
edge at +1 cent per share (a fill one cent worse); it is positive in at least 60% of the
folds; and, once revealed, the holdout edge is above 0. Read the leaderboard's `p (Holm)`
too, which corrects the p-value for all the configurations looked at. Pick stability, the
share of folds that chose the recommendation, says how settled the choice was. The
leaderboard ranks every candidate the profile can score; its Eligible column says which have
the bets to be recommended (min bets per fold × folds, twice that under conservative), and
Recommended marks the recommendation. A strategy's description is the filtered strategy, as
the backtester runs it (the filter's sessions and price cap), followed by the filter's id.

**Profiles.** The Profile select (`conservative`, `balanced`, `aggressive`) changes how a pick is
selected and nothing about the verdict: the checks above are the same for every profile.
`conservative` ranks by a stricter lower bound of the win rate against the break-even (z =
2.33), needs twice the bets per fold, and searches only tight price caps (0.55, 0.52). `balanced`
uses z = 1.65 and the caps 0.99, 0.60, 0.55 and 0.52. `aggressive` ranks by training PnL among
candidates whose lower bound (z = 1.0) beats the break-even, and searches the caps 0.99 and
0.60. The profile is written into the run's spec and shown in its report.

**Sync the whole range first.** The finder refuses a range with under 95% of its windows
synced, and the SMT signals need the Binance candles of the correlates. Sync the
asset for every duration and the whole range before you start, for example:

```
uv run python -m po3bt.data.sync --asset btc eth --duration 5m 15m --start 2026-01-01 --end 2026-10-01
```

`--asset` and `--duration` take several values, and `--cache-dir` the cache. The Binance
candles of each asset's correlates (for SMT signals) are downloaded along with it.

With Fill set to Real trades the finder also needs the trades: it refuses a range where fewer
than 95% of the stored markets have synced trades ("Only X% of the range's markets have synced
trades"), because every window without them would be skipped and the search would read as no
edge. A Sync does not fetch trades; sync them first with Verify with real trades or the
trades sync CLI (see Jobs), with the range's slugs.

**The job, resume and the bets cache.** Start runs `python -m po3bt.search` as a background
job (see Jobs): follow it in the sidebar, stop it, or close the tab. Each configuration's
bets are written to a cache under `runs/search/cache` (`PO3BT_RUNS`) as soon as it is
backtested, and the cache is shared by the finder runs of the same data. A stopped or failed
search resumes where it left off when you start the same search again, and any search reuses
the cached bets of a configuration already backtested on the same data. A new Holdout % or a
trades sync (for a Next quote search) keeps using the same cached bets. Each change of the
stored markets or prices starts a new cache folder (`runs/search/cache/<asset>_<duration>_<id>`)
and nothing prunes the old ones: delete them by hand when they take too much space. Each run's
files are in `runs/search/<start time>`: `spec.json`, `report.json` and `report.md`; the page
shows the report's path and a Download report button.

```
uv run python -m po3bt.search --spec runs/search/<run>/spec.json --run-dir runs/search/<run> --workers 4
```

**Memory.** Each worker holds the candles and series of the configuration it runs, which can
reach GBs per worker on long 1m ranges (a year of 1m SMT data is the heavy case). Lower
Workers on the page (`--workers` by hand) if memory is short; the default is the number of
CPUs minus one. The parent process, which selects and writes the report, holds the bets of
every configuration at once: it reads only the 9 bet columns it needs and keeps each
configuration's bets once (a filter is a list of row positions into them), about 150 bytes
per bet. Hundreds of configurations on a long range with Regime "all" (millions of bets) can
still take a few GB there.

**Verify with real trades.** The finder prices bets by the Fill you chose (next quote or real
trades). Verify with real trades downloads the real trades of the recommendation's bets (the
holdout's too, once revealed) as a background job, and Re-run with real trades then backtests
the recommendation priced by them. If the edge does not survive its real fills, it was a
quote artifact.

## CFDs and FX: live alerts, trade research, the indicator ports

The same indicator code also runs on OANDA (CFDs, FX, metals) and Binance data:

- [docs/live.md](docs/live.md): `python -m po3bt.live` polls the feeds, runs PO3 and the SMT
  engine per instrument and timeframe, and sends new / gone / protected / broken SMTs to
  Telegram; a systemd unit and a setup script deploy it to a small Linux VM.
- [docs/cfd.md](docs/cfd.md): `python -m po3bt.cfd` trades the SMT on several timeframes in R
  (walk-forward, locked holdout, random-direction baseline, Holm / BH), or runs the 90-minute
  Purge -> SMT -> MSS setup checklist with `"mode": "checklist"`.
- `po3bt.indicator` ports the rest of the TradingView scripts, each with its Pine line numbers
  in the docstrings: `htf_levels` (Year / Quarter / Month level SMT), `csd` (CSD and the PO3
  zones, Goldbach levels), `fvg` (FVG, iFVG, SMR), `liquidity` (projected and engineered
  liquidity, taken or standing), `opens` (true opens, OH / OL, NWOG / NDOG) and `tmu` (the TMU
  cycles, sessions, previous day / week / month, PCH / PCL and the higher-timeframe AMD).

## Where files go

- `PO3BT_CACHE`: the data cache. Default `./data`. The sync CLI also takes `--cache-dir`.
- `PO3BT_RUNLOG`: the log of backtest runs, and of the configurations the strategy finder
  scored, behind the "configurations tried" count. Default `runs/runs.jsonl` in the repository.
- `PO3BT_REPORTS`: the run reports. Default `runs/reports` in the repository.
- `PO3BT_JOBS`: the job files and logs. Default `runs/jobs` in the repository.
- `PO3BT_STRATEGIES`: the presets. Default `strategies` in the repository.
- `PO3BT_RUNS`: the strategy finder's runs and bets cache. Default `runs` in the repository
  (`runs/search`).
- `PO3BT_REVEALS`: the log of holdout reveals. Default `runs/reveals.jsonl` in the
  repository.

The default cache and run folders are git-ignored.
