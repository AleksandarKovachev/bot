# Parity check: TradingView vs the Python port

The backtester re-implements two TradingView indicators in Python: the dealing range of "ICT PO3
Streamlined" and the SMT cycles of "ICT SMT Cycles". This check proves the port matches
TradingView bar for bar: the PO3 size and the dealing range exact to the tick, and the SMT state
of every cycle exact, both while it forms and while it stands on the chart.

Both indicators (ICT PO3 v28.1+, ICT SMT v29.8+) have a "Parity export" input. When it is on,
hidden plots appear in the Data Window: three from ICT PO3, four from ICT SMT. With both
indicators on one chart, TradingView's "Export chart data" writes all seven as CSV columns:

| Column              | Value                                                         |
|---------------------|---------------------------------------------------------------|
| `PX po3`            | the PO3 size                                                  |
| `PX dr_low`         | the low of the dealing range (RL)                             |
| `PX dr_range`       | the size of the dealing range                                 |
| `PX smt_form_bear`  | the cycles with a bearish SMT forming in the current window   |
| `PX smt_form_bull`  | the cycles with a bullish SMT forming in the current window   |
| `PX smt_chart_bear` | the cycles with a bearish SMT on the chart, forming or protected |
| `PX smt_chart_bull` | the cycles with a bullish SMT on the chart, forming or protected |

The SMT columns are bit sums, one bit per cycle: 3M = 1, 10M = 2, 30M = 4, 90M = 8, AM/PM = 16,
SESS = 32, D = 64, W = 128, M = 256, Q = 512, Y = 1024. For example, 66 means 10M and D.

## Export a chart

1. Compile both indicators in the Pine Editor and add them to one chart: ICT PO3 Streamlined
   (v28.1 or later) and ICT SMT Cycles (v29.8 or later; v29.8 moved the crypto Week / Month /
   Quarter / Year windows to the 19:00 NY session day, so a v29.7 export differs on Sunday and
   month-end evenings). Copies of both are in
   [reference/](../reference/README.md).
2. Open `BINANCE:BTCUSDT`. Use one chart per timeframe: 1m, 3m, 5m, 15m and 1h.
3. In the settings of EACH indicator, open the "🧪 Parity" group and turn on "Parity export
   (data window)". Leave the other inputs at their defaults, except as listed, because the
   port computes these settings:
   - ICT PO3: PO3, DR Width and Multiplier on Auto, the metals reference off, DR Shift 0;
   - ICT SMT: Correlates Auto with both tickers on (ETH and SOL for BTC), tolerance 0;
   - ICT SMT cycles: tick **3m and 10m** (they are off by default since v29.0), so 3m to Week
     are on, and Month, Quarter and Year are off.
   - ICT SMT "Correlate history (bars)": 0 (all), so no computed bar is older than the
     correlate data.
   - Settings › Calculation › "Calculated bars": the SAME number in both indicators (they
     default to 10000 for ICT PO3 and 2000 for ICT SMT), e.g. 10000 for both. Bars older than
     that export without PX values; the tool skips them and starts on the first computed bar.
4. Reload the chart (refresh the browser tab) just before you export.
5. Scroll back until more than 2 weeks of history are loaded, and choose "Calculated bars"
   to cover them (2 weeks are 4032 bars on 5m, 1344 on 15m). A cycle's SMT state is compared
   only from that cycle's second rollover in the computed bars on, so W is compared from their
   second Monday, up to 2 weeks in. On 1m and 3m your plan's bar limit may stop you short of
   that; the report then lists W as "not compared".
6. Export straight away. Open the chart menu, choose "Export chart data…", pick the time format
   "UNIX timestamp", and export all loaded bars: do not narrow the range.
7. Save the file as `tests/parity/fixtures/btc_5m_<date>.csv`. The name must be
   `<asset>_<tf>_<anything>.csv`, for example `btc_15m_2026-10-22.csv`. The tool reads the asset
   and the timeframe from it.

Why reload and export everything:

- **The same first bar.** The port starts on the export's first computed bar, the way the
  indicators start on the first bar they compute; equal "Calculated bars" make that one bar.
  Some values depend on the bars before that one:
  - the ATR that sizes the PO3 seeds itself on the first bars;
  - each cycle's first window began before that bar, so it is never a reference (v29.6), and
    the SESS windows and the protected SMT levels carry over from earlier windows.

  They match only when the export holds the first bar the indicators computed.
- **No realtime bars.** Bars that closed while the chart was open were computed live, tick by
  tick, and can differ from the same bars computed from history. Reloading recomputes every bar
  from history, which is what the port reproduces.

## Run the check

Run every export in the fixtures folder:

```
uv run pytest tests/parity -q
```

Or check one file:

```
uv run python -m po3bt.parity tests/parity/fixtures/btc_5m_2026-10-22.csv --asset btc --tf 5m
```

The tool downloads the Binance 1m candles for the chart and the two SMT correlates of ICT SMT
Cycles (ETH and SOL for BTC) into the cache the first time. The backtester itself still runs
SMT with the three of `CORRELATES` (ADA too for BTC). `--cache-dir DIR` picks the cache, and `--tick 0.01` is
the tolerance of `dr_low` and `dr_range`.

The command exits:
- 0 when every column matches, or when only the last bar differs;
- 1 on any other mismatch;
- 2 when the export is unusable or the candles cannot be downloaded. Unusable means a missing
  file, missing PX columns, or bars at the wrong timeframe spacing (gaps are fine).

## Read the result

- The report gives the number of mismatching bars per column, then the first 20 bars of each,
  with the time (UTC), TradingView's value, the port's value and, for SMT columns, the cycles
  that differ.
- **SMT bars compared per cycle** lists, for every cycle that runs on the chart's timeframe, how
  many bars had its SMT state compared. A cycle with 0 is marked "not compared", and the verdict
  line says so, e.g. `parity: OK; not compared: W`. Its result is untested: export more history.
  pytest passes but shows a warning.
- **OHLC** is reported separately. A bar whose open, high, low or close differs comes from a
  different feed, and its other columns cannot match either. Look at the feed first.
- **The last bar** of a crypto chart is almost always still forming when you export. When it is
  the only bar that differs, it is ignored: the report prints a NOTE, the command exits 0, and
  pytest passes with a warning.
- When TradingView and the port disagree on anything else, the port is wrong: fix the port, never
  the fixture. If only the W bits differ, check the ISO week numbering first.

## When to export again

- Re-run the 5m and 15m exports after 2026-11-01, when New York leaves daylight saving time.
- Keep one 1h export that spans 2026-03-08, when New York entered daylight saving time.

## If the PX columns are missing

Some TradingView versions leave Data Window-only plots out of the export. The tool then stops
with "lacks the columns PX …". In the `plot(...)` lines under "PARITY EXPORT" in each indicator
(three in ICT PO3, four in ICT SMT), temporarily change `display=display.data_window` to
`display=display.all`, export again, and then change it back.

## Projected Liquidity (ICT PO3 v28.3)

ICT PO3 v28.3 adds four more hidden plots: `PX liq_hi` and `PX liq_lo` (the nearest untapped
projected high above / low below, empty when there is none) and `PX liq_swept_hi` /
`PX liq_swept_lo` (how many projected levels are "Just Swept"). They are checked on their own,
with only ICT PO3 on the chart:

1. Open a 1m chart of a Vantage index CFD (e.g. NAS100ft) and add ICT PO3 v28.3.
2. In its settings turn on **Parity export**, turn off **Engineered Liquidity (MTF)** and the
   **Week** source of Projected Liquidity (from v28.4 both come from requests over history before
   the export, which the port cannot see) and leave every other Projected Liquidity input at its
   default (the command runs the port with the defaults: Asia 18:00, London, NY AM, NY PM, Prev.
   Day on, Week off as above, Month / 90m Cycles / 30m Candles off,
   Max levels 8, Sweep States on with Keep 6). If an input was changed, use "Reset settings"
   in the indicator's settings first.
3. Export the chart data as above.
4. Run `uv run python -m po3bt.liquidity_parity FILE --tf 1m`. It runs the port on the export's
   own bars with the export's dealing range (`PX dr_low` / `PX dr_range`), skips the first 1440
   computed bars (`--skip`: levels older than the export are still missing from the port there)
   and prints the mismatches per plot with the first bars that differ; exit code 1 when any.


## Setups (ICT PO3 v28.5)

ICT PO3 v28.5 draws the Purge & Revert and Sweep Reversal setups of `po3bt.cfd.matrix`. Its
hidden plots are checked with `po3bt.setup_parity`, with only ICT PO3 on the chart:

| Column | Value |
|---|---|
| `PX pd_h` ... `PX pw_l` | the PD / PPD / PW the indicator used (a daily / weekly request below 5m, the chart's own trackers from 5m) |
| `PX book_hi` / `PX book_lo` | the nearest untaken session / cycle / day / 30m level above / below, after the bar |
| `PX setup_pr` / `PX setup_sr` | on the decision bar: +1 long, -1 short, +2 / -2 two of one direction, 9 both directions, else 0 |
| `PX entry_pr` / `PX entry_sr` | the limit on the bar that settles the setup, two bars after the decision (its entry gap is final then) |

1. Open any chart of an index CFD whose bar divides 30 minutes (30s, 1m, 2m, 3m, 5m, 6m, 10m,
   15m, 30m) and add ICT PO3 v28.5.
2. Turn on **Parity export** and the setups to check (a setup type that is off is not
   compared), turn off **Engineered Liquidity (MTF)**, and leave every other input at its
   default (sessions Asia 18:00, London, NY AM, NY PM; the setups' level book runs the
   sessions, 90m cycles and 30m candles itself, shown or not).
3. Export the chart data as above. Only the day-level columns are required; the book and setup
   columns are compared when the export has them.
4. Run `uv run python -m po3bt.setup_parity FILE --tf 1m` (the chart's bar length: `30s`, `5m`
   ...). The engine runs on the export's own bars, with the day levels of the export
   (`PX pd_h` ...), the Sweeper without 15m swings, and no correlated market (PO3 has none).
   It does not compare the first trading day of the export, and prints the mismatches per
   column with the first bars that differ; exit code 1 when any.
5. The day levels are checked against the bars themselves: on a 1m chart a 5000-bar export holds
   about 3.5 trading days, too few for PW and PPD, so add `--history vantage/NAS100ft` (the
   cached 1m bars of the symbol, three weeks before the export) to check them against the
   full history; `--level-tol` (default 0.5) is the price tolerance.

**Late (settle).** Pine learns an entry gap two bars after the decision, so it settles each
setup then. A Sweep Reversal whose fill and stop only the settle can see re-arms the level and
decides again one or two bars later than the engine does; that counts as "late (settle)", not
as a mismatch. Everything else must be identical.
