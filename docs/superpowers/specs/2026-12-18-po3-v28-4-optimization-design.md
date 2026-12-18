# ICT PO3 v28.4: optimization pass (short design, approved 2026-12-18)

Why: the user runs PO3 on TradingView Basic (0.5 s calculation limit, at most 5000 bars, 2
indicators per chart); v28.3 compiles. A static audit of v28.3 ranked the remaining per-bar
work; the user approved every cut, including the two larger ones.

Cuts (same output unless noted):
1. FVG / iFVG kept as data and drawn on the last bar only (no per-gap box / label objects on
   history); their upkeep loops run only when price reaches a gap (array.max / array.min).
   FVG boxes are now created after the SMR outlines, so they sit on top of them.
2. SMR pair scan only when its inputs moved (gap stores, PO3 bands, a break, or an add on the
   previous scan), behind a min / max overlap test.
3. Metals-reference and spot requests only when set; W / M / Y open requests only when read;
   Engineered Liquidity's HTF contexts with calc_bars_count of ~3x the chart's span.
4. NWOG / NDOG period-end times only on the bars that read them; Nearest Only stops early.
5. Output change: the W / M open requests also return the previous week's / month's high and
   low; when the chart's bars do not hold the whole period (1m on Basic), Projected
   Liquidity's Week / Month levels and the table's PW row use them (PW shows on 1m charts).
   The liquidity parity export therefore runs with Week off (po3bt.liquidity_parity).

Approaches: a Profiler-first pass was offered; the user had no Profiler numbers yet and
approved the audit's list; the Profiler on v28.3 vs v28.4 is the check afterwards.
Not changed: the last-bar rebuild of the PO3 zones (realtime rollback needs it).
