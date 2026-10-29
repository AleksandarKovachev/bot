"""Signal A: a candle touches the mid of a PO3 band and closes back, so the next window reverses."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from po3bt.indicator.po3 import Band, auto_mult, bands_in, dr_low_for, po3_series

BAND_KINDS = frozenset({"RHRL", "FCL", "EQ"})
TOUCHES = frozenset({"mid", "band"})
CLOSE_RULES = frozenset({"beyond_mid", "outside_band", "inside_band", "any"})
DIRECTIONS = frozenset({"reversal", "continuation"})

NO_SIGNAL = (0, None, "none")
CONFLICT = (0, None, "conflict")


@dataclass(frozen=True)
class MidReactionCfg:
    kinds: frozenset[str] = BAND_KINDS
    touch: str = "mid"
    close_rule: str = "beyond_mid"
    direction: str = "reversal"

    def __post_init__(self):
        unknown_kinds = set(self.kinds) - BAND_KINDS
        if unknown_kinds:
            raise ValueError(
                f"unknown band kinds {sorted(unknown_kinds)}, expected {sorted(BAND_KINDS)}"
            )
        for name, value, allowed in (
            ("touch", self.touch, TOUCHES),
            ("close_rule", self.close_rule, CLOSE_RULES),
            ("direction", self.direction, DIRECTIONS),
        ):
            if value not in allowed:
                raise ValueError(f"unknown {name} {value!r}, expected one of {sorted(allowed)}")


def _reacts_from_above(o: float, l: float, c: float, band: Band, cfg: MidReactionCfg) -> bool:
    edge = band.mid if cfg.touch == "mid" else band.hi
    if not o > edge >= l:
        return False
    if cfg.close_rule == "beyond_mid":
        return c > band.mid
    if cfg.close_rule == "outside_band":
        return c > band.hi
    if cfg.close_rule == "inside_band":
        return band.lo <= c <= band.hi
    return True


def _reacts_from_below(o: float, h: float, c: float, band: Band, cfg: MidReactionCfg) -> bool:
    edge = band.mid if cfg.touch == "mid" else band.lo
    if not o < edge <= h:
        return False
    if cfg.close_rule == "beyond_mid":
        return c < band.mid
    if cfg.close_rule == "outside_band":
        return c < band.lo
    if cfg.close_rule == "inside_band":
        return band.lo <= c <= band.hi
    return True


def reaction_strength(c: float, band: Band) -> float:
    """How far the close is past the band mid, in half-band widths (1.0 at the band edge)."""
    return abs(c - band.mid) / (band.hi - band.mid)


def mid_reaction(
    o: float, h: float, l: float, c: float, bands: list[Band], cfg: MidReactionCfg
) -> tuple[int, Band | None, str]:
    """Judge one closed bar against the bands: (dir, band, reason).

    A bar reacts to a band when it opens on one side of the touch level, trades through it
    and closes back by the close rule. A reaction from above (a bounce up) is +1 for a
    reversal and -1 for a continuation; from below it is the opposite. Reactions on both
    sides at once are a conflict, and with several on one side the band whose mid is
    nearest the touching extreme wins.
    """
    enabled = [band for band in bands if band.kind in cfg.kinds]
    from_above = [band for band in enabled if _reacts_from_above(o, l, c, band, cfg)]
    from_below = [band for band in enabled if _reacts_from_below(o, h, c, band, cfg)]
    if from_above and from_below:
        return CONFLICT
    if not from_above and not from_below:
        return NO_SIGNAL
    if from_above:
        band = min(from_above, key=lambda candidate: abs(candidate.mid - l))
        direction = 1
    else:
        band = min(from_below, key=lambda candidate: abs(candidate.mid - h))
        direction = -1
    return (direction if cfg.direction == "reversal" else -direction), band, "signal"


def mid_reaction_on_prior_grid(
    previous_close: float,
    previous_po3: float,
    o: float,
    h: float,
    l: float,
    c: float,
    cfg: MidReactionCfg,
) -> tuple[int, Band | None, str]:
    """Judge a bar (closed or still forming) on the grid of the bar before it.

    The grid comes from the previous bar's close and PO3 only, so nothing from the judged
    bar's own close leaks into the bands. mid_reaction_series and the intrabar reader both
    go through here, which keeps a completed partial bar equal to its series row.
    """
    mult = auto_mult(previous_close)
    dr_range = previous_po3 / mult
    dr_low = dr_low_for(previous_close, previous_po3, mult)
    bands = bands_in(l, h, dr_low, dr_range)
    return mid_reaction(o, h, l, c, bands, cfg)


def mid_reaction_series(
    bars: pd.DataFrame,
    tf_secs: int,
    cfg: MidReactionCfg,
    po3: str | int = "Auto",
    dr_width: str = "Auto",
) -> pd.DataFrame:
    """The reaction of every closed bar to the grid that was in force while it formed.

    Bar i is judged on the grid of bar i - 1 (its PO3 and close), so nothing from the bar's
    own close leaks into the bands. Bar 0 has no previous bar and is always "none".
    """
    n = len(bars)
    po3_values = po3_series(bars, tf_secs, po3, dr_width).tolist()
    opens = bars["open"].to_numpy(dtype=float).tolist()
    highs = bars["high"].to_numpy(dtype=float).tolist()
    lows = bars["low"].to_numpy(dtype=float).tolist()
    closes = bars["close"].to_numpy(dtype=float).tolist()

    directions = np.zeros(n, dtype="int64")
    kinds: list[str | None] = [None] * n
    mids = np.full(n, np.nan)
    strengths = np.full(n, np.nan)
    reasons = ["none"] * n
    for i in range(1, n):
        direction, band, reason = mid_reaction_on_prior_grid(
            closes[i - 1], po3_values[i - 1], opens[i], highs[i], lows[i], closes[i], cfg
        )
        directions[i] = direction
        reasons[i] = reason
        if band is not None:
            kinds[i] = band.kind
            mids[i] = band.mid
            strengths[i] = reaction_strength(closes[i], band)

    return pd.DataFrame(
        {
            "close_ts": bars["close_ts"].to_numpy(dtype="int64"),
            "dir": directions,
            "kind": pd.Series(kinds, dtype=object),
            "mid": mids,
            "strength": strengths,
            "reason": reasons,
        }
    )
