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

A backtest reads only the local cache, so download a range before you run it.

1. Sync the Polymarket markets and prices and the Binance 1m candles of the range:

   ```
   uv run python -m po3bt.data.sync --asset btc --duration 5m --start 2026-10-14 --end 2026-10-21
   ```

   `--asset` is btc, eth, sol, xrp or doge and `--duration` is 5m, 15m or 1h. The dates are UTC days, and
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
range's expected windows are synced, and names the share. Tick Run anyway on partial data to
run on what is stored: the results then carry a Partial data banner, as they do not represent
the range.

## Jobs

Sync data and Sync real trades for these bets run in the background, as detached processes
that survive a closed browser tab. The Jobs panel in the sidebar lists them with progress
and a Stop button. Only one job of a kind runs per market and duration at a time. Stopped or
failed jobs resume where they left off when you start them again. A finished sync clears the
results on the page, as they predate the new data. Job files and logs are in `runs/jobs`
(`PO3BT_JOBS`).

The trades job can also be run by hand, with one market slug per line in a file:

```
uv run python -m po3bt.data.sync_trades --asset btc --duration 5m --slugs-file slugs.txt
```

## Presets

A preset is a named set of strategy settings (everything but the asset, duration, range and
holdout). Pick one in the sidebar to fill in the controls, or save the current controls under
a name. Built-in presets are in `strategies/`; those you save go there too, as JSON
(`PO3BT_STRATEGIES`). A preset the sidebar cannot hold, for example one that sets a signal
gate the sidebar has no control for yet, shows an error and leaves the sidebar as it was.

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
    and ADA, ETH with BTC and SOL, SOL with BTC and ETH.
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

## Where files go

- `PO3BT_CACHE`: the data cache. Default `./data`. The sync CLI also takes `--cache-dir`.
- `PO3BT_RUNLOG`: the log of backtest runs behind the "configurations tried" count. Default
  `runs/runs.jsonl` in the repository.

- `PO3BT_JOBS`: the job files and logs. Default `runs/jobs` in the repository.
- `PO3BT_STRATEGIES`: the presets. Default `strategies` in the repository.

The default cache and run folders are git-ignored.
