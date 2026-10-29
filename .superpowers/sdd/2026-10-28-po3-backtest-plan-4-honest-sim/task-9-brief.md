### Task 9: Day-block bootstrap and breakdowns

**Files:**
- Modify: `src/po3bt/stats/metrics.py`, `src/po3bt/ui_model.py` (tiles), `app/streamlit_app.py` (if
  a tile row needs it)
- Test: `tests/stats/test_metrics.py`, `tests/test_ui_model.py`

**Interfaces:**
- Produces:
  - **`SUMMARY_KEYS`** gains `p_boot`, `edge_ci_low` and `edge_ci_high`.
    `BOOT_REPS = 2000` and `BOOT_SEED = 0`.
  - **`metrics.day_block_bootstrap(bets: pd.DataFrame, reps: int = BOOT_REPS, seed: int = BOOT_SEED) -> tuple[float, float, float]`:**
    - A day is the UTC date of `start_ts`.
    - Aggregate per day first: n, wins, Σ break-even, Σ pnl.
    - Each rep sums D days drawn with replacement by `np.random.default_rng(seed)`.
    - `p_boot` = the share of reps with Σ pnl ≤ 0.
    - The CI holds the 2.5 / 97.5 percentiles of the rep's wins/n − Σ break-even/n.
    - Empty input gives NaN ×3.
  - **`summary`** fills the three keys.
  - **`BREAKDOWN_BY`** gains `month` (UTC "YYYY-MM" of `start_ts`, computed inside `breakdown`).
  - **`metrics.edge_at(bets: pd.DataFrame, extra: float) -> dict`** with keys `n`, `win_rate`,
    `break_even`, `edge`, `pnl`, `roi`.
    - Each entry becomes `min(entry + extra, 0.99)`.
    - The fee is `fee_rate·(p(1−p))^fee_exponent` (Task 3 columns), and the PnL is recomputed
      with `bet_result`.
  - **`ui_model.summary_tiles`** adds `("p (day bootstrap)", fmt_p(p_boot))`, and
    `BREAKDOWN_TABS` gains `("month", "Month")`.

- [ ] **Step 1: Write the failing tests:**
  - **all-winning days:** `p_boot == 0.0`;
  - **all-losing days:** `p_boot == 1.0`;
  - **seed determinism;**
  - **one day:** every rep equals the sample, so the CI is degenerate at the sample edge;
  - **known numbers:** `edge_at` on two bets
    (entry 0.50, fee_rate 0.07, exp 1, one win and one loss, stake 10, extra 0.01) equals the
    value computed by hand in the test with `bet_result` and `fee_per_share`;
  - **month breakdown** order;
  - **speed:** 2,000 reps over 250 days × 20 bets finish in < 1 s.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

