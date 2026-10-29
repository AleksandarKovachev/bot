### Task 4: Health checks

**Files:**
- Create: `src/po3bt/stats/health.py`
- Test: `tests/stats/test_health.py`

**Interfaces:**
- Produces:
  - **`health.Check`:** frozen, with `level: str` (`"error"`, `"warning"`, `"info"`),
    `code: str` and `message: str`.
  - **`health.health_checks(bets: pd.DataFrame, counts: dict[str, int], s: BacktestSettings, coverage: pd.DataFrame, split: dict, flagged_groups: int = 0) -> list[Check]`.**
    Ordered error, warning, info, then by the order below. The `code`s and exact messages
    (`{}` are values; percentages via `ui_model.fmt_pct`):

    | Code | Level | Message |
    |---|---|---|
    | `coverage` | error | `"Only {pct} of the range's windows are synced (minimum 95%)."` |
    | `coverage_month` | warning | `"{month}: only {pct} of its windows are synced."` (one per month < 80%) |
    | `last_quote` | error | `"Prices come from quotes before the decision (last_quote): not tradable in TWAP regimes or intrabar."` |
    | `fill_delay` | warning | `"{pct} of bets were filled more than 60 s after the decision."` (> 20%) |
    | `lost_signals` | warning | `"{pct} of signals got no price or fill."` (> 10%) |
    | `few_big_wins` | warning | `"Without its 10 best bets the run loses money."` |
    | `clustered` | info | `"{pct} of bets repeat a level and side within 3 windows."` (> 20%) |
    | `cluster_flip` | warning | `"The first bet per level has the opposite edge to all bets."` |
    | `mixed_regimes` | warning | `"The run mixes resolution rules: {regimes}."` |
    | `few_bets` | warning | `"Only {n} bets: too few to judge (200+)."` |
    | `clustered_significance` | warning | `"Significant per bet (p {p}) but not per day (p_boot {pb}): bets cluster."` |
    | `small_holdout` | warning | `"The holdout has only {n} bets."` (< 50) |
    | `fee_unknown` | warning | `"{n} windows have fees without a usable schedule and were skipped."` |
    | `unresolved` | info | `"{n} windows are not resolved yet."` |
    | `worth_a_gate` | info | `"{n} condition groups stand out in Diagnostics."` |

    - `clustered` and `cluster_flip` read `first_touch`. `few_big_wins` applies only when the
      total PnL > 0.
    - `clustered_significance` uses `split["all"]["p_value"]` and `p_boot`.
    - `small_holdout` uses `split["holdout"]["n"]`.

- [ ] **Step 1: Write the failing tests:** one test per code (triggered, and not triggered at
  the threshold edge), plus the ordering and the empty-bets case (`few_bets` with n = 0 and
  no crash).
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

