### Task 1: Finder spec and the search space

**Files:**
- Create: `src/po3bt/search/__init__.py`, `src/po3bt/search/spec.py`, `src/po3bt/search/space.py`
- Test: `tests/search/test_finder_spec.py`, `tests/search/test_finder_space.py`

**Interfaces:**
- Consumes: `BacktestSettings`, `SIGNALS`, `MODES`, `BASELINES` and `FILLS` (Plan 4);
  `ui_model.available_tfs`, `window_minutes` and `describe_settings`; `cycles.runs_on`, `DEFAULT_CYCLES`;
  `mid_reaction.BAND_KINDS`, `TOUCHES`, `CLOSE_RULES` and `DIRECTIONS`; `po3.DR_WIDTH`;
  `smt_signal.SMT_STATES`; `smt.CORRELATES`; `timeutil.REGIME_CUTOVER_1` and `_2`.
- Produces:
  - **`spec.FinderError(Exception)`.**
  - **`spec.FinderSpec`:** frozen dataclass. Fields, in order:
    - `asset: str`, `duration: str`, `start_ts: int`, `end_ts: int`;
    - `regime: str = "current"` (`current` or `all`);
    - `holdout_frac: float = 0.2`;
    - `families: tuple[str, ...] = ("mid", "smt", "confluence", "baseline")`;
    - `modes: tuple[str, ...] = ("after_close",)`;
    - `budget: int = 300`;
    - `fill: str = "next_quote"`, `premium: float = 0.01`, `latency_s: int = 2`;
    - `seed: int = 0`, `min_bets_per_fold: int = 20`, `stake: float = 10.0`.

    `ValueError` for:
    - a `fill` of `last_quote` or one not in `FILLS`;
    - families not in `SIGNALS`, or empty;
    - modes not in `MODES`, or empty;
    - `budget < 1`;
    - `holdout_frac` not in (0, 1);
    - `end_ts <= start_ts`.

    Plus `to_json() -> str` and `FinderSpec.from_json(text: str) -> FinderSpec`.
  - **`spec.effective_start(spec) -> int`:**
    - For `regime == "current"`:
      - 5m: `max(start_ts, REGIME_CUTOVER_2)`;
      - 15m: `max(start_ts, REGIME_CUTOVER_1)`;
      - 1h: `start_ts`.
    - `ValueError("the range has no data in the current regime")` when the result is ≥ `end_ts`.
  - **`spec.holdout_start(spec) -> int`:**
    `math.ceil(effective_start + (1 − holdout_frac)·(end_ts − effective_start))`. This is the same
    boundary as `run_backtest`'s `holdout` flag for settings with that range and fraction.
  - **`space.Filter`:** frozen, with `id: str`, `sessions: frozenset[str] | None` and
    `price_cap: float`.
  - **`space.FILTERS`:** sessions in this order, None, `{"Asia"}`, `{"London"}`, `{"NY"}`,
    `{"Asia","London","NY"}`, times caps `(0.99, 0.60, 0.55, 0.52)`. That is 20 filters, with
    ids `"all|0.99"`, `"Asia|0.60"`, …, `"no-none|0.52"`.
  - **`space.fixed_configs(spec) -> list[BacktestSettings]`:**
    - each non-baseline family in `spec.families` at its `BacktestSettings` defaults;
    - when `"baseline"` is in the families: `up`, `down`, `drift`, and `momentum` and
      `mean_reversion` with `n` in 1, 2, 3, i.e. 9 configurations.
  - **`space.sample_configs(spec) -> list[BacktestSettings]`:**
    - It returns `fixed_configs` plus random draws (`random.Random(spec.seed)`) until
      `max(spec.budget, len(fixed))` distinct `settings_hash` values, or until `50·budget`
      attempts.
    - Every configuration has the spec's asset and duration, `start_ts = effective_start`,
      `end_ts`, `holdout_frac`, `fill`, `premium`, `latency_s` and `stake`, with
      `price_cap = 0.99` and no session, hour or weekday filters.
    - **The draws:**
      - **Family:** uniform over the non-baseline families. **Mode:** uniform over
        `spec.modes`.
      - **Timeframes** (`tfs` and `smt_tfs`): a uniform size 1-3 (capped by the available
        timeframes), then a uniform subset of `available_tfs(duration)`.
      - **Rule:** `"any"` for one timeframe, else uniform over `any`, `all` and `atleast`, with
        `rule_n` uniform in 2..size.
      - **Mid reaction:** kinds a non-empty uniform subset of `BAND_KINDS`; touch, close_rule
        and direction uniform.
      - **PO3:** `po3 = "Auto"` and `dr_width` uniform over `DR_WIDTH`.
      - **SMT:**
        - cycles: a uniform subset of size 1-3 of the `DEFAULT_CYCLES` that run on at least one
          drawn `smt_tfs` (redraw the timeframes if there are none);
        - state uniform over `SMT_STATES`;
        - `min_corr` uniform in 1..`len(CORRELATES[asset])`;
        - `tol_pct` from (0.0, 0.01, 0.05).
      - **Confluence:** `confluence_k` from (0, 1, 2) after close, else 0.
      - **Intrabar:** `max_minute` uniform in 1..`window_minutes(duration) − 1`.

- [ ] **Step 1: Write the failing tests:**
  - `FinderSpec` JSON round-trip;
  - every `ValueError` case;
  - `effective_start` for 5m, 15m and 1h, and the no-data error;
  - `holdout_start` equals the first ts that `run_backtest` flags `holdout` on the Plan 4
    synthetic cache settings with the same range and fraction;
  - `FILTERS` has 20 unique ids;
  - `fixed_configs` with all families gives 3 + 9;
  - `sample_configs` with `budget=40`:
    - is deterministic per seed;
    - every configuration constructs, with distinct hashes;
    - the range and fill come from the spec;
    - nothing intrabar is drawn unless `modes` has it;
    - SMT cycles always run on a drawn timeframe.
- [ ] **Step 2: Run them** and expect FAIL.
  - Run: `uv run pytest tests/search -q`
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

