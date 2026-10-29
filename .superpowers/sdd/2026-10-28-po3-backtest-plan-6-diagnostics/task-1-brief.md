### Task 1: Causal bet features and reaction strength

**Files:**
- Create: `src/po3bt/stats/features.py`
- Modify: `src/po3bt/signals/mid_reaction.py` and `src/po3bt/signals/intrabar.py` (the `strength`
  detail), `src/po3bt/sim/backtest.py` (`strength` and `first_touch` bet columns)
- Test: `tests/stats/test_features.py`, `tests/signals/test_mid_reaction.py`,
  `tests/sim/test_backtest.py`, `tests/sim/test_lookahead.py`

**Interfaces:**
- Produces:
  - **The `strength` column.** `mid_reaction_series` gains it (float64): NaN without a signal,
    else `abs(close - band.mid) / (band.hi - band.mid)`. The intrabar reading's `detail` gains
    `"strength"` with the same value.
  - **The `strength` bet column** (float64, after `mid`). It comes from A's largest fired
    timeframe, like `kind` and `mid`, and is NaN without A.
  - **The `first_touch` bet column** (bool, after `strength`). The backtest loop records the
    `decision_ts` of every window whose decision is a signal (before filters and pricing),
    keyed by `(mid, dir)`. A bet is a first touch when no earlier signal on its key fired in
    `(decision_ts − TOUCH_WINDOWS·window_s, decision_ts)`. A bet with NaN `mid` is True.
  - **`features.FeatureSource(candles_1m: pd.DataFrame, duration: str)`:**
    - `.vol_pct(decision_ts: int) -> float`: ATR(`ATR_LENGTH`) / close of the duration bars
      closed by `decision_ts`, as the percentile rank (share ≤ current) among the previous
      `VOL_LOOKBACK` such values. NaN with fewer than `VOL_MIN_HISTORY` previous values.
    - `.htf_trend(decision_ts: int) -> int`: sign(close of the last 1h bar closed by the
      decision − the close `TREND_BARS` bars before). 0 without history.

    It reuses `po3.atr_series` and `bars.resample`.
  - **`features.vol_bucket(p: float) -> str`:** `"unknown"` for NaN, `"low"` for < 1/3,
    `"mid"` for < 2/3, else `"high"`.
  - **`features.trend_rel(trend: int, direction: int) -> str`:** `"flat"` for 0, else
    `"with"` or `"against"`.
  - **`features.warmup_s(duration: str) -> int`:**
    `max((VOL_LOOKBACK + ATR_LENGTH + 1)·WINDOW_S[duration], (TREND_BARS + 1)·3600)`.
  - **`features.add_features(bets: pd.DataFrame, s: BacktestSettings, cache_dir: Path) -> pd.DataFrame`:**
    a copy plus `vol_pct`, `vol_bucket`, `htf_trend` and `trend_rel`. It loads chart candles from
    `min(decision_ts) − warmup_s` to `max(decision_ts)`. Empty bets return the empty frame with
    the four columns.

- [ ] **Step 1: Write the failing tests:**
  - strength on a crafted bar: close 4140 on a band with mid 4131 and hi 4144.5 → `9 / 13.5`;
  - the intrabar detail equals the series row at a closed minute;
  - `vol_pct`:
    - is NaN below 504 history values;
    - is 1.0 for a new maximum ATR and 0.0 for a new minimum, on crafted candles;
  - `htf_trend` with crafted 1h closes;
  - both functions ignore a candle at `ts == decision_ts` with an extreme value;
  - `vol_bucket` edges at exactly 1/3 and 2/3;
  - `first_touch`: on the synthetic cache, a second signal on the same level within 3 windows
    is False;
  - `add_features` on empty and non-empty bets;
  - `test_lookahead`: the `strength` and `first_touch` columns are added to the compared fields.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

