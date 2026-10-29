## Global Constraints

- **Python and commands:** Python **3.12**, managed by `uv`.
  - Before `uv`: `export PATH="/c/Users/aleksandarnikolaev/AppData/Roaming/Python/Python39/Scripts:$PATH"`.
  - Tests: `uv run pytest`.
- **Git:** no git commits, branches, worktrees, stashes or pushes by tooling. The owner commits
  manually. Every "Checkpoint" step only lists the changed files.
- **Dependencies:** no new dependencies. Only public, unauthenticated APIs.
- **Tests:** they always run in the **foreground**. Leave no processes running.
  - A test that spawns a job kills it in a `finally`.
- **Timezones:** session, hour and weekday logic stays in `America/New_York`.
- **Fill rule (spec §1).** Except under `fill = "last_quote"`, a bet's price uses only data with
  timestamp **≥ decision_ts + latency_s**.
  - `next_quote` waits at most `max_wait_s`.
  - `trades` reads [decision_ts + latency_s, decision_ts + latency_s + fill_window_s].
  - Both bounds are inclusive.
- **No lookahead:** a decision at `decision_ts` uses only 1m candles with `ts < decision_ts`
  (unchanged).
- **Changed defaults:** `BacktestSettings` defaults become `fill = "next_quote"`,
  `latency_s = 2`, `max_wait_s = 90` and `fill_window_s = 10`.
  - The synthetic test cache returns settings with `fill = "last_quote"`, so the existing
    expected numbers keep their meaning.
- **Coverage:** `COVERAGE_MIN = 0.95`.
- **Windows host:**
  - Never call `os.kill(pid, 0)` on Windows. Signal 0 there is `CTRL_C_EVENT`.
  - Spawn jobs with `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`.
- **Changing behaviour on purpose:** a task that does so updates the existing tests that pin the
  old behaviour, and lists them in its Files block.

