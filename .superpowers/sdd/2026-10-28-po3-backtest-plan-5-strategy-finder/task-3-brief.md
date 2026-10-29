### Task 3: Filters, score, folds and walk-forward

**Files:**
- Create: `src/po3bt/search/evaluate.py`
- Test: `tests/search/test_finder_evaluate.py`

**Interfaces:**
- Consumes: `space.Filter`, `FILTERS`; `metrics.summary`.
- Produces:
  - **`evaluate.Z_ONE_SIDED_95 = 1.6448536269514722`.**
  - **`evaluate.apply_filter(bets: pd.DataFrame, f: Filter) -> pd.DataFrame`:** keeps the
    sessions in `f.sessions` (None keeps all) and `entry <= f.price_cap`.
  - **`evaluate.candidates(bets_by_hash: Mapping[str, pd.DataFrame], holdout_start: int, filters=FILTERS) -> dict[str, pd.DataFrame]`:**
    keys are `f"{hash}|{filter.id}"`, and values are the pre-holdout bets
    (`start_ts < holdout_start`) after the filter.
  - **`evaluate.score(bets: pd.DataFrame) -> float`:** `-inf` for no bets, else
    Wilson-lower(wins, n, z) − mean(entry + fee_ps).
  - **`evaluate.make_folds(start_ts: int, stop_ts: int) -> list[tuple[int, int]]`:**
    - UTC calendar months when `stop − start ≥ 183·86400`, else ISO weeks starting Monday
      00:00 UTC.
    - The first and last folds are clipped to the range, and empty folds are dropped.
  - **`evaluate.WalkForward`:** frozen, with:
    - `picks: list[tuple[int, int, str | None]]`, i.e. (lo, hi, key) per test fold;
    - `oos_bets: pd.DataFrame`.
  - **`evaluate.walk_forward(cands: Mapping[str, pd.DataFrame], folds: list[tuple[int, int]], min_bets_per_fold: int) -> WalkForward`:**
    - The test folds are indices ≥ 2. For fold i, training is `start_ts < folds[i][0]`.
    - A candidate is eligible with ≥ `min_bets_per_fold · i` training bets.
    - The pick is the maximum score. Ties go to the higher training PnL, then the smaller key.
    - The OOS bets are the pick's bets in [lo, hi). No eligible candidate → key None and no
      bets.
    - `ValueError("need at least 3 folds before the holdout, got N")` for fewer than 3 folds.
  - **`evaluate.recommend(cands, n_folds: int, min_bets_per_fold: int) -> str | None`:** the
    maximum score among candidates with ≥ `min_bets_per_fold · n_folds` bets, with the same
    tie-break.
  - **`evaluate.fold_pnls(bets, folds) -> list[float]`:** the PnL per fold, 0.0 when empty.
  - **`evaluate.holm(pvalues: Sequence[float]) -> list[float]`:** Holm step-down, monotone,
    capped at 1, NaN kept as NaN, in input order.

- [ ] **Step 1: Write the failing tests:**
  - `apply_filter` sessions and cap;
  - the `score` value on 60 wins of 100 at break-even 0.5 equals the Wilson formula computed in
    the test;
  - `make_folds`:
    - weeks for 30 days and months for 200 days;
    - clipping;
    - a Monday boundary;
  - `walk_forward` with three hand-made candidates over 5 weekly folds:
    - candidate A is best on training folds 0-1 and B best on 0-2, so the picks are A, then B,
      then B;
    - the OOS bets are exactly the picked candidates' bets in their test folds;
    - a candidate below the minimum bets is never picked;
    - all candidates ineligible gives picks with None and empty OOS;
    - 2 folds → `ValueError`;
  - `holm([0.01, 0.04, 0.03]) == approx([0.03, 0.06, 0.06])`.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

