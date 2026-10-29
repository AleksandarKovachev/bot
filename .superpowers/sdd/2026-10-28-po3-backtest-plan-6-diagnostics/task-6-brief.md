### Task 6: Finder profiles and gates in the search space

**Files:**
- Modify: `src/po3bt/search/spec.py`, `src/po3bt/search/space.py`, `src/po3bt/search/evaluate.py`,
  `src/po3bt/search/report.py`, `src/po3bt/search/job.py`
- Test: `tests/search/test_finder_spec.py`, `tests/search/test_finder_space.py`,
  `tests/search/test_finder_evaluate.py`, `tests/search/test_finder_cli.py`

**Interfaces:**
- Produces:
  - **`spec.PROFILES = ("conservative", "balanced", "aggressive")`.** `FinderSpec.profile: str = "balanced"`
    is appended last and validated.
  - **`space.filters_for(profile: str) -> tuple[Filter, ...]`:** the five session options times
    the profile's caps. `FILTERS` stays the balanced set.
  - **`evaluate.score(bets, profile: str = "balanced") -> float`:**
    - conservative: Wilson z = 2.326 minus break-even;
    - balanced: z = 1.645 minus break-even (unchanged);
    - aggressive: the bets' PnL when Wilson(z = 1.0) − break-even > 0, else −inf.
  - **`evaluate.min_bets_factor(profile) -> int`:** 2 for conservative, else 1.
  - **Profile threading:** `walk_forward`, `recommend` and `candidates` take
    `profile: str = "balanced"`. A candidate scoring −inf is never eligible.
  - **The sampled gates:**
    - `trend_filter` uniform over `TREND_FILTERS`;
    - `vol_filter` uniform over `VOL_FILTERS`;
    - `min_strength` from (0.0, 0.25, 0.5, 1.0), only for families that read A (mid,
      confluence), else 0.0;
    - `first_touch_only` with p = 0.5 for A families, else False.

    Fixed and baseline configurations keep every gate off.
  - **The report** gains `"profile"`.

- [ ] **Step 1: Write the failing tests:**
  - spec validation;
  - `filters_for` sizes 10, 20 and 10;
  - the three scores on hand-made bets;
  - aggressive with every candidate below the bound → no pick and `no_edge`;
  - conservative doubles the minimum bets;
  - the sampled gates only on A families;
  - `run_finder` on the momentum fixture with each profile still recommends momentum n = 1.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

