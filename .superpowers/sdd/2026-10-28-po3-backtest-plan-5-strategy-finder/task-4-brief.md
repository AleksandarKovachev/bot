### Task 4: Report, verdict and holdout reveal

**Files:**
- Create: `src/po3bt/search/report.py`
- Test: `tests/search/test_finder_report.py`

**Interfaces:**
- Consumes: Task 3; `metrics.summary`, `edge_at` and `day_block_bootstrap`; `settings_from_dict`;
  `ui_model.describe_settings`; `stats.runlog._json_safe` (import it).
- Produces:
  - **`report.LEADERBOARD_SIZE = 25`.** `report.REVEALS_ENV = "PO3BT_REVEALS"`, and
    `report.default_reveals_path() -> Path` (env, else `<repo>/runs/reveals.jsonl`).
  - **`report.build_report(spec: FinderSpec, settings_by_hash: Mapping[str, BacktestSettings], cands: Mapping[str, pd.DataFrame], folds, wf: WalkForward, recommendation: str | None) -> dict`.**
    The result is JSON-safe, with these keys:
    - **`spec`** (dict) and **`folds`** (list of [lo, hi]).
    - **`leaderboard`:** up to 25 rows, ordered by score, with keys:
      - `key`, `settings` (dict), `filter`, `description` (`describe_settings` + `" · " + filter id`);
      - `n`, `win_rate`, `break_even`, `edge`, `pnl`, `roi`, `score`;
      - `p_value`, `p_boot`;
      - `p_holm`: Holm over every candidate's `p_value`;
      - `folds_positive`, `folds_total`, `edge_plus_1c`.
    - **`walk_forward`:**
      - `summary`: `summary(oos_bets)`;
      - `picks`: [lo, hi, key, description];
      - `stability`: the share of test folds whose pick has the recommendation's hash;
      - `equity`: [[start_ts, cumulative pnl], …].
    - **`baselines`:** one row per baseline candidate with filter `all|0.99`, with keys `key`,
      `description`, `pre` (summary) and `oos` (summary of its bets in the test folds).
    - **`recommendation`:** key or None.
    - **`holdout`:** None.
    - **`verdict`:** `verdict(report_without_verdict, None)`.
  - **`report.verdict(report: dict, holdout: dict | None) -> dict`** returns
    `{"status": "tradeable" | "pre_holdout_pass" | "no_edge", "failed": [str, ...]}`.
    The checks and their exact messages:
    - no recommendation → `"no candidate had enough bets"`;
    - OOS edge ≤ 0 → `"walk-forward OOS edge ≤ 0"`;
    - `p_boot ≥ 0.05` → `"walk-forward p_boot ≥ 0.05"`;
    - OOS n < 200 → `"fewer than 200 walk-forward bets"`;
    - a baseline whose settings hash no walk-forward pick has, with OOS PnL ≥ the walk-forward's →
      `f"a baseline beat the walk-forward: {description}"`;
    - the recommendation's `edge_plus_1c` ≤ 0 → `"edge at +1¢ ≤ 0"`;
    - `folds_positive / folds_total < 0.6` → `"positive in fewer than 60% of folds"`;
    - with a holdout, its edge ≤ 0 → `"holdout edge ≤ 0"`.

    Any failure gives `no_edge`. Otherwise a holdout gives `tradeable`, and no holdout gives
    `pre_holdout_pass`.
  - **`report.reveal_holdout(run_dir: Path, bets_dir: Path, reveals_path: Path) -> dict`:**
    - It reads `run_dir/report.json`.
    - It loads the recommendation's bets parquet and applies its filter to the bets with
      `start_ts >= holdout_start`.
    - It sets `report["holdout"] = summary` (plus `edge`), recomputes the verdict and rewrites
      `report.json` atomically.
    - It appends
      `{"kind": "holdout_reveal", "asset", "duration", "start_ts", "end_ts", "key", "timestamp"}`
      to `reveals_path`.
    - It returns `{"summary": …, "reveals": count_reveals(...)}`.
    - No recommendation → `FinderError("nothing to reveal: no recommendation")`.
  - **`report.count_reveals(path: Path, asset: str, duration: str, start_ts: int, end_ts: int) -> int`.**

- [ ] **Step 1: Write the failing tests** with hand-made candidate frames:
  - every verdict branch, each with its exact message;
  - a picked baseline is not a "beating baseline";
  - `build_report` is `json.dumps`-able, with at most 25 rows ordered by score, and `p_holm` ≥
    `p_value`;
  - the stability value;
  - `reveal_holdout` reads only bets with `start_ts ≥ holdout_start` (a pre-holdout bet with
    an extreme pnl does not change it);
  - it bumps the reveal count to 1 and then 2;
  - the verdict becomes `tradeable` or `no_edge` by the holdout edge;
  - nothing to reveal raises.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

