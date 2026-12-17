"""The values of the Po43 screenshots that our Vantage replays must reproduce.

Read off data/screenshots/matrix-unlocked (local only): the LIQUIDITY tables of 08 / 09 (NQ
Nov. 27), 12 (NQ Dec. 3), 13 / 16 / 17 (NQ Dec. 8) and the Dow table of Dec. 8 (crops in
CATALOGUE.md, "Replay"). Prices are as printed: CME MNQ for NAS100ft, IC Markets' Dow for DJ30ft;
our CFDs differ by a per-day offset, fitted as the median difference. Times are New York.
"""

import statistics
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from po3bt.timeutil import NY

TOLERANCE = {"NAS100ft": 4.0, "DJ30ft": 2.0}  # points, after the day's offset
OFFSET_RANGE = {"NAS100ft": (-0.5, 4.0), "DJ30ft": (-52.0, -44.0)}  # their price minus ours


@dataclass(frozen=True)
class Table:
    as_of: str  # the screenshot's time (HH:MM): what was untaken then
    cells: dict[str, tuple[float, str | None]]  # "PD H" -> (price, taken HH:MM | "-" | None)


TABLES = {
    ("NAS100ft", "2026-11-27"): Table("06:45", {
        "LO M H": (26864.50, None), "LO M L": (26695.75, None), "LO A L": (26645.25, "06:44"),
    }),
    ("NAS100ft", "2026-12-03"): Table("07:10", {
        "PD H": (27553.75, "22:47"), "PD L": (27236.50, "18:52"),
        "Asia H": (27608.50, "-"), "Asia L": (27191.50, "05:00"),
        "LO A H": (27530.00, "-"), "LO A L": (27341.25, "04:00"),
        "LO M H": (27444.50, "-"), "LO M L": (27176.25, "06:32"),
        "London H": (27530.00, "-"), "London L": (27087.75, "07:09"),
        "LO D H": (27329.25, "-"), "LO D L": (27087.75, "07:09"),
    }),
    ("NAS100ft", "2026-12-08"): Table("13:00", {
        "PD H": (27120.00, "-"), "PD L": (26374.75, "-"),
        "Asia H": (26724.75, "04:01"), "Asia L": (26411.50, "-"),
        "LO A H": (26711.50, "04:01"), "LO A L": (26638.50, "04:54"),
        "LO M H": (26743.50, "09:46"), "LO M L": (26595.50, "05:42"),
        "London H": (26743.50, "09:46"), "London L": (26586.50, "08:33"),
        "LO D H": (26694.75, "07:00"), "LO D L": (26586.50, "08:33"),
        "AM A H": (26720.25, "09:43"), "AM A L": (26630.75, "08:30"),
        "AM M H": (26820.50, "-"), "AM M L": (26544.25, "10:41"),
        "NY AM H": (26820.50, "-"), "NY AM L": (26482.00, "-"),
        "AM D H": (26670.50, "12:41"), "AM D L": (26482.00, "-"),
        "PM A H": (26723.75, "-"), "PM A L": (26495.75, "-"),
    }),
    ("DJ30ft", "2026-12-08"): Table("09:33", {
        "PD H": (50933.20, "-"), "PD L": (50327.40, "19:00"),
        "PPD H": (51411.40, "-"), "PPD L": (50636.20, "18:00"),
        "PW H": (51436.50, "-"), "PW L": (50616.40, "18:00"),
        "Asia H": (50554.50, "03:55"), "Asia L": (50319.50, "-"),
        "LO A H": (50562.00, "04:00"), "LO A L": (50463.00, "05:34"),
        "LO M H": (50578.50, "09:32"), "LO M L": (50479.50, "05:32"),
        "London H": (50578.50, "09:32"), "London L": (50420.00, "-"),
        "LO D H": (50544.00, "07:00"), "LO D L": (50420.00, "-"),
        "AM A H": (50544.50, "09:27"), "AM A L": (50472.00, "08:49"),
    }),
}  # fmt: skip

_BASIS = ("IC Markets' Dow is the cash index, DJ30ft follows the futures: the basis shrinks about "
          "1.5-2 points a day toward the Dec. 18 expiry, so an older day's price sits further from "
          "Dec. 8's offset (PD H and L both +4.5, PPD H and L both +6: the same bars)")

# (symbol, day, "<cell> price" | "<cell> taken") -> why ours differs: a feed difference, not a rule.
KNOWN_DIFFS: dict[tuple[str, str, str], str] = {
    ("DJ30ft", "2026-12-08", f"{cell} price"): _BASIS
    for cell in ("PD H", "PD L", "PPD H", "PPD L", "PW H", "PW L")
}


def ny_ts(day: str, hhmm: str) -> int:
    """A New York time of a trading day: 18:00 and later is the evening before."""
    d = date.fromisoformat(day)
    if int(hhmm[:2]) >= 18:
        d -= timedelta(days=1)
    return int(datetime.strptime(f"{d} {hhmm}", "%Y-%m-%d %H:%M").replace(tzinfo=NY).timestamp())


def day_offset(theirs: dict[str, tuple[float, str | None]], ours: dict[str, float]) -> float:
    """Their price minus ours: the median over the cells both have."""
    return statistics.median(theirs[c][0] - ours[c] for c in theirs if c in ours)
