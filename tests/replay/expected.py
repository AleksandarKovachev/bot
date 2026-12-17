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


@dataclass(frozen=True)
class Seen:
    """A setup drawn on a screenshot. None: not shown (not asserted)."""

    symbol: str
    day: str
    setup: str | None  # purge | sweep
    dir: int
    decision: tuple[str, str]  # the label time's window (NY, bar closes)
    label: str | None = None
    level: str | None = None
    t1: float | None = None
    t1_name: str | None = None
    t2: float | None = None
    t2_name: str | None = None
    phase: str | None = None
    macro: bool | None = None
    extreme: float | None = None
    entry: float | None = None
    stop: float | None = None
    smt: bool | None = None
    unasserted: tuple[tuple[str, str], ...] = ()  # (field, why the data cannot show it)


def around(hhmm: str, minutes: int = 2) -> tuple[str, str]:
    t = datetime.strptime(hhmm, "%H:%M")
    return tuple((t + timedelta(minutes=k)).strftime("%H:%M") for k in (-minutes, minutes))


_ENTRY_30S = "their entry filled inside the decision minute on a 30s / 5s chart; ours has no gap"
SEEN = [
    Seen("NAS100ft", "2026-11-27", "purge", -1, around("04:20"), label="LO M", t1=26645.25,
         t1_name="LO A L", extreme=26864.50, entry=26833.00, stop=26868.75, smt=True),
    Seen("NAS100ft", "2026-12-03", "sweep", -1, around("05:31"), label="LO D",
         level="30m 05:00 H", phase="A", t1=27176.25, t1_name="LO M L", entry=27315.50, smt=True,
         unasserted=(("entry", "ours 27305.85: the newest gap; theirs sits 10 points higher"),)),
    Seen("NAS100ft", "2026-12-08", "sweep", -1, around("06:19"), label="LO D",
         level="30m 05:00 H", phase="M", t1=26411.50, t1_name="Asia L", t2=26374.75,
         t2_name="PD L", entry=26644.50, smt=True,
         unasserted=(("entry", "ours 26634.35: the newest gap; theirs ran away (no gap)"),)),
    Seen("NAS100ft", "2026-12-08", None, 1, ("07:08", "07:12"), t1_name="LO M H",
         entry=26671.50),
    Seen("NAS100ft", "2026-12-08", "sweep", 1, around("09:16"), label="AM M", level="AM A L",
         phase="M", macro=True, t1=26720.25, t1_name="AM A H", t2=26743.50, t2_name="LO M H",
         entry=26603.75, stop=26601.00, smt=True),
    Seen("NAS100ft", "2026-12-08", "purge", 1, around("09:34"), label="AM M", t1=26720.25,
         t1_name="AM A H", t2=26743.50, t2_name="LO M H", smt=True),
    Seen("NAS100ft", "2026-12-08", "purge", -1, around("09:57"), label="AM M", phase="D",
         macro=True, t1=26411.50, t1_name="Asia L", t2=26374.75, t2_name="PD L", entry=26710.50,
         smt=False, unasserted=(("smt", "ours sees a 3m / 10m SMT on SP500ft / DJ30ft; theirs "
                                        "none on MES / MYM"),)),
    Seen("NAS100ft", "2026-12-08", None, 1, ("10:41", "11:09"), phase="D", macro=True,
         t1=26820.50, t1_name="AM M H", t2=27120.00, t2_name="PD H", entry=26529.25, smt=True),
    Seen("DJ30ft", "2026-12-08", "purge", 1, around("08:52"), label="AM M", phase="A",
         macro=True, t1=50544.50, t1_name="AM A H", t2=50578.50, t2_name="LO M H",
         entry=50478.00, stop=50461.92, smt=True),
    Seen("DJ30ft", "2026-12-08", "sweep", 1, around("09:01"), label="AM M", level="Failed L",
         phase="M", macro=True, t1=50544.50, t1_name="AM A H", extreme=50442.50, entry=50462.00,
         stop=50440.49, smt=True),
    Seen("DJ30ft", "2026-12-08", "purge", -1, around("09:30"), label="AM M", phase="M",
         t1=50420.00, t1_name="London L", t2=50319.50, t2_name="Asia L", entry=50536.20,
         stop=50581.39, smt=True, unasserted=(("entry", _ENTRY_30S),)),
]

# Index into SEEN -> why our bars cannot reproduce it (a feed difference, not a rule).
KNOWN_MISSES: dict[int, str] = {
    3: "the label's type and time are hidden; its entry 26671.50 is the near edge of our 07:12 "
       "gap (26671.03 + 1.04), but no long of ours decides at 07:08-07:12: the 07:03 bar takes "
       "the 06:30 candle's low 26647.52 and closes back above it, but London's last 30m candle "
       "expires with London at 07:00 (only shorts on LO D H fire at 07:01-07:02)",
    4: "their 'AM A L' +5 sits near 26602 while their own table has AM A L at 26630.75 (taken "
       "08:30); our lows of 08:28-09:16 are 26567-26585 (MNQ 26568-26586): no level of ours is "
       "near their extreme",
}
# Setups of ours per day, session block and type that the screenshots do not show: a guard
# against firing on every wick (arming every swept level gave up to 34), not Po43's count,
# which the screenshots do not give (v2 makes 2-14).
EXTRA_BOUND = 15
