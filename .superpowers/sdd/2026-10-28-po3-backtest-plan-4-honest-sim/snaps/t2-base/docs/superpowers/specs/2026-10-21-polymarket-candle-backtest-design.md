# Polymarket next-candle backtester — design

Date: 2026-10-21 · Status: draft for approval · Repo: `C:\Users\aleksandarnikolaev\IdeaProjects\bot`
(remote `github.com/AleksandarKovachev/bot`). The owner handles git manually; tooling never commits or branches.

## 1. Intent

Polymarket runs recurring crypto "Up or Down" markets: a bet on whether a short window (5m / 15m / 1h / …)
ends at or above its start price. The owner trades with a TradingView Pine indicator, "ICT PO3 Streamlined"
(v27.10), and sees price react when a candle reaches the **mid of a PO3 level band** (RH/RL, the FCL
"fractals", EQ), especially together with a live **SMT divergence**. The question is whether those signals
carry a real, fee-beating edge on Polymarket's Up/Down markets.

This app answers that question honestly. It replays real historical data, computes exactly what the
indicator showed at each moment, places simulated bets the way they could really have been placed (real
entry prices, real fees), and reports whether the result beats the break-even rate by more than luck.
A trading bot is explicitly a later, separate project that is built only if this app finds an edge.

Why this matters: an example "next-candle" backtest the owner saw (not his) showed +138% ROI from a 50.57%
win rate over 352 bets. That rate is a coin flip, and the profit came from loss-chasing stake sizing. This
app must make that kind of illusion impossible to miss.

## 2. Goals, non-goals, anti-goals

**Goals**
- G1. Backtest indicator-based Up/Down bets on Polymarket crypto Up/Down markets with **real outcomes**,
  **real entry prices** (from historical trades) and **each market's own fee schedule**.
- G2. A faithful port of the indicator's logic. A signal fires in the app iff the Pine indicator would
  have shown it at that moment, with no lookahead. Parity is verified against TradingView.
- G3. Settings that mirror the indicator's protocol (PO3 number/Auto, level kinds, SMT cycles and
  correlates, sessions) and the bet rules (timing mode, stake, entry-price rule).
- G4. Results that separate edge from luck: win rate versus the **break-even after fees**, a significance
  check, an out-of-sample holdout, and a visible count of configurations tried.
- G5. Easy to run locally (one command). Free hosting later.

**Non-goals (v1)**
- Placing real or paper orders; any wallet, key or auth.
- v2 signal families: FVG/iFVG/SMR in zone, CSD types, projected/engineered liquidity, OH/OL, opens, gaps.
- Markets other than BTC, ETH and SOL; durations other than 5m, 15m and 1h. 4h and daily windows follow NY
  time and do not align with exchange candles, so they are out of scope.
- Strategy optimisation or parameter search tooling.

**Anti-goals (a failure even if it "works")**
- Any lookahead: using data from after the decision time, including the close of the candle being bet on.
- Assuming a 0.50 entry with no fee as the default result.
- Martingale or any loss-chasing stake sizing. Fixed stake only.
- Showing a pretty equity curve without the break-even, significance and out-of-sample figures next to it.
- Labels computed from Binance candles instead of the market's actual resolution.

## 3. How it is used

One user. A Streamlit page with settings in the sidebar and results in the main area:

1. Choose the market (asset + duration) and a date range.
2. Choose the decision mode, the signal(s) and their settings, the stake and the entry-price rule.
3. Run. See the summary, equity curve, breakdowns and the trade list.
4. Click a trade to see its chart: candles, PO3 bands, the SMT line, and the decision and entry points.
   This is the visual check that the app sees what the indicator shows.

Every run is saved (settings + results) to a local run log, so the owner can compare runs and see how many
configurations he has tried.

## 4. Constraints

- **Stack (builder's call, already explained to the owner):** Python 3.12 managed by `uv`, Streamlit UI,
  pandas/numpy (numba allowed where hot), local Parquet cache, pytest. The owner's system Python 3.9 is too
  old for some dependencies; `uv` provides 3.12. `uv run streamlit run app/streamlit_app.py` must work from a
  fresh clone after `uv sync`.
- Windows 11 is the dev machine (bash available). Paths must be portable.
- Only public, unauthenticated APIs. Respect the rate limits in §5.
- Time zone: all session and day logic in `America/New_York` with correct DST, exactly like the indicator.
- No git commits, branches or pushes by tooling.

## 5. Data

### 5.1 Polymarket (labels, entry prices, fees)

Facts below were verified on 2026-10-21 against docs.polymarket.com and live API calls.

- **Market discovery and outcomes:** Gamma API `https://gamma-api.polymarket.com` (no auth; `/events`
  500 req/10s).
  - 5m/15m slugs: `{asset}-updown-{5m|15m}-{window_start_unix}`, e.g. `btc-updown-5m-1792579500`.
  - Hourly slugs: `bitcoin-up-or-down-october-21-2026-6am-et`.
  - Resolved events expose `outcomePrices` (e.g. `["1","0"]`) and, for most of Jul–Oct 2026,
    `eventMetadata {priceToBeat, finalPrice}`. That field was missing on a Feb 2026 sample.
  - Each market exposes `feeSchedule`, e.g. `{rate 0.07, exponent 1, takerOnly true, rebateRate 0.2}`.
- **Resolution rules:**
  - 5m/15m: Chainlink BTC/USD (etc.) **60-second TWAP** at window end ≥ at window start → Up; a tie is Up.
    - Before 2026-08-07 the rule used a single Chainlink price.
    - From 08-07 to 08-14, 5m markets used a 30s TWAP.
    - Treat these as separate regimes.
  - 1h: Binance spot `BTCUSDT` (etc.) **1h candle** close ≥ open → Up. Binance is the exact source here.
- **History available:**
  - 1h since 2025-05.
  - 15m since 2025-09.
  - 5m since 2026-02.
- **Fee history:**
  - 15m fees from 2026-01-05.
  - 5m launched with fees 2026-02-12.
  - Other durations from 2026-03-06.
  - Current rates since 2026-03-30.
  - Always use the market's own `feeSchedule`. The schedule formula is `fee = shares × rate × (p·(1−p))^exponent`; the builder must confirm the exponent semantics against docs.polymarket.com/trading/fees.md.
- **Entry prices** (revised 2026-10-21 after probing the APIs):
  - **Primary source:** CLOB `https://clob.polymarket.com/prices-history?market=<Up token id>&startTs=..&endTs=..&fidelity=1`, one request per market (1000 req/10s).
    - It returns points about every minute, at irregular seconds. That was verified on Oct 2026 and Feb 2026 5m markets.
    - Down ≈ 1 − Up.
    - The price before the start sits at about 0.495–0.505 (mid), while the ask is about 0.51. So **entry = the last point at or before the decision time + a premium** (default 0.01, configurable, capped at 0.99).
  - **Not primary:** Data API `/v2/trades?condition=<conditionId>` has **no time filter** (start/end/after/before params are ignored, verified). It pages newest-first at 500 per page, and 500 fills cover only the last ~3 min of a busy 5m window, so reaching each window's start costs many pages. Possible later use: calibrating the premium on a sample of markets.
  - Order-book history is not archived by Polymarket.
  - **Fee formula** (docs.polymarket.com/trading/fees.md): `fee = C × rate × (p·(1−p))^exponent`, where C = shares and p = price. Current crypto schedule: rate 0.07, exponent 1 → $1.75 per 100 shares at 0.50. Charge 0 when `feesEnabled` is false.
- **Break-even reference:**
  - Taker buy at p: break-even win rate = p + 0.07·p·(1−p).
  - That is 51.75% at 0.50 and 52.75% at 0.51 (the usual ask at the open).
- **Liquidity (order of magnitude):**
  - BTC 5m: ~$12M volume/day, ~$41k per window, ~$0.6–1.4k resting within 2¢.
  - ETH and SOL are much thinner.

### 5.2 Binance (what the indicator is computed on)

- 1-minute klines for the chart asset and its SMT correlates.
- Bulk history from `data.binance.vision` (monthly/daily zips); recent days from the REST `/api/v3/klines`.
- Correlate sets mirror the indicator's crypto symbol map (`ICT PO3.txt` ~L2524):
  - BTC → ETHUSDT, SOLUSDT, ADAUSDT.
  - ETH → BTCUSDT, SOLUSDT.
  - SOL → BTCUSDT, ETHUSDT. This one is my call; the indicator has no SOL entry.
- Higher timeframes (5m/15m/1h) are aggregated from 1m, aligned to UTC epoch multiples (Polymarket 5m/15m windows start at unix multiples of 300/900s; hourly = the Binance 1h candle).

### 5.3 Proxy check (required report)

For 5m/15m the indicator runs on Binance prices, but outcomes are Chainlink TWAP. The data step must report,
per market and regime, how often "Binance 1m-close direction over the window" disagrees with the actual
outcome. This is information only; labels always come from Polymarket.

### 5.4 Cache and volume

- Everything is cached as Parquet under `data/` (git-ignored). Syncs are incremental and resumable.
- BTC 5m since Feb 2026 is ~70k markets. One Gamma request plus one prices-history request per market is about 140k requests: roughly 25–35 min on the first sync within the rate limits. The sync must be resumable and rate-limited.

## 6. Indicator port (source of truth)

- **Source:** the Pine file `C:\Users\aleksandarnikolaev\IdeaProjects\paysafe-psp-card-core-authorizations\ICT PO3.txt` (v27.10).
- **Reference copy:** copy it into `reference/ICT PO3.txt` and note its version. Line numbers below refer to v27.10.

### 6.0 Indicator timeframes (multi-TF)

The owner reads the indicator on **several timeframes at once** (e.g. 1m, 3m and 5m while betting a 5m
window). So the indicator timeframe is a **multi-select** setting, separate from the market duration (default:
just the market duration). For each selected TF, the app runs one indicator instance, exactly as on a
TradingView chart of that TF:
- its own Auto PO3 tier;
- which SMT cycles run there (`min_ok`);
- its own bar closes.

All instances are fed by the same 1m replay (§8). A TF's state at the decision time only uses that TF's bars
closed so far, plus its forming bar in mode 2.

### 6.1 PO3 grid (`po3.py`)

- **Multiplier (crypto):** `nf_mult` = 1 for price ≥ 1 (L1196). Sub-$1 tiers are as in the Pine.
- **Auto PO3** (L1209–1224), on the **market's timeframe**:
  - `atr_target = SMA(ATR14, 5) × mult × 3`.
  - `price_target = close × mult × 0.005 × tf_factor`, where `tf_factor` = 1 for ≤30m and 2.5 for ≤1h.
  - `auto_target = max(...) × dr_width_factor`.
  - The PO3 tier comes from the threshold ladder (5.2, 15.6, 46.8, 140, 421, 1263, …).
  - Then the `min_dr_ticks` bump.
  - Manual PO3 and "DR Width" options as in the Pine.
- **Partition and levels** (L1246ff):
  - `partition = floor(close × mult / po3) + dr_shift`.
  - `dr_low = partition × po3 / mult`, `dr_range = po3 / mult`.
  - FCL at ⅓ and ⅔; EQ at ½.
- **Bands:**
  - Boundaries (RH/RL) ±DR/9.
  - FCL ±DR/27.
  - EQ ±DR/27. This is the projected-liquidity rule from the Pine `f_lq_class`; EQ has no band in the drawn zones.
  - The grid repeats into the adjacent ranges.
  - Each band's line is its **mid**.
- No metals/spot basis logic (crypto only).

### 6.2 SMT engine (`smt.py`)

- **What to port:** `f_smt_cycles()` (L2784–3005) and its setup (L2434–2783), restricted to non-inverted crypto correlates.
- **Cycles:**
  - 3M, 10M, 30M, 90M, NY AM/PM, Sessions, Day, Week (Month/Qtr/Year optional).
  - Cycle IDs come from `mfo` (minutes from 19:00 NY), `sess_day` and the year (`cid_arr`).
  - Each cycle runs only where the chart TF ≤ its `min_ok` (L2676).
  - Option A for the Sessions cycle: NY references max(Asia H, London H) / min(Asia L, London L).
- **Behaviour to keep:**
  - Window extremes for the chart and each correlate.
  - Rollover to the previous window.
  - Bear SMT: chart makes a higher high than the previous window and a correlate does not (tolerance `i_smt_tol`). Bull SMT is the mirror.
  - The "same group" skip.
  - Correlate catch-up invalidation (live).
  - Protected-level invalidation on a **bar close** beyond the protected high/low.
  - The merge of identical-endpoint cycles affects labels only, not signals.
- **Outputs per step, per cycle, for BOTH states the indicator has (port both):**
  - **forming:** `cyc_bear`/`cyc_bull` (L2948), the current window against the previous one, recomputed every step;
  - **on chart:** the drawn SMT line, including a divergence carried over at rollover as *protected* (L2807). It stays until a bar closes beyond the protected high/low, the correlates catch up (L2879–2889), or a new SMT forms in that cycle;
  - plus **new this step** (the line was created on this step) and the correlates involved.
- **Live semantics:** SMT is always live in the indicator. Within a forming candle it can appear and vanish. The replay must reproduce that (§8).

### 6.3 Parity with TradingView (must)

- **How:** the builder adds a small **"parity export"** to the Pine indicator, a hidden `plot()` set behind one input (off by default): `po3_num`, `dr_low`, `dr_range`, and per-cycle SMT flags packed into a number. The owner exports chart data (CSV) for BTCUSDT 5m/15m/1h. Pytest fixtures compare the Python port bar by bar.
- **Tolerance:** levels exact to the tick; SMT flags exact, for both states.
- **Coverage**, within TradingView's loaded-history limits:
  - The most recent 2+ weeks for each indicator TF in use (1m/3m/5m/15m/1h).
  - DST correctness from (a) a 1h export spanning 2026-03-08 and (b) unit tests of the NY-time session and cycle math across both 2026 DST dates.
  - Re-run the 5m/15m parity after 2026-11-01.
- **If divergences are found:** fix the port, not the fixture. Unexplained divergences block a release.

## 7. Signals (v1)

All signals are evaluated only on data available at the decision time.

**A. Mid reaction** at a band mid.
- **Approach:** "from above" if the candle's open > mid and its low ≤ mid → bullish reaction. "From below" if open < mid and high ≥ mid → bearish.
- **Settings:**
  - Level kinds: RH/RL, FCL, EQ.
  - Touch: wick reaches the mid / wick enters the band.
  - Close condition: close back beyond the mid / close outside the band / any.
  - Bet direction: reversal (default) / continuation.
  - "Close inside band" variant: the example rule "close at RL → next green".
- If several bands are touched, use the one whose mid is nearest the extreme.

**B. SMT.**
- Bear SMT → Down; bull → Up.
- **Settings:**
  - Cycles.
  - SMT state (the owner uses both states, so both are offered and can be combined): **new this step** / **forming** (in the current window) / **on chart** (incl. the protected carry-over) / **forming or on chart**. With "on chart", one old divergence can fire on many consecutive windows; the report flags those overlapping, correlated bets.
  - Minimum number of diverging correlates; tolerance %.

**C. Confluence.** A and B in the same direction, B within the last K candles of A (default 0 = same candle).

**Multi-TF rule:**
- Each signal (A, B) has its own set of timeframes taken from §6.0, e.g. mid reaction on 5m and SMT on 1m+3m.
- Per signal, choose how its TFs combine: **any** TF / **all** TFs / **at least N** TFs agree in direction.
- Conflicting directions on the same decision step mean no bet, and are counted.
- The report breaks results down by which TF(s) fired.

**Global filters:**
- Sessions (Asia/London/NY with the indicator's session windows), hour of day, weekday.
- Entry-price cap (skip if the price to pay > X).

## 8. Decision modes and simulation

- **Mode 1, after close (default, required).**
  - **Decision:** at the close of candle t, using all 1m data up to that close.
  - **Bet:** the market whose window starts at t+1.
  - **Entry price:** the last `prices-history` point at or before the window start, for the chosen outcome (Down = 1 − Up), plus the premium (§5.1). Skip and count if no point exists in the 120s before the start.
  - **Comparison only:** an "assumed 0.51" column.
- **Mode 2, intrabar (optional).**
  - Replay the forming candle minute by minute from 1m data. The forming bar's OHLC is built progressively, and the indicator (incl. live SMT) is recomputed at each minute.
  - The first minute k ≤ N at which the signal fires → bet on **this** window.
  - **Entry price:** the last `prices-history` point at or before the end of minute k, plus the premium. Skip if there is no point within 120s or the price exceeds the cap.
  - Shown as approximate if fill data is thin.
- **Stake and payout:**
  - Fixed stake $S buys S/p shares; the fee comes from the market's `feeSchedule`.
  - Payout is 1 per share on a win, 0 on a loss.
  - At most one bet per window. Hold to resolution.
- **Settlement:** Polymarket's outcome. Markets with missing or ambiguous resolution are excluded and counted.

## 9. Statistics and reporting

- **Core metrics:**
  - n bets, win rate.
  - **Break-even rate**, from the actual average entry price + fee.
  - Binomial test of the win rate versus break-even, with the p-value and a Wilson 95% CI.
  - Net PnL, ROI, max drawdown, longest losing streak.
  - Equity curve.
- **Holdout:** the last 30% of the date range (configurable) is shown as a separate **out-of-sample** column. The UI states that tuning should only look at in-sample.
- **Breakdowns:** signal type, level kind, session, hour, weekday, entry-price bucket, regime (rule/fee periods).
- **Run log and a big counter:** "configurations tried in this date range: N". When N is large, warn that some configurations will look good by chance.
- **Other reports:** the proxy-disagreement figure (§5.3) and the share of skipped bets (no price / above cap).
- **Exports:** trade list as CSV.

## 10. Architecture (outline; details left to the builder)

```
bot/
  pyproject.toml            # uv-managed, Python 3.12
  reference/ICT PO3.txt     # indicator source of truth (copied, versioned)
  src/po3bt/
    data/   polymarket.py binance.py cache.py sync.py
    indicator/ po3.py smt.py sessions.py
    signals/ mid_reaction.py smt_signal.py confluence.py
    sim/    replay.py bets.py fees.py
    stats/  metrics.py
  app/streamlit_app.py
  tests/   (unit + parity fixtures)
  data/    (git-ignored cache)
```

- The engine is pure Python with no Streamlit imports. The UI only calls it.
- Replay is event-driven over 1m bars, so modes 1 and 2 share one code path.
- **Performance target:** a 6-month BTC 5m backtest in mode 1 on one indicator TF finishes in under ~60s on a laptop with a warm cache. Each extra TF, a 1m TF especially, and mode 2 may be slower. Indicator states per TF should be computed once and cached per settings hash, so re-running only bet or stat settings is instant.

## 11. Phases

1. Data sync (Polymarket labels, fees and trades; Binance 1m) + the proxy-disagreement report.
2. PO3 grid + signal A + mode 1 + stats + Streamlit UI (first usable version).
3. SMT port + parity export/tests + signals B and C.
4. Mode 2 (intrabar replay).
5. Deploy (later):
   - Streamlit Community Cloud from the GitHub repo.
   - Data in Supabase Storage (free tier) refreshed by the sync script.
   - Not in v1.

Later, separate projects: v2 signals; live paper trading on real books (candidate: `agent-next/polymarket-paper-trader`, MIT, Python 3.10+, models book-walking fills and the fee formula); a real bot via the official `Polymarket/py-sdk` (`py-clob-client` was archived on 2026-05-25 and no longer works).

## 12. Decisions

**Decided by the owner:**
- Backtest only for now; a bot is later and conditional.
- Settings mirror the indicator's protocol.
- Real data, and the indicator as it was at that moment, including how candles developed (intrabar).
- "Right after close" mode is required; other timing modes are optional.
- Both SMT states (forming / still on chart) are wanted as options.
- The indicator is read on several timeframes at once (e.g. 1m + 3m + 5m), as an option.
- The builder chooses the stack, with easy running and free hosting later.
- The repo is `IdeaProjects\bot`.

**Builder's calls already stated to the owner:**
- Python + Streamlit + uv.
- v1 signals = PO3 mid reaction + SMT + confluence.
- Assets BTC/ETH/SOL on 5m/15m/1h.
- Fixed stake.
- Holdout and luck checks.
- Labels and entry prices from Polymarket; candles from Binance.
- Supabase only at the deploy phase.

**Builder's calls, not yet raised with the owner:**
- The SOL correlate set.
- EQ band width ±DR/27 for signals.
- The entry-price VWAP window (30s).
- The 30% holdout.
- Mode 2 minute cap N.
- Porting both SMT states (forming / on chart) and offering them as a setting.
- The indicator timeframe as its own setting.
- The parity coverage plan (recent 2 weeks, 1h across DST, unit tests, re-run after 2026-11-01).

**Left to the builder:**
- Module internals and the cache layout.
- The UI layout details.
- numba vs plain numpy.
- Sync parallelism.

## 13. Risks

- **Proxy mismatch** on 5m/15m (Binance vs Chainlink TWAP). Mitigated by real labels and the disagreement report.
- **Entry-price realism:** the historical book is not archived, so trade fills are an approximation. Report the skipped and thin cases.
- **Regime changes** (rule and fees in 2026) can make history non-stationary. Mitigated by the per-regime breakdown.
- **Overfitting** by trying many settings. Mitigated by the holdout, the run counter and the significance test.
- **API retention or format changes** (prices-history retention is undocumented). Mitigated by caching everything once fetched.
- **Before any real money:** the owner reads Polymarket's Terms of Use (not verified). Bulgaria is listed as an allowed country.
