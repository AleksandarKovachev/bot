# Pine sources of the ports

Copies of the TradingView indicators the Python code ports. The line numbers (`L1234`) in the
docstrings and comments refer to these files, so a new version of an indicator is added as a new
file and the old one stays until no module cites it.

| File | Indicator | Cited by |
|---|---|---|
| `ICT PO3 v27.11.txt` | ICT PO3 Streamlined v27.11, with the SMT engine still inside | `indicator/po3.py`, `indicator/smt.py`, `indicator/cycles.py` |
| `ICT PO3 v28.1.txt` | ICT PO3 Streamlined v28.1 (SMT split out), "Parity export" | `indicator/csd.py`, `fvg.py`, `liquidity.py`, `opens.py` (their line numbers) |
| `ICT PO3 v28.2.txt` | ICT PO3 Streamlined v28.2: the opens anchored on the exchange's periods, a cheaper NY clock | `parity.py` (PO3 columns) |
| `ICT PO3 v28.3.txt` | ICT PO3 Streamlined v28.3: the Liquidity Sweeper in Projected Liquidity (sweep states, NY AM / PM, 90m cycles, 30m candles, Nearest Only, PX liq_*) | `indicator/liquidity.py` (v28.3 rules), `liquidity_parity.py` |
| `ICT PO3 v28.4.txt` | ICT PO3 Streamlined v28.4.7: optimization pass (Engineered Liquidity and short-chart PW / PM on the last bar), (FVG / iFVG drawn on the last bar, SMR scan on change, gated requests) + PW / PM from the open requests on short charts | the last before the setups |
| `ICT PO3 v28.5.txt` | ICT PO3 Streamlined v28.5: the Purge & Revert / Sweep Reversal setups of Po43 on charts up to 30m (master switch, LONG / SHORT bubbles with the details on hover, setup rows in the Liquidity Table, alerts), PX pd / ppd / pw / book / setup / entry | `cfd/matrix.py`, `indicator/sweeper.py`, `setup_parity.py`; the one to compile |
| `ICT SMT Cycles v30.0.txt` | ICT SMT Cycles v30.0: the v29.6 rules, the reverse-SMT fix, "Parity export", the trading-day clock (v29.8), the almost-SMTs, one label per line (v29.9) and crude oil in Auto | `indicator/smt.py`, `cycles.py`, `htf_levels.py` (rules by version); `parity.py` (SMT columns) |
| `TMU.txt` | Time Cycles (TMU) — AMD, copied 2026-12-09 (it has no version number) | `indicator/tmu.py`, `indicator/opens.py` (its Opening Lines) |

`smt.py` and `cycles.py` cite the v27.11 line numbers, where the cycle loop was first ported,
and name the rules added in v29.6 and v29.8 by version. ICT PO3 v28.5 and ICT SMT Cycles v30.0
are the ones to compile in TradingView, also for a parity export
([docs/parity.md](../docs/parity.md)); v28.2 changes no value the ports read, v28.3 adds the
Projected Liquidity rules `liquidity.py` names by version (its line numbers stay v28.1's).
