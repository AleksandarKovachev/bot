# Parity check: TradingView vs the Python port

The backtester re-implements the "ICT PO3 Streamlined" indicator in Python. This check proves
the port matches TradingView bar for bar: the PO3 size and the dealing range exact to the tick,
and the SMT state of every cycle exact, both while it forms and while it stands on the chart.

The indicator (v27.11) has a "Parity export" input. When it is on, seven hidden plots appear in
the Data Window, and TradingView's "Export chart data" writes them as CSV columns:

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

1. Compile v27.11 (`reference/ICT PO3.txt`) in the Pine Editor and add it to the chart.
2. Open `BINANCE:BTCUSDT`. Use one chart per timeframe: 1m, 3m, 5m, 15m and 1h.
3. In the indicator settings, open the "🧪 Parity" group and turn on "Parity export (data
   window)". Leave every other input at its default, because the port computes the defaults:
   - PO3, DR Width and Multiplier on Auto, Spot asset empty, DR Shift 0;
   - SMT Symbol Mode Auto, all three tickers on, tolerance 0;
   - the cycles 3m to Week on, and Month, Quarter and Year off.
4. Reload the chart (refresh the browser tab) just before you export.
5. Scroll back until more than 2 weeks of history are loaded. A cycle's SMT state is compared
   only from that cycle's second rollover in the export on, so W is compared from the export's
   second Monday, up to 2 weeks in. On 1m and 3m your plan's bar limit may stop you short of
   that; the report then lists W as "not compared".
6. Export straight away. Open the chart menu, choose "Export chart data…", pick the time format
   "UNIX timestamp", and export all loaded bars: do not narrow the range.
7. Save the file as `tests/parity/fixtures/btc_5m_<date>.csv`. The name must be
   `<asset>_<tf>_<anything>.csv`, for example `btc_15m_2026-10-22.csv`. The tool reads the asset
   and the timeframe from it.

Why reload and export everything:

- **The same first bar.** The port starts on the export's first bar, the way the indicator
  starts on the first bar TradingView loaded. Some values depend on the bars before that one:
  - the ATR that sizes the PO3 seeds itself on the first bars;
  - the SESS windows and the protected SMT levels carry over from earlier windows.

  They match only when the export starts on the first bar the indicator computed.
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

The tool downloads the Binance 1m candles for the chart and its SMT correlates (ETH, SOL and ADA
for BTC) into the cache the first time. `--cache-dir DIR` picks the cache, and `--tick 0.01` is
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
with "lacks the columns PX …". In the seven `plot(...)` lines under "Parity export" in the Pine,
temporarily change `display=display.data_window` to `display=display.all`, export again, and
then change it back.
