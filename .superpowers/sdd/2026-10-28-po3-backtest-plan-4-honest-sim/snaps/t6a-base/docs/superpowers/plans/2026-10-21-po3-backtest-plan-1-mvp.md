# PO3 Polymarket Backtester — Plan 1 (MVP: data + PO3 mid reaction + mode 1 + stats + UI)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a locally runnable Streamlit app that backtests "PO3 band-mid reaction" signals (on one or more indicator
timeframes) against real Polymarket BTC/ETH/SOL 5m/15m/1h Up/Down outcomes, with real entry prices and fees, in the
"right after close" mode, and reports win rate vs break-even with luck/holdout checks.

**Architecture:** a pure-Python engine package `po3bt` (data sync → indicator per TF → signals → simulation → stats)
with no UI imports, and a thin Streamlit app on top. Data is fetched from public APIs once and cached as Parquet.
This is phases 1–2 of the spec; SMT + parity (phase 3), intrabar mode (4) and deploy (5) get their own plans.

**Tech Stack:** Python 3.12 via `uv`; pandas, numpy, pyarrow, requests, scipy, streamlit, plotly, tzdata; pytest.

**Spec:** `docs/superpowers/specs/2026-10-21-polymarket-candle-backtest-design.md` (read it first).

## Global Constraints

- Python **3.12**, managed by `uv`. From a fresh clone: `uv sync`, then `uv run pytest`, then `uv run streamlit run app/streamlit_app.py`.
- **No git commits, branches or pushes by tooling.** The owner commits manually. Every "Checkpoint" step only lists the changed files.
- All session, hour and weekday logic is in **`America/New_York`** via `zoneinfo`, DST-correct. **`tzdata` must be a dependency**: Windows has no system tz database, and `ZoneInfo("America/New_York")` raises `ZoneInfoNotFoundError` without it (verified on the owner's machine).
- Only public, unauthenticated APIs. Rate limits:
  - Gamma `/events`: **500 req/10s**.
  - CLOB `/prices-history`: **1000 req/10s**.
  - Stay ≤ 80% of each.
- Labels come **only** from Polymarket `outcomePrices` (outcomes `["Up","Down"]`): Up iff `outcomePrices == ["1","0"]`. Anything else is unresolved and is skipped and counted, never treated as Down.
- Fee per bet = `shares × rate × (p·(1−p))^exponent` from the market's `feeSchedule`; 0 if `feesEnabled` is false.
- Entry price:
  - The last prices-history point at or before the decision time, for the chosen outcome (Down = 1 − Up), **+ premium** (default **0.01**), capped at **0.99**.
  - Skip if there is no point within **120 s** before the decision.
- Fixed stake only (default **$10**). No loss-chasing sizing anywhere.
- Binance kline timestamps can be **milliseconds (13 digits) or microseconds (16 digits)**. Normalise to int seconds UTC.
- The indicator source of truth is `reference/ICT PO3.txt` (v27.10). PO3 math follows its L1191–1253 exactly.

## Review Focus

1. **Unresolved or missing markets** (404 slug, `closed=false`, `outcomePrices` like `["0.5","0.5"]`): skipped and counted as `unresolved`, never scored. → Task 5.
2. **Gaps in Binance 1m data** (exchange maintenance minutes): the resampler must not invent bars. A decision whose TF bar is missing is skipped and counted as `no_data`. → Tasks 4, 11.
3. **DST days** (2026-03-08, 2026-11-01): NY session, hour and weekday labels and hourly-market slugs must be correct on those days. → Tasks 2, 5.
4. **Zero or tiny samples** (date range with 0–3 bets): the stats return NaN-safe values and the UI shows "no bets", with no division by zero. → Tasks 13, 16.
5. **HTTP 429 / timeouts during sync**: retry with backoff. An interrupted sync resumes without duplicates or corrupt Parquet. → Task 6.

---

### Task 1: Project scaffold

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `src/po3bt/__init__.py`, `tests/test_smoke.py`, `reference/ICT PO3.txt` (copy of `C:\Users\aleksandarnikolaev\IdeaProjects\paysafe-psp-card-core-authorizations\ICT PO3.txt`), `README.md`

**Interfaces:**
- Produces: importable package `po3bt` with `__version__ = "0.1.0"`; `uv run pytest` works.

- [ ] **Step 1: Write the smoke test** `tests/test_smoke.py::test_package_imports`:

```python
import po3bt
def test_package_imports():
    assert po3bt.__version__ == "0.1.0"
```

- [ ] **Step 2: Create `pyproject.toml`**:
  - Settings: `requires-python = ">=3.12"`, src layout, dependency groups as in Tech Stack, `[tool.pytest.ini_options] testpaths=["tests"]`.
  - `.gitignore`: `data/`, `.venv/`, `__pycache__/`, `.pytest_cache/`.
  - `README.md`: the three run commands from Global Constraints.
- [ ] **Step 3: Run** `uv sync && uv run pytest -q`. Expected: `1 passed`.
- [ ] **Step 4: Checkpoint.** List the created files for the owner.

### Task 2: NY time utilities

**Files:** Create `src/po3bt/timeutil.py`; Test `tests/test_timeutil.py`

**Interfaces:**
- Produces:
  - `ny_minutes(ts: int) -> int` (minutes since 00:00 NY for unix seconds `ts`).
  - `ny_hour(ts) -> int`, `ny_weekday(ts) -> int` (Mon=0).
  - `session_of(ts: int, windows: dict[str, tuple[int, int]] = DEFAULT_SESSIONS) -> str | None`.
  - `DEFAULT_SESSIONS = {"Asia": (19*60, 2*60+30), "London": (2*60+30, 7*60), "NY": (7*60, 16*60)}`: start inclusive, end exclusive; Asia wraps midnight.
  - `regime_of(ts: int, duration: str) -> str`.

- [ ] **Step 1: Write failing tests** `tests/test_timeutil.py` with these exact cases:
  - `ny_minutes(1792575000) == 5*60+30`: 2026-10-21 09:30Z = 05:30 EDT.
  - `ny_minutes(1767225600) == 19*60`: 2026-01-01 00:00Z = 19:00 EST on Dec 31.
  - `session_of(1792575000) == "London"` (05:30).
  - `session_of(1767225600) == "Asia"` (19:00).
  - `session_of(1792614600) is None`: 2026-10-21 20:30Z = 16:30 EDT.
  - DST fall-back (Review Focus 3):
    - `ny_hour(1793511000) == 1 and ny_hour(1793514600) == 1`: 2026-11-01 05:30Z = 01:30 EDT and 06:30Z = 01:30 EST.
    - `ny_weekday(1793511000) == 6` (Sunday).
  - `regime_of`, with 2026-08-07Z = 1786060800 and 2026-08-14Z = 1786665600:
    - `regime_of(1786060799, "5m") == "single-price"`;
    - `regime_of(1786060800, "5m") == "twap30"`;
    - `regime_of(1786665600, "5m") == "twap60"`;
    - `regime_of(1786060799, "15m") == "single-price"`;
    - `regime_of(1786060800, "15m") == "twap60"`;
    - `regime_of(0, "1h") == "binance-1h"`.
- [ ] **Step 2: Run** `uv run pytest tests/test_timeutil.py -v`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** with `zoneinfo.ZoneInfo("America/New_York")`.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Checkpoint.**

### Task 3: Binance 1m loader

**Files:** Create `src/po3bt/data/__init__.py`, `src/po3bt/data/binance.py`; Test `tests/data/test_binance.py`

**Interfaces:**
- Produces:
  - `parse_kline_lines(lines: list[str]) -> pd.DataFrame` with columns `ts:int64` (open time, unix seconds) and `open, high, low, close, volume: float64`, sorted, unique `ts`.
  - `load_1m(symbol: str, start_ts: int, end_ts: int, cache_dir: Path) -> pd.DataFrame`, same columns, `start_ts <= ts < end_ts`.
  - **Sources:**
    - Monthly zips `https://data.binance.vision/data/spot/monthly/klines/{S}/1m/{S}-1m-{YYYY-MM}.zip` for complete months.
    - Daily zips `.../daily/klines/{S}/1m/{S}-1m-{YYYY-MM-DD}.zip` for the current month.
    - REST `https://api.binance.com/api/v3/klines?symbol={S}&interval=1m&startTime=..&limit=1000` for today.
  - **Cache:** `cache_dir/binance/{S}/{YYYY-MM}.parquet`.

- [ ] **Step 1: Write failing tests** with real lines:

```python
from po3bt.data.binance import parse_kline_lines
US = "1792368000000000,82116.00000000,82133.76000000,82085.88000000,82108.01000000,11.43975000,1792368059999999,939336.78,4266,5.99,491846.51,0"
MS = "1767225600000,93000.0,93010.0,92990.0,93005.0,1.0,1767225659999,0,0,0,0,0"
def test_parse_microseconds():
    df = parse_kline_lines([US])
    assert df.ts.iloc[0] == 1792368000 and df.close.iloc[0] == 82108.01
def test_parse_milliseconds():
    assert parse_kline_lines([MS]).ts.iloc[0] == 1767225600
def test_dedup_and_sort():
    df = parse_kline_lines([US, MS, US])
    assert list(df.ts) == [1767225600, 1792368000]
```

- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
  - Detect units: ≥ 1e15 → µs, ≥ 1e12 → ms.
  - `load_1m` downloads missing months/days (stdlib `zipfile` + `requests`), writes Parquet, and reads only the needed range.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Checkpoint.**

### Task 4: Resampler (epoch-aligned TF bars)

**Files:** Create `src/po3bt/data/bars.py`; Test `tests/data/test_bars.py`

**Interfaces:**
- Consumes: the `load_1m` frame.
- Produces:
  - `TF_SECONDS = {"1m":60,"3m":180,"5m":300,"15m":900,"1h":3600}`.
  - `resample(df_1m: pd.DataFrame, tf: str) -> pd.DataFrame`:
    - Columns `ts` (bar open, multiple of TF seconds), `close_ts` (= ts + tf_secs), `open, high, low, close, volume`, `n_minutes`.
    - A bar exists only if ≥ 1 minute exists. Bars are never forward-filled.

- [ ] **Step 1: Write failing tests:**
  - 10 synthetic 1m rows from ts 0 → `resample(df, "5m")` has 2 bars:
    - `open` = first minute's open;
    - `high` = max;
    - `close` = last minute's close;
    - `close_ts == [300, 600]`.
  - A missing minute 2 → that bar has `n_minutes == 4`.
  - Missing minutes 5–9 entirely → only 1 bar (Review Focus 2).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement** via `ts // tf_secs * tf_secs` groupby.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Checkpoint.**

### Task 5: Polymarket client (parse + fetch)

**Files:** Create `src/po3bt/data/polymarket.py`, `tests/fixtures/event_btc_5m_closed.json` (trim from `C:\tmp\pm\closed5m.json`; keep only the fields read below); Test `tests/data/test_polymarket.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Market`: `slug:str, condition_id:str, up_token:str, start_ts:int, end_ts:int, outcome:int` (1 Up, 0 Down, −1 unresolved), `price_to_beat:float|None, final_price:float|None, fee_rate:float, fee_exponent:float, fees_enabled:bool`.
  - `slug_for(asset: str, duration: str, start_ts: int) -> str`:
    - `asset` ∈ {"btc","eth","sol"}.
    - 5m/15m → `f"{asset}-updown-{duration}-{start_ts}"`.
    - 1h → `f"{long}-up-or-down-{month}-{day}-{year}-{h}{am|pm}-et"`, where `long` = bitcoin/ethereum/solana, the NY local start hour is 12-hour with no leading zero, and the month name is lower-case English.
  - `window_starts(duration: str, start_ts: int, end_ts: int) -> list[int]`:
    - 5m/15m: multiples of 300/900 s.
    - 1h: every NY top-of-hour, as unix seconds.
  - `parse_event(event: dict) -> Market | None`. Reads `markets[0]`:
    - `conditionId`;
    - `clobTokenIds` (JSON string, index 0 = Up);
    - `eventStartTime` / `endDate` (ISO Z);
    - `outcomes` + `outcomePrices` (JSON strings);
    - `feeSchedule`, `feesEnabled`;
    - event-level `eventMetadata.priceToBeat/finalPrice` (optional).
  - `class PolymarketClient(session: requests.Session | None = None, max_rps_gamma=40, max_rps_clob=80)`:
    - `fetch_event(slug) -> dict | None` (GET `https://gamma-api.polymarket.com/events?slug=..`; `[]` → None);
    - `fetch_prices(up_token, start_ts, end_ts) -> list[tuple[int, float]]` (GET `https://clob.polymarket.com/prices-history?market=..&startTs=..&endTs=..&fidelity=1`, field `history[{t,p}]`).

- [ ] **Step 1: Write failing tests:**
  - `slug_for("btc","5m",1792575000) == "btc-updown-5m-1792575000"`.
  - `slug_for("btc","1h",1792576800) == "bitcoin-up-or-down-october-21-2026-6am-et"` (2026-10-21 10:00Z).
  - DST case (Review Focus 3): `slug_for("btc","1h",1793509200) == slug_for("btc","1h",1793512800) == "bitcoin-up-or-down-november-1-2026-1am-et"`. Those are 05:00Z and 06:00Z; the NY hour 1am repeats.
  - `len(window_starts("1h", 1793505600, 1793595600)) == 25`, covering the NY day 2026-11-01.
  - `Market.start_ts` always comes from the event's `eventStartTime`, never from the requested start. Task 6 dedups by slug, so the repeated 1am slug is stored once.
  - `parse_event(fixture)`:
    - `.outcome == 1`, `.price_to_beat == 83444.39981909789`, `.start_ts == 1792575000`, `.end_ts == 1792575300`;
    - `.fee_rate == 0.07`, `.fee_exponent == 1`.
  - `parse_event` with `outcomePrices '["0.5","0.5"]'` → `.outcome == -1`; with `closed false` → `-1` (Review Focus 1).
  - `fetch_event` on a mocked `[]` response → `None`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
  - Use a token-bucket limiter per host.
  - Retry 429/5xx/timeouts with exponential backoff: 1, 2, 4, 8, 16 s, up to 5 tries, then raise `FetchError`.
- [ ] **Step 4: Run.** Expected: PASS (mock HTTP with `requests` adapters or `unittest.mock`).
- [ ] **Step 5: Checkpoint.**

### Task 6: Resumable sync + CLI

**Files:** Create `src/po3bt/data/sync.py`, `src/po3bt/data/store.py`; Test `tests/data/test_sync.py`

**Interfaces:**
- Consumes: `PolymarketClient`, `window_starts`, `slug_for`, `parse_event`, `load_1m`.
- Produces:
  - `store.markets_path(cache_dir, asset, duration) -> Path` (`data/polymarket/{asset}_{duration}/markets.parquet`).
  - `store.prices_path(...)` (`prices.parquet`, columns `slug, t, p_up`).
  - `store.load_markets(...) -> pd.DataFrame`; `store.load_prices(...) -> pd.DataFrame`.
  - `sync_polymarket(asset, duration, start_ts, end_ts, cache_dir, client) -> SyncReport(fetched:int, skipped_existing:int, missing:int, unresolved:int)`:
    - Fetches only slugs not already in `markets.parquet`.
    - Saves prices for windows `[start_ts-300, end_ts+60]`.
    - Appends in batches of 500 (atomic: write to a temp file, then `os.replace`).
  - CLI: `uv run python -m po3bt.data.sync --asset btc --duration 5m --start 2026-09-01 --end 2026-10-01` also syncs Binance 1m for the asset and its correlates (BTC→ETHUSDT,SOLUSDT,ADAUSDT; ETH→BTCUSDT,SOLUSDT; SOL→BTCUSDT,ETHUSDT). It prints the `SyncReport`.

- [ ] **Step 1: Write failing tests** with a fake client:
  - Syncing 3 windows twice → the second report has `skipped_existing == 3, fetched == 0`, and `markets.parquet` has 3 unique slugs.
  - A fake client that raises once mid-batch → rerunning completes with no duplicates (Review Focus 5).
  - A slug the fake returns `None` for → `missing == 1`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Real smoke.**
  - Run: `uv run python -m po3bt.data.sync --asset btc --duration 5m --start 2026-10-20 --end 2026-10-21`.
  - Expected: `fetched` ≈ 288, `unresolved` ≈ 0, and `prices.parquet` rows ≈ 288 × ~11.
- [ ] **Step 6: Checkpoint.**

### Task 7: Fees, entry price, payout

**Files:** Create `src/po3bt/sim/__init__.py`, `src/po3bt/sim/fees.py`; Test `tests/sim/test_fees.py`

**Interfaces:**
- Produces:
  - `fee_per_share(p: float, rate: float, exponent: float, enabled: bool) -> float`.
  - `entry_price(points: list[tuple[int,float]], decision_ts: int, side: int, premium: float = 0.01, cap: float = 0.99, max_age: int = 120) -> float | None`:
    - `side` +1 = Up, −1 = Down.
    - `points` are `(t, p_up)`.
  - `bet_result(stake: float, price: float, fee_ps: float, won: bool) -> float`: net PnL.
    - shares = stake / price.
    - PnL = shares × (1 if won else 0) − stake − shares × fee_ps.
  - `break_even(price: float, fee_ps: float) -> float` = price + fee_ps.

- [ ] **Step 1: Write failing tests:**
  - `fee_per_share(0.5, 0.07, 1, True) == pytest.approx(0.0175)`.
  - `fee_per_share(0.5, 0.25, 2, True) == pytest.approx(0.015625)`.
  - `fee_per_share(0.5, 0.07, 1, False) == 0`.
  - `break_even(0.51, fee_per_share(0.51, 0.07, 1, True)) == pytest.approx(0.527493, abs=1e-6)`.
  - `entry_price([(100, 0.495), (200, 0.6)], decision_ts=150, side=+1) == pytest.approx(0.505)`.
  - `entry_price([(100, 0.495), (200, 0.6)], decision_ts=150, side=-1) == pytest.approx(0.515)`.
  - `entry_price([(10, 0.5)], decision_ts=200, side=1) is None` (point older than 120 s).
  - `entry_price([(100, 0.985)], 150, 1) == 0.99` (cap).
  - `bet_result(10, 0.5, 0.0175, True) == pytest.approx(10/0.5 - 10 - 20*0.0175)` = 9.65.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Checkpoint.**

### Task 8: PO3 grid

**Files:** Create `src/po3bt/indicator/__init__.py`, `src/po3bt/indicator/po3.py`; Test `tests/indicator/test_po3.py`

**Interfaces:**
- Produces:
  - `auto_mult(price: float) -> float` (Pine `nf_mult`, L1196: ≥1 → 1; ≥0.1 → 1000; ≥0.01 → 1e4; ≥0.001 → 1e5; >0 → 1e6).
  - `tf_factor(tf_secs: int) -> float` (L1210).
  - `auto_po3(auto_target: float) -> float` (ladder L1220).
  - `DR_WIDTH = {"Narrowest (÷9)":1/9, "Narrower (÷3)":1/3, "Auto":1, "Wider (×3)":3, "Widest (×9)":9}`.
  - `po3_series(bars: pd.DataFrame, tf_secs: int, po3: str | int = "Auto", dr_width: str = "Auto", mintick: float = 0.01) -> pd.Series`:
    - Per bar.
    - ATR = Wilder RMA(14) of TR, seeded with the SMA of the first 14 TRs (Pine `ta.atr`); `atr_smooth` = SMA(5) of ATR; `nz` → 0.
    - `atr_target = atr_smooth·mult·3`; `price_target = close·mult·0.005·tf_factor`; `auto_target = max(...)·DR_WIDTH`.
    - Then the `min_dr_ticks = 5·mintick·mult` bump (L1224).
  - `@dataclass(frozen=True) class Band: kind:str` ("RHRL"|"FCL"|"EQ"), `mid:float, lo:float, hi:float`.
  - `bands_in(lo: float, hi: float, dr_low: float, dr_range: float) -> list[Band]`:
    - Every band whose mid lies in `[lo − D, hi + D]`, so a candle spanning several ranges still gets all its bands.
    - The grid repeats every D from `dr_low`: RHRL ±D/9 at k·D; FCL ±D/27 at k·D + D/3 and k·D + 2D/3; EQ ±D/27 at k·D + D/2.
    - Sorted by mid.
  - `dr_low_for(close: float, po3: float, mult: float, dr_shift: int = 0) -> float` = (floor(close·mult/po3) + dr_shift)·po3/mult.

- [ ] **Step 1: Write failing tests:**
  - `auto_po3(420.99) == 243 and auto_po3(421.0) == 729 and auto_po3(100) == 81 and auto_po3(5.19) == 3`.
  - `tf_factor(900) == 1.0 and tf_factor(3600) == 2.5 and tf_factor(14400) == 4.0`.
  - `dr_low_for(4158.0, 81, 1) == 4131.0`.
  - `bands_in(4160, 4160, 4131, 81)` contains:
    - `Band("RHRL", 4131, 4122, 4140)`;
    - `Band("FCL", 4158, 4155, 4161)`;
    - `Band("EQ", 4171.5, 4168.5, 4174.5)`;
    - `Band("FCL", 4185, 4182, 4188)`;
    - `Band("RHRL", 4212, 4203, 4221)`;
    - `Band("FCL", 4104, 4101, 4107)` (the range below).
  - It does not contain mid 4077, which is < 4160 − 81.
  - `bands_in(4237, 4237, 4131, 81)` contains `Band("FCL", 4239, 4236, 4242)`.
  - `po3_series` on 30 synthetic bars (close 83049.86, TR 0 → ATR 0), tf 900 → `price_target = 415.2493` → every value `== 243`.
  - Same with `dr_width="Wider (×3)"` → `729`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Keep Pine's exact thresholds; compare floats with `<` as in Pine.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Checkpoint.**

### Task 9: Signal A — band-mid reaction

**Files:** Create `src/po3bt/signals/__init__.py`, `src/po3bt/signals/mid_reaction.py`; Test `tests/signals/test_mid_reaction.py`

**Interfaces:**
- Consumes: `bands_in`, `Band`, `po3_series`, `dr_low_for`.
- Produces:
  - `@dataclass(frozen=True) class MidReactionCfg`:
    - `kinds: frozenset[str] = frozenset({"RHRL","FCL","EQ"})`;
    - `touch: str = "mid"` ("mid"|"band");
    - `close_rule: str = "beyond_mid"` ("beyond_mid"|"outside_band"|"inside_band"|"any");
    - `direction: str = "reversal"` ("reversal"|"continuation").
  - `mid_reaction(o: float, h: float, l: float, c: float, bands: list[Band], cfg: MidReactionCfg) -> tuple[int, Band | None, str]`:
    - Returns `(dir, band, reason)`: `dir` +1 Up / −1 Down / 0; `reason` ∈ {"signal","none","conflict"}.
    - **From above** (bull reaction):
      - touch=mid: `o > mid >= l`;
      - touch=band: `o > hi >= l`.
    - **From below** (bear reaction):
      - touch=mid: `o < mid <= h`;
      - touch=band: `o < lo <= h`.
    - **Close rule** on the approach side:
      - beyond_mid: from above `c > mid`, from below `c < mid`;
      - outside_band: `c > hi` / `c < lo`;
      - inside_band: `lo <= c <= hi`;
      - any: no condition.
    - **Candidates** = bands of an enabled kind passing BOTH the touch test and the close rule.
    - Several candidates on one side → the band whose mid is nearest the touching extreme (`l` from above, `h` from below).
    - Candidates on both sides → `(0, None, "conflict")`.
    - reversal → from above = +1, from below = −1. continuation flips the sign.
  - `mid_reaction_series(bars: pd.DataFrame, tf_secs: int, cfg: MidReactionCfg, po3="Auto", dr_width="Auto") -> pd.DataFrame`:
    - Per closed bar: `close_ts, dir, kind, mid, reason`.
    - Bands = `bands_in(l, h, dr_low_for(prev_close, D, mult), D)`, with D = the previous bar's po3 / mult (the grid in force while the bar formed). Bar 0 → none.

- [ ] **Step 1: Write failing tests** with D=81, dr_low=4131:
  - Bar (4160, 4162, 4130, 4135) → `(+1, RHRL 4131, "signal")`. The bar touches RL 4131 from above and closes back above the mid.
  - Bar (4200, 4213, 4198, 4205) → `(−1, RHRL 4212, "signal")`.
  - Bar (4150, 4159, 4149, 4152) → `(−1, FCL 4158, "signal")`.
  - Same bar with `kinds={"RHRL"}` → `(0, None, "none")`.
  - Bar (4160, 4162, 4130, 4135) with `close_rule="outside_band"` → `(0, None, "none")`, because 4135 < 4140. With `close_rule="inside_band"` → `(+1, …)`.
  - Bar (4171, 4213, 4130, 4171): touches RL 4131 from above and RH 4212 from below → `(0, None, "conflict")`.
  - `direction="continuation"` on the first bar → `−1`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Checkpoint.**

### Task 10: Multi-TF decision at a window start

**Files:** Create `src/po3bt/signals/combine.py`; Test `tests/signals/test_combine.py`

**Interfaces:**
- Consumes: the per-TF frames from `mid_reaction_series` (keyed by TF name).
- Produces:
  - `decide(per_tf: dict[str, pd.DataFrame], decision_ts: int, window_secs: int, rule: str = "any", n: int = 1) -> tuple[int, list[str], str]`:
    - Returns `(dir, tfs_fired, reason)`; `reason` ∈ {"signal","none","conflict","no_data"}.
    - Each TF uses its **last bar with `close_ts <= decision_ts`**. It counts only if `decision_ts - window_secs < close_ts`; otherwise it is stale and treated as none.
    - "any": ≥1 TF fired, and all fired TFs agree.
    - "all": every TF fired with the same dir.
    - "atleast": ≥ n TFs agree and none disagree.
    - Any disagreement among fired TFs → conflict.
    - No bar for any TF in the lookback (data gap) → "no_data".

- [ ] **Step 1: Write failing tests:**
  - TFs 1m/3m/5m, decision 900, window 300:
    - 5m bar closing 900 dir +1;
    - 3m bar closing 900 dir +1;
    - 1m bar closing 900 dir 0.
  - "any" → `(+1, ["3m","5m"], "signal")`; "all" → `(0, [], "none")`; "atleast" n=2 → `+1`.
  - Freshness:
    - A 3m bar closing at 720 counts (720 > 900 − 300).
    - A 3m bar closing at 540 is stale (540 ≤ 600) and is ignored.
  - 1m −1 and 5m +1 → "conflict".
  - Empty frames → "no_data" (Review Focus 2).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Checkpoint.**

### Task 11: Backtest — mode 1 (after close)

**Files:** Create `src/po3bt/sim/backtest.py`, `src/po3bt/settings.py`; Test `tests/sim/test_backtest.py`

**Interfaces:**
- Consumes: `store.load_markets/load_prices`, `load_1m`, `resample`, `mid_reaction_series`, `decide`, `entry_price`, `fee_per_share`, `bet_result`, `session_of`, `ny_hour`, `ny_weekday`, `regime_of`.
- Produces:
  - `settings.BacktestSettings` (frozen dataclass):
    - `asset, duration, start_ts, end_ts`;
    - `tfs: tuple[str,...] = ("5m",)`, `rule="any"`, `rule_n=1`;
    - `mid: MidReactionCfg`, `po3: str|int = "Auto"`, `dr_width="Auto"`;
    - `stake=10.0`, `premium=0.01`, `price_cap=0.99`;
    - `sessions: frozenset[str]|None = None`, `hours: frozenset[int]|None = None`, `weekdays: frozenset[int]|None = None`;
    - `holdout_frac=0.3`;
    - `settings_hash() -> str` (sha1 of the canonical JSON).
  - `run_backtest(s: BacktestSettings, cache_dir: Path) -> BacktestResult`.
    - `BacktestResult.bets: pd.DataFrame` has one row per bet with columns:
      - `slug, start_ts, dir, tfs, kind, mid, entry, fee_ps, outcome, won, pnl`;
      - `session, hour, weekday, regime, fee_regime, holdout:bool`.
      - `fee_regime = f"{fee_rate}^{fee_exponent}"` when fees are enabled, else `"none"`.
    - `BacktestResult.counts: dict[str,int]` with keys `windows, signals, bets, no_signal, conflict, no_data, no_price, above_cap, unresolved, filtered`.
  - Decision timing:
    - Market window starting at `t0` → `decision_ts = t0`.
    - The bet is on that window (its outcome).
    - Indicator bars use Binance 1m data with `ts < t0` only.
  - `holdout` = bets whose `start_ts` is in the last `holdout_frac` of `[start_ts, end_ts)`.

- [ ] **Step 1: Write failing tests** on a synthetic cache: 1m bars + 4 markets + prices crafted so that exactly:
  - bet 1 wins at entry 0.505;
  - bet 2 loses;
  - bet 3 is `no_price`;
  - bet 4 is `unresolved`.
  - Assert:
    - `counts["bets"] == 2`, `counts["no_price"] == 1`, `counts["unresolved"] == 1`;
    - `bets.pnl.sum() == pytest.approx(bet_result(10,0.505,f,True) + bet_result(10,0.505,f,False))`;
    - no row uses 1m data at or after its `t0`. Mutating every 1m bar at/after t0 must not change `bets`. This is the lookahead guard.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
  - Vectorise per TF once: resample, then `mid_reaction_series`.
  - Loop over market windows, calling `decide`, then the entry, fee and payout.
  - Apply filters before the entry lookup.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Checkpoint.**

### Task 12: Statistics

**Files:** Create `src/po3bt/stats/__init__.py`, `src/po3bt/stats/metrics.py`; Test `tests/stats/test_metrics.py`

**Interfaces:**
- Consumes: `BacktestResult.bets`.
- Produces:
  - `summary(bets: pd.DataFrame) -> dict` with keys:
    - `n, wins, win_rate, break_even, p_value, ci_low, ci_high`;
    - `pnl, roi, max_drawdown, longest_losing_streak, avg_entry`.
    - `break_even` = mean of `entry + fee_ps`.
    - `p_value` = `scipy.stats.binomtest(wins, n, p=break_even, alternative="greater").pvalue`.
    - Wilson 95% CI.
    - `roi = pnl / (n·stake)`.
  - `split_summary(bets) -> dict[str, dict]` with keys "all", "in_sample", "holdout".
  - `breakdown(bets, by: str) -> pd.DataFrame` (one `summary` row per group) for `by` ∈ {"tfs","kind","session","hour","weekday","regime","fee_regime","entry_bucket"}. Entry buckets: `<0.50, 0.50–0.52, 0.52–0.55, 0.55–0.60, ≥0.60`.
  - `equity_curve(bets) -> pd.Series` (cumulative pnl by start_ts).

- [ ] **Step 1: Write failing tests:**
  - 100 bets, 55 wins, entry 0.50, fee 0.0175 → `break_even == 0.5175`.
    - `p_value == pytest.approx(binomtest(55,100,0.5175,"greater").pvalue)`.
    - The Wilson CI for 55/100 is `≈ (0.4524, 0.6439)` (abs 1e-3).
    - `p_value ≈ 0.2914`: 55% is NOT significant against 51.75%.
  - `longest_losing_streak` of [W,L,L,L,W,L] → 3.
  - `max_drawdown` of pnl [5,−3,−4,6] → 7.
  - `summary` of an empty frame → `n == 0` and every rate NaN, with no exception (Review Focus 4).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Checkpoint.**

### Task 13: Proxy-disagreement report + run log

**Files:** Create `src/po3bt/stats/proxy.py`, `src/po3bt/stats/runlog.py`; Test `tests/stats/test_proxy.py`, `tests/stats/test_runlog.py`

**Interfaces:**
- Produces:
  - `proxy_disagreement(markets: pd.DataFrame, df_1m: pd.DataFrame) -> pd.DataFrame` per regime, with columns `regime, n, disagree, rate`.
    - Binance direction = close of the last 1m bar in `[start_ts, end_ts)` ≥ open of the first.
    - Only resolved markets with full minute coverage.
  - `runlog.append(path: Path, settings: BacktestSettings, split: dict) -> None` (JSONL line: hash, timestamp, settings, split).
  - `runlog.count_tried(path, asset, duration, start_ts, end_ts) -> int`: the number of distinct `settings_hash` values for the same market and date range.

- [ ] **Step 1: Write failing tests:**
  - 3 synthetic markets, one where Binance says Up but the outcome is Down → `rate == pytest.approx(1/3)`.
  - Appending the same settings twice and a different one once → `count_tried == 2`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Checkpoint.**

### Task 14: Streamlit app

**Files:** Create `app/streamlit_app.py`, `src/po3bt/ui_model.py`; Test `tests/test_app.py`

**Interfaces:**
- Consumes: `BacktestSettings`, `run_backtest`, `split_summary`, `breakdown`, `equity_curve`, `proxy_disagreement`, `runlog`.
- Produces:
  - `ui_model.settings_from_form(form: dict) -> BacktestSettings`: a pure function, so it is testable.
  - The app:
    - **Sidebar** sections:
      - Market (asset, duration, dates).
      - Indicator timeframes: multiselect of 1m/3m/5m/15m/1h, limited to TFs ≤ the duration; rule any/all/at least N.
      - Mid reaction (kinds, touch, close rule, direction).
      - PO3 (Auto/number, DR width).
      - Bet (stake, premium, cap).
      - Filters (sessions, hours, weekdays).
      - Holdout %.
      - A "Sync data" button, which runs `sync_polymarket` + Binance for the range and shows the `SyncReport`.
      - A "Run" button.
    - **Main area:**
      - Metric tiles for the In-sample and Holdout columns: n, win rate, break-even, p-value, PnL, ROI, max DD.
      - A banner "configurations tried for this range: N", red when N > 20.
      - The equity curve.
      - Breakdown tabs.
      - Skip counts.
      - Proxy disagreement.
      - The trade table with CSV download.
      - A trade drill-down: a plotly candlestick of the 1m bars around the trade, PO3 bands of the chosen TF, and decision/entry markers.
    - **Copy:** under the tiles, a fixed caption: "Profitable only if win rate is above break-even in the HOLDOUT column; tune on in-sample only."

- [ ] **Step 1: Write failing tests:**
  - `settings_from_form({...defaults...})` returns a `BacktestSettings` equal to the defaults.
  - `streamlit.testing.v1.AppTest.from_file("app/streamlit_app.py")` runs with `PO3BT_CACHE` pointing at the Task 11 synthetic cache. After clicking Run, it shows no exception and a metric labelled "Holdout win rate".
  - An empty date range → it renders "No bets in this range" (Review Focus 4).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
  - The cache dir comes from env `PO3BT_CACHE`, default `./data`.
  - Wrap `run_backtest` in `st.cache_data` keyed by `settings_hash()`.
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: all pass.
- [ ] **Step 5: Manual check.**
  - `uv run python -m po3bt.data.sync --asset btc --duration 5m --start 2026-09-01 --end 2026-10-21`.
  - Then `uv run streamlit run app/streamlit_app.py`.
  - Run with defaults → it completes in < 60 s with a warm cache. Note the timing in the Checkpoint.
- [ ] **Step 6: Checkpoint.** List all files and the measured run time.

---

## Next plans (not in this plan)

- **Plan 2:** SMT engine port (both states), parity export in Pine + parity tests (spec §6.3), signals B and C.
- **Plan 3:** mode 2 (intrabar replay).
- **Plan 4:** deploy (Streamlit Community Cloud + Supabase Storage).
