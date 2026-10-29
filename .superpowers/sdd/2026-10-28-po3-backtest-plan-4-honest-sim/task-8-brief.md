### Task 8: Baseline signals

**Files:**
- Create: `src/po3bt/signals/baseline.py`
- Modify: `src/po3bt/settings.py`, `src/po3bt/sim/backtest.py`, `src/po3bt/ui_model.py`,
  `app/streamlit_app.py`
- Test: `tests/signals/test_baseline.py`, `tests/sim/test_backtest.py`, `tests/test_ui_model.py`,
  `tests/test_app.py`, `tests/sim/test_lookahead.py` (add `baseline` to the signal parameter,
  after close only)

**Interfaces:**
- Produces:
  - **Settings:** `SIGNALS` gains `"baseline"`, and
    `settings.BASELINES = ("up", "down", "momentum", "mean_reversion", "drift")`.
    - Fields `baseline: str = "momentum"` and `baseline_n: int = 1` come after the Task 1 fields.
    - `ValueError` for an unknown baseline, for `baseline_n < 1`, and for
      `signal == "baseline"` with `mode == "intrabar"`.
  - **`baseline.baseline_dir(ts: np.ndarray, open_: np.ndarray, high: np.ndarray, low: np.ndarray, close: np.ndarray, t0: int, window_s: int, kind: str, n: int) -> tuple[int, str]`.**
    The arrays are 1m candles sorted by `ts`, and only rows with `ts < t0` are read.
    - It returns `(dir, reason)`, with reason `"signal"`, `"none"` or `"no_data"`.
    - **`up` / `down`:** `(1, "signal")` / `(-1, "signal")`.
    - **`momentum`:** sign(close of the last candle before t0 − open of the first candle with
      `ts >= t0 − n·window_s`).
      - No candle in [t0 − n·window_s, t0) → `no_data`.
      - Zero → `none`.
    - **`mean_reversion`:** the negated momentum.
    - **`drift`:** the candle with `ts == t0 − 60` must exist, else `no_data`. Then
      sign(c − (o + h + l + c) / 4). Zero → `none`.
  - **The backtest bet of a baseline:** `tfs = f"baseline:{kind}"`, `kind = None`, `mid = NaN`,
    no SMT.
  - **`ui_model`:**
    - `SIGNAL_LABELS["baseline"] = "Baseline"`;
    - `BASELINE_LABELS = {"up": "Always Up", "down": "Always Down", "momentum": "Momentum", "mean_reversion": "Mean reversion", "drift": "Pre-start drift"}`;
    - form keys `baseline` and `baseline_n`;
    - `describe_settings` reads e.g. `"Baseline: Momentum (n=2)"`.
  - **The app:** with signal Baseline, the Signal section shows the kind and `n`
    (`n` for momentum and mean reversion only) and hides the A/B controls.

- [ ] **Step 1: Write the failing tests** with crafted arrays:
  - each kind's direction;
  - `no_data` at the edges;
  - zero → `none`;
  - only `ts < t0` is read: a candle at `t0` with an extreme close changes nothing;
  - the backtest on the synthetic cache with `baseline="up"` bets Up on every resolved window
    with a price;
  - settings validation;
  - the form round-trip.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

