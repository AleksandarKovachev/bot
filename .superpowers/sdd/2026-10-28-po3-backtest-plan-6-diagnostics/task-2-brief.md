### Task 2: Signal gates

**Files:**
- Modify: `src/po3bt/settings.py`, `src/po3bt/sim/backtest.py`, `src/po3bt/presets.py` (if
  `settings_from_dict` needs the new fields; it should not), `tests/fixtures/synthetic_cache.py`
  (only if a gate test needs candles; prefer crafted frames)
- Test: `tests/test_settings.py`, `tests/sim/test_backtest.py`, `tests/sim/test_lookahead.py`

**Interfaces:**
- Produces:
  - **Settings:**
    - constants `TREND_FILTERS = ("off", "with", "against")` and
      `VOL_FILTERS = ("off", "low", "mid", "high")`;
    - fields `trend_filter: str = "off"`, `vol_filter: str = "off"`, `min_strength: float = 0.0`
      and `first_touch_only: bool = False`, appended last;
    - `ValueError` for unknown values and for `min_strength < 0`.
  - **Counts:** `COUNT_KEYS` gains `gated` after `filtered`. The invariant becomes
    `signals == bets + filtered + gated + no_price + no_fill + no_trades + above_cap`.
  - **Gate order:** after `_allowed` and before pricing.
    - `trend_filter` (via `FeatureSource.htf_trend` and `trend_rel`): a `flat` trend is gated
      whenever the filter is on.
    - `vol_filter`: `unknown` is gated whenever the filter is on.
    - `min_strength`: applies only when the bet's `strength` is not NaN.
    - `first_touch_only`: applies only when `mid` is not NaN.
  - **Warm-up:** with a trend or volatility gate on, the candle load extends the warm-up to
    `max(current, features.warmup_s(duration))`. Otherwise it is unchanged.

- [ ] **Step 1: Write the failing tests:**
  - settings validation and the hash;
  - each gate on the synthetic cache:
    - `min_strength` above the WIN bar's strength gates it (`gated == 1`);
    - `first_touch_only` gates a repeat;
    - `vol_filter="low"` on the short fixture gates every signal as unknown;
  - the invariant per gate;
  - warm-up extension only with trend or volatility on (spy on `load_1m`);
  - `test_lookahead`: one parametrisation with all four gates on (`vol_filter="high"`,
    `trend_filter="with"`, `min_strength=0.1`, `first_touch_only=True`) on a crafted long
    cache from `tests/fixtures/finder_cache.py` (Plan 5).
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

