### Task 7: XRP and DOGE

**Files:**
- Modify: `src/po3bt/sim/backtest.py` (`SYMBOLS`), `src/po3bt/data/polymarket.py` (`LONG_NAMES`),
  `src/po3bt/data/sync.py` (`BINANCE_SYMBOLS`), `src/po3bt/indicator/smt.py` (`CORRELATES`)
- Test: `tests/data/test_polymarket.py`, `tests/sim/test_backtest.py` (`test_the_symbol_tables_agree`)

**Interfaces — the values:**
- `SYMBOLS`: `xrp → "XRPUSDT"`, `doge → "DOGEUSDT"`.
- `LONG_NAMES`: `xrp → "xrp"`, `doge → "dogecoin"`. Verified on Gamma:
  `xrp-up-or-down-october-27-2026-7pm-et` and `dogecoin-up-or-down-october-27-2026-7pm-et`.
- `CORRELATES`: `xrp` and `doge → ("BTCUSDT", "ETHUSDT", "SOLUSDT")`.
- `BINANCE_SYMBOLS`: `xrp → ["XRPUSDT", "BTCUSDT", "ETHUSDT", "SOLUSDT"]` and
  `doge → ["DOGEUSDT", "BTCUSDT", "ETHUSDT", "SOLUSDT"]`.

- [ ] **Step 1: Write the failing tests:**
  - `slug_for("xrp","5m",1793145300) == "xrp-updown-5m-1793145300"`;
  - `slug_for("doge","1h",1793142000) == "dogecoin-up-or-down-october-27-2026-7pm-et"`;
  - `slug_for("xrp","1h",1793142000) == "xrp-up-or-down-october-27-2026-7pm-et"`;
  - the symbol tables cover the same assets.
- [ ] **Step 2: Run them** and expect FAIL.
- [ ] **Step 3: Add the entries.**
- [ ] **Step 4: Run the full suite** and expect PASS.
  - Run: `uv run pytest -q`
- [ ] **Step 5: Checkpoint.**

---

