### Task 3: Signal diagnostics

**Files:**
- Create: `src/po3bt/stats/diagnostics.py`
- Test: `tests/stats/test_diagnostics.py`

**Interfaces:**
- Consumes: `metrics.day_block_bootstrap`; the bet columns `won`, `entry`, `fee_ps`,
  `start_ts`, `dir`, `strength`, `first_touch`, `session`, `hour`, `weekday`, `kind`, `tfs`
  and `regime`; `add_features` columns `vol_bucket` and `trend_rel`.
- Produces:
  - **`CONDITIONS`:**

    ```python
    CONDITIONS = (
        "vol_bucket", "trend_rel", "strength_bucket", "first_touch",
        "session", "hour", "weekday", "kind", "tfs", "regime",
    )
    ```

    `FLAG_Q = 0.10` and `FLAG_MIN_N = 100`.
  - **`diagnostics.accuracy(bets: pd.DataFrame) -> dict`** with keys `n`, `hit_rate`,
    `p_vs_half` (two-sided binomial), `excess` (hit − mean entry), and `excess_ci_low` /
    `excess_ci_high`. The CI comes from `day_block_bootstrap` on a copy with `fee_ps = 0`.
  - **`diagnostics.strength_bucket(strength: pd.Series) -> pd.Series`:** `"n/a"` for NaN.
    Otherwise `"low"`, `"mid"` or `"high"` by terciles of the non-NaN values (`pd.qcut`,
    duplicates dropped). Fewer than 3 distinct values give `"all"`.
  - **`diagnostics.bh(pvalues: Sequence[float]) -> list[float]`:** Benjamini-Hochberg, monotone,
    capped at 1. NaN stays NaN and is excluded from the count.
  - **`diagnostics.condition_table(bets: pd.DataFrame) -> pd.DataFrame`**, with columns
    `condition`, `group`, `n`, `hit_rate`, `excess`, `p_vs_rest`, `q` and `flagged`:
    - It covers every condition present in the frame.
    - `p_vs_rest` is the two-sided binomial p of the group's hits against the hit rate of the
      other groups of the same condition. A single group, or n = 0, gives NaN.
    - `q` = `bh` over all rows.
    - `flagged` = `q < FLAG_Q and n >= FLAG_MIN_N`.
  - **`diagnostics.horizon_table(bets: pd.DataFrame, markets: pd.DataFrame, window_s: int) -> pd.DataFrame`**,
    with columns `k`, `n` and `hit_rate`, for k = 1, 2, 3. A bet scores whether its `dir`
    matches the resolved outcome of the market opening at `start_ts + (k − 1)·window_s`
    (Up = +1). Missing or unresolved markets are skipped.

- [ ] **Step 1: Write the failing tests** with hand-made frames:
  - accuracy numbers (60 of 100 at entry 0.5 → excess 0.10, and `p_vs_half` equals the binomial
    computed in the test);
  - a planted group (n = 200, hit 0.70 against 0.50 for the rest) is flagged, and a noise
    group is not;
  - `bh([0.01, 0.04, 0.03])` == `approx([0.03, 0.04, 0.04])`;
  - NaN handling;
  - single-group and empty conditions;
  - strength buckets;
  - the horizon: k = 2 reads the next window's market, and missing ones are skipped.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

