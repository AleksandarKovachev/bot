# CFD research: SMT trades scored honestly

`python -m po3bt.cfd` tests SMT strategies on one CFD (gold, silver, an index, an FX pair) as
real trades: entry, stop, target, exit, in R multiples (1R = the distance from entry to stop).
It uses the same protocol as the Polymarket backtests, so a good-looking result has to survive
out-of-sample data, a locked holdout, a baseline and the number of strategies tried.

## What a strategy is

- **Signal timeframes** (`tf_sets`): the SMT is read on each of them, e.g. 1m + 5m, the way you
  read several charts at once. `rules`: `any` one fires, or `all` agree; a conflict (one bullish,
  one bearish) is no trade.
- **Bias timeframe** (`bias_tfs`, optional): trade only in the direction of an SMT standing on a
  higher timeframe's chart (top-down), e.g. 5m signals only with a 1h SMT of the same side.
- **State** (`states`): `new` (the bar the SMT appears), `forming`, `carried` or `on_chart`.
- **Trade**: enter at the open of the next 1m candle; the stop sits beyond the SMT extreme (the
  high of a bearish SMT) plus `stop_buffer`; the target is `target_r` x risk (`rr`), the dealing
  range's EQ (`eq`) or its far edge (`dr`); exit after `max_hold_hours` at the latest. A 1m
  candle that reaches both the stop and the target counts as a loss. `cost` is the round-trip
  spread plus commission, in price units (e.g. 0.35 for gold at a 35-cent spread).
  A stop so tight that the cost is over `max_cost_r` (default 0.25) of the risk is skipped, and
  so is one closer than `min_risk`: such a trade cannot be taken, and its R would swamp the mean.

The grid is every combination; the report says how many were tried.

## How to read the report

1. **walk-forward out-of-sample**: each week (or month, for long spans) is traded by the strategy
   that scored best on everything before it. This is the number to believe.
2. **random-direction baseline**: the same entries and stop distances with a coin-flip direction.
   If the strategy does not beat it clearly, the "edge" is timing or volatility, not the SMT.
3. **locked holdout**: the last `holdout_weeks` are never looked at while choosing; the final
   pick is scored there once. Re-running after you looked at the holdout makes it useless.
4. **candidates**: each strategy's training-span numbers, with `p_value` (one-sided t-test of
   mean R > 0) and its Holm and Benjamini-Hochberg adjustments for the number tried. A raw
   p = 0.03 out of 90 strategies is expected by chance.

`p_boot` resamples whole days of trades (same-day trades are not independent). Breakdowns by
timeframe, session, hour and weekday come from `po3bt.cfd.metrics.breakdown` on the saved trades.

## Run it

```
export OANDA_TOKEN=...   # a free OANDA practice token
cp config/cfd.example.json config/cfd.json
uv run python -m po3bt.cfd --config config/cfd.json --out runs/cfd/gold
```

The 1m candles are cached per day under `data/oanda/`; the first run of six months downloads
about 180 days per symbol. Timeframes 30m and 4h are UTC-aligned buckets of the 1m data.

For the Vantage NAS100 example, install the connector and run:

```
uv sync --extra mt5
uv run python -m po3bt.cfd --config config/cfd.vantage.example.json --out runs/vantage/nas100ft
```

The example's `cost: 1.7` is a reference spread snapshot, not historical spread data; replace it
with an appropriate round-trip spread plus commission estimate and rerun at a higher cost too.
It tests `new` versus `on_chart`, individual and combined 1m/5m/15m signals, `any` versus `all`,
optional 1h bias, and three target types. Keep the holdout locked until strategy choices are done.

## Pattern research on the cached indices

`uv run python -m po3bt.cfd.pattern_report --out runs/vantage/patterns/cost1x` runs the pattern
families of `po3bt.cfd.patterns` on the cached NAS100ft, SP500ft and DJ30ft (each against the
other two; no feed needed): the London / Asia / previous-day sweep in NY AM (with and without an
SMT on the sweep), CSDs at the PO3 range edges (all day or in the killzones), the 90-minute
checklist at market (strict, without filters, without the SMT, MSS only), the opening-range break
(a control), the midnight-open fade and the SMT on 15m / 30m / 1h. Each signal set is traded with
two targets fixed before the run. The report pools the three indices (the same rules on all of
them), picks one candidate per week by walk-forward, scores the final pick once on the locked
last 4 weeks, compares a random-direction baseline and adjusts the p-values (Holm / BH);
`--cost-mult 2` reruns it at double cost. `runs/vantage/research-notes.md` keeps the findings.

## The Liquidity Sweeper and the Matrix setups (v2)

`po3bt.indicator.sweeper` builds the liquidity book of 1m bars: the Asia (18:00-02:30 NY),
London (02:30-07:00), NY AM (07:00-11:30) and NY PM (11:30-16:00) highs and lows, PD / PPD / PW
(issued fresh each trading day), today's nine 90m cycles, the last 3 finished 30m candles of the
session and 15m swings. Each level carries its sweep (the first 1m bar beyond it after its
window) and purge (the first 15m close beyond it), so its state is untapped, just swept or
purged; `liquidity_table` gives the Po43 LIQUIDITY rows, `correlate_sweeps` / `smt_mark` the
correlated market's check (only one of the two swept the level: a possible SMT).

On the chart the Sweeper lives in ICT PO3 v28.3's Projected Liquidity (`reference/ICT PO3
v28.3.txt`), ported in `po3bt.indicator.liquidity`: Asia 18:00, NY AM / NY PM, optional 90m
cycles and 30m candles, sweep states (a wick: Just Swept, dotted; a 15m close beyond: Purged),
Nearest Only for the D / W / M levels and an optional liquidity table; respected levels stay
hidden. `python -m po3bt.liquidity_parity FILE` checks a TradingView export against the port
([docs/parity.md](parity.md)).

`po3bt.cfd.matrix` finds the two setups of the Po43 indicator on that book: Purge & Revert (a
London / NY AM / NY PM 90m cycle takes the previous cycle's high or low, then the first of an
MSS and a reclaim that follows a close beyond) and Sweep Reversal (one armed level per session
block and side, reclaimed by a 1m close back inside), with failed levels, T1 / T2 from the
session / cycle / day levels, the reclaim gap's limit entry, an ATR stop and the tags (cycle,
30m phase, macro, order flow, SMT). `tests/replay` checks both against the values the
screenshots show on our bars (`data/vantage` is tracked, so the replays run offline).

The Sweeper and the engine also run on bars of any length that divides 30 minutes (30s to 30m:
`build_matrix_inputs(chart, tf_s=300)`): the cycles start at 02:30 and the 30m candles on the
half hour, so only those bars start and end on their edges. Every "1m close", the swing, the
ATR(14) and the gap's two bars are then the chart's own bars; 1m is the validated length. A 15m
candle closes with the bar that reaches its end, so a candle whose last minute is missing has no
close and no purge.

ICT PO3 v28.5 (`reference/ICT PO3 v28.5.txt`) draws both setups on TradingView: master switch
"Setups (Po43)" in the Features group, then Purge & Revert / Sweep Reversal in "🎯 Setups (Po43)".
It runs these rules on the chart's own bars (charts whose bar divides 30 minutes) with its own
level book (sessions, 90m cycles, PD / PPD / PW, the last 3 finished 30m candles; no 15m
swings), settles each setup two bars after its decision (when its entry gap is final), and shows
a LONG / SHORT bubble at the extreme with the details on hover, four setup rows on top of the
Liquidity Table and the alerts Setup Long / Short / Filled. `python -m po3bt.setup_parity`
checks an export against this engine bar by bar ([docs/parity.md](parity.md)); the first full
export check of v28.5 is still to be run.

`python -m po3bt.cfd.matrix_report` backtests every variant of `matrix_grid()` (setup x
confirmation x SMT x A / M phase x order flow x gap or market entry x T1 / T2 plan or 2R) the
same way as the pattern report. Its last 4 weeks hold the replay days, so its numbers are
exploratory until a clean holdout exists (older months or later days).

## Use the logged-in Vantage MT5 terminal

Install the optional Windows connector with `uv sync --extra mt5`, then set `"feed": "mt5"`
and the terminal's optional `mt5_path` in the local config. No broker password is read from the
config: the connector uses the terminal session that is already logged in. Use the broker's
exact symbol names, such as `NAS100ft`, `SP500ft` and `DJ30ft`, and `mintick: 0.01` for these
contracts. Their 1m bars are cached under `data/vantage/<symbol>/` with MT5 tick volume.

MT5 gives bar times on the broker's server clock, not in UTC. Vantage's runs at New York + 7 h
all year (UTC+2 in winter, UTC+3 in summer, switching with US daylight saving; the daily candle
opens at 17:00 NY = 00:00 server), and the feed converts it to UTC (`"mt5_server_clock": "ny+7"`,
the default; `"utc"` for a server on UTC). A cache written before that conversion is rewritten
into UTC days once on the next load (the file `CLOCK-UTC` marks it); every session, cycle and
killzone of the research depends on it.

The cache follows the terminal's historical-bars setting. The committed research cache starts
at 2020-09-28 UTC for all three symbols, the first common date with bars for `NAS100ft`,
`SP500ft` and `DJ30ft`. With “Max. bars in chart” set to Unlimited, the logged-in Vantage
terminal exposed history back to 2012-06-21, but the older bars are kept out of this shared-range
cache. The available range depends on what the broker retains for the account and symbol. The
current UTC day is refreshed on each run and cached as a partial file until it closes.

## The 90-minute setup checklist

`"mode": "checklist"` (see `config/cfd.checklist.example.json`) runs the Purge -> SMT -> MSS
setup of `po3bt.cfd.setup` instead of the SMT grid. On the `tf` bars (5m by default):

1. **Time**: only the TMU 90-minute cycles LO M, LO D, AM M and AM D (`labels`).
2. **Purge**: the cycle takes the previous cycle's high (a short) or low (a long). The purge
   bar's close must be in premium for a short, above the PO3 EQ and the 00:00 NY open
   (`premium`), and the last two completed 90m cycles must have made lower highs and lower
   lows (`order_flow`). Then the setup is armed.
3. **SMT**: a new 30M or 90M cycle SMT of the setup's side from the purge on. Required.
4. **Confirmation** (`confirm`), from the SMT bar on: a CSD of the side, or an MSS (a close
   through the last swing confirmed before the purge, `swing_n` bars each side). It must come
   before the cycle ends.
5. **Entry** (`entry`): a limit at the CE of the newest open FVG of the leg from the purge to
   the confirmation (waits `entry_window_s`; T1 trading first is a miss), else at market.
6. **Stop** beyond the purge extreme (+`stop_buffer`); **T1** the previous cycle's opposite
   extreme; **T2** the nearest untaken session or previous-day level beyond T1. At T1,
   `t1_share` exits and the stop of the rest moves to the entry.
7. Every purge is logged in `setups.csv` with its status (filtered / dropped / missed /
   skipped / filled), the reason and the R. The report prints the funnel and breakdowns by
   cycle, SMT cycle, confirmation, entry kind and exit.

The checklist has no parameters fitted to the data, so there is no walk-forward: the numbers
are in-sample counts. Trust them only after about 100 filled setups, and compare instruments
and periods before changing a rule.
