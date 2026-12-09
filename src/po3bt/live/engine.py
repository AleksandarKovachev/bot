"""The always-on loop: warm up on history, then step every newly closed bar and send alerts.

Each instrument runs one Pipeline per timeframe. An alert names its timeframe and lists the other
timeframes of the same instrument where an SMT of the same side stands on the chart, so one
message gives the multi-timeframe picture.
"""

import csv
import logging
import math
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from po3bt.indicator.cycles import CYCLES
from po3bt.live.config import TIMEFRAMES, Instrument, LiveConfig
from po3bt.live.events import SmtEvent
from po3bt.live.feeds import FeedError
from po3bt.live.pipeline import Pipeline, Series, Step
from po3bt.live.telegram import Telegram
from po3bt.timeutil import NY

log = logging.getLogger("po3bt.live")

_ICON = {"new": {"bear": "🔴", "bull": "🟢"}, "gone": "⚪", "protected": "🛡",
         "broken": "✖"}  # fmt: skip
_WORD = {"new": "SMT", "gone": "SMT gone", "protected": "SMT protected", "broken": "SMT broken"}


def ny_clock(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=NY).strftime("%d-%m %H:%M")


def fmt_price(value: float, mintick: float) -> str:
    decimals = max(0, -math.floor(math.log10(mintick) + 1e-9))
    return f"{value:.{decimals}f}"


def standing_cycles(step: Step | None, side: str) -> list[str]:
    """The cycles with an SMT of this side on the chart after step."""
    if step is None or step.smt is None:
        return []
    chart = getattr(step.smt, f"chart_{side}")
    return [CYCLES[ci] for ci, on in enumerate(chart) if on]


def format_event(
    inst: Instrument, tf: str, event: SmtEvent, step: Step, others: dict[str, list[str]]
) -> str:
    icon = _ICON[event.kind]
    icon = icon[event.side] if isinstance(icon, dict) else icon
    side = "Bearish" if event.side == "bear" else "Bullish"
    extreme = "High" if event.side == "bear" else "Low"

    def price(value: float) -> str:
        return fmt_price(value, inst.mintick)

    lines = [
        f"{icon} {side} {_WORD[event.kind]} · {inst.label} ({inst.symbol}) · {tf}",
        f"{'+'.join(event.cycles)} vs {'+'.join(event.who) or '-'}",
        f"{extreme} {price(event.to_price)} (ref {price(event.from_price)} at "
        f"{ny_clock(event.from_ts)}) · {ny_clock(event.ts)} NY",
        f"DR {price(step.dr_low)}–{price(step.dr_low + step.dr_range)} · "
        f"EQ {price(step.dr_low + step.dr_range / 2)} · PO3 {step.po3:g}",
    ]
    also = [f"{other} {'+'.join(cycles)}" for other, cycles in others.items() if cycles]
    lines.append(f"Also {side.lower()} on: {' · '.join(also)}" if also else "Other TFs: none")
    return "\n".join(lines)


class EventLog:
    FIELDS = ("utc", "ny", "symbol", "tf", "kind", "side", "cycles", "who", "from_ny",
              "from_price", "to_ny", "to_price")  # fmt: skip

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            with path.open("w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(self.FIELDS)

    def write(self, symbol: str, tf: str, event: SmtEvent) -> None:
        with self.path.open("a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow([
                datetime.fromtimestamp(event.ts, timezone.utc).isoformat(), ny_clock(event.ts),
                symbol, tf, event.kind, event.side, "+".join(event.cycles), "+".join(event.who),
                ny_clock(event.from_ts), event.from_price, ny_clock(event.to_ts), event.to_price,
            ])  # fmt: skip


class Engine:
    def __init__(
        self,
        cfg: LiveConfig,
        feeds: dict,
        telegram: Telegram | None = None,
        log_path: Path | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ):
        missing = cfg.feeds() - set(feeds)
        if missing:
            raise ValueError(f"no feed for {sorted(missing)}")
        self.cfg = cfg
        self.feeds = feeds
        self.telegram = telegram
        self._clock = clock
        self._sleep = sleep
        self.pipelines = [
            Pipeline(inst, tf, TIMEFRAMES[tf], cfg.cycles, cfg.tolerance_pct)
            for inst in cfg.instruments
            for tf in cfg.timeframes_of(inst)
        ]
        # (feed, symbol, tf) -> closed candles; a symbol shared by several instruments loads once.
        self.series: dict[tuple[str, str, str], Series] = {}
        for p in self.pipelines:
            for symbol in p.symbols():
                self.series.setdefault((p.inst.feed, symbol, p.tf), Series())
        self.log = EventLog(log_path or cfg.data_dir / "events.csv")
        self._last_poll: dict[str, float] = {}

    def _view(self, p: Pipeline) -> dict[str, Series]:
        return {s: self.series[(p.inst.feed, s, p.tf)] for s in p.symbols()}

    def notify(self, text: str) -> None:
        log.info(text.replace("\n", " | "))
        if self.telegram is not None:
            self.telegram.send(text)

    def warm_up(self) -> None:
        """Load history and step through it; events are logged, never sent."""
        for (feed, symbol, tf), series in self.series.items():
            bars = self.cfg.warmup_bars.get(tf, 1000)
            added = series.add(self.feeds[feed].history(symbol, TIMEFRAMES[tf], bars))
            log.info("warm-up %s %s %s: %d bars", feed, symbol, tf, added)
        for p in self.pipelines:
            for step in p.process(self._view(p)):
                for event in step.events:
                    self.log.write(p.inst.symbol, p.tf, event)
        polled = self._clock() - self.cfg.poll_delay_seconds
        self._last_poll = {tf: polled for tf in TIMEFRAMES}

    def _due(self, tf: str, now: float) -> bool:
        # A timeframe is polled once one of its bars closed since its last poll.
        secs = TIMEFRAMES[tf]
        last = self._last_poll.get(tf)
        return last is None or now // secs > last // secs

    def poll(self) -> int:
        """Fetch the last candles of every due timeframe, step new bars, send alerts. Returns the
        number of alerts sent."""
        now = self._clock()
        due = {tf for tf in TIMEFRAMES if self._due(tf, now - self.cfg.poll_delay_seconds)}
        for (feed, symbol, tf), series in self.series.items():
            if tf in due:
                series.add(self.feeds[feed].recent(symbol, TIMEFRAMES[tf]))
        for tf in due:
            self._last_poll[tf] = now - self.cfg.poll_delay_seconds
        sent = 0
        for p in self.pipelines:
            if p.tf not in due:
                continue
            for step in p.process(self._view(p)):
                sent += self._handle(p, step)
        return sent

    def _handle(self, p: Pipeline, step: Step) -> int:
        sent = 0
        alerts = self.cfg.alerts
        for event in step.events:
            self.log.write(p.inst.symbol, p.tf, event)
            if alerts.get(event.kind, False):
                others = {
                    q.tf: standing_cycles(q.last, event.side)
                    for q in self.pipelines
                    if q.inst is p.inst and q.tf != p.tf
                }
                self.notify(format_event(p.inst, p.tf, event, step, others))
                sent += 1
        if step.dr_changed and alerts.get("new_dealing_range", False):
            high = step.dr_low + step.dr_range
            self.notify(
                f"📐 {p.inst.label} {p.tf} entered a new PO3 range "
                f"{fmt_price(step.dr_low, p.inst.mintick)}–{fmt_price(high, p.inst.mintick)} "
                f"(PO3 {step.po3:g})"
            )
            sent += 1
        return sent

    def run_forever(self, max_polls: int | None = None) -> None:
        self.warm_up()
        names = ", ".join(f"{i.symbol} {'/'.join(self.cfg.timeframes_of(i))}"
                          for i in self.cfg.instruments)  # fmt: skip
        self.notify(f"✅ po3bt live started · {names}")
        failures = 0
        polls = 0
        while max_polls is None or polls < max_polls:
            now = self._clock()
            self._sleep(max(1.0, 60 - now % 60 + self.cfg.poll_delay_seconds))
            try:
                self.poll()
                failures = 0
            except FeedError as exc:
                failures += 1
                log.warning("poll failed (%d in a row): %s", failures, exc)
                if failures in (3, 30):
                    self.notify(f"⚠ po3bt live: data errors ({failures} in a row): {exc}")
            polls += 1
