"""python -m po3bt.live {check|replay|levels|run} --config CONFIG

check   every configured symbol answers on its feed and timeframes
replay  warm up on recent history and print the last SMT events (compare with TradingView)
levels  the Year / Quarter / Month level SMTs and almost-SMTs on daily candles (po3bt.live.levels)
run     the always-on loop with Telegram alerts (systemd runs this on the server)

OANDA_TOKEN holds the OANDA API token (a free practice account works); TELEGRAM_BOT_TOKEN and
TELEGRAM_CHAT_ID turn the alerts on. None of them is ever printed.
"""

import argparse
import logging
import os
import sys
import time
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from po3bt.live.config import TIMEFRAMES, ConfigError, LiveConfig, load_config
from po3bt.live.engine import Engine
from po3bt.live.feeds import BinanceFeed, FeedError, MetaTrader5Feed, OandaFeed
from po3bt.live.levels import level_report
from po3bt.live.telegram import Telegram

OANDA_ENV = "OANDA_TOKEN"


def make_feeds(cfg: LiveConfig) -> dict:
    feeds: dict = {}
    if "binance" in cfg.feeds():
        feeds["binance"] = BinanceFeed()
    if "oanda" in cfg.feeds():
        token = os.environ.get(OANDA_ENV)
        if not token:
            raise ConfigError(f"{OANDA_ENV} is not set: the config lists OANDA instruments")
        feeds["oanda"] = OandaFeed(token, cfg.oanda_env)
    if "mt5" in cfg.feeds():
        feeds["mt5"] = MetaTrader5Feed(cfg.mt5_path, server_clock=cfg.mt5_server_clock)
    return feeds


def cmd_check(cfg: LiveConfig, feeds: dict, args) -> int:
    failed = 0
    for inst in cfg.instruments:
        for symbol in (inst.symbol, *(c.symbol for c in inst.correlates)):
            for tf in cfg.timeframes_of(inst):
                try:
                    last = feeds[inst.feed].recent(symbol, TIMEFRAMES[tf], 2)
                    status = f"OK  last close {last[-1].close}" if last else "NO CANDLES"
                except FeedError as exc:
                    status = f"FAILED  {exc}"
                failed += not status.startswith("OK")
                print(f"{inst.feed:8} {symbol:12} {tf:4} {status}")
    return 1 if failed else 0


def cmd_replay(cfg: LiveConfig, feeds: dict, args) -> int:
    path = cfg.data_dir / "replay.csv"
    if path.exists():
        path.unlink()
    engine = Engine(cfg, feeds, None, log_path=path)  # the live event log stays untouched
    engine.warm_up()
    rows = path.read_text(encoding="utf-8").splitlines()[1:]
    print("events:", dict(Counter(row.split(",")[4] for row in rows)))
    for row in rows[-args.last :]:
        print(row)
    return 0


def cmd_levels(cfg: LiveConfig, feeds: dict, args) -> int:
    now = int(time.time())
    for inst in cfg.instruments:
        print("\n".join(level_report(inst, feeds[inst.feed], now, args.near)))
    return 0


def cmd_run(cfg: LiveConfig, feeds: dict, args) -> int:
    Engine(cfg, feeds, Telegram.from_env()).run_forever()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m po3bt.live")
    parser.add_argument("command", choices=["check", "replay", "levels", "run"])
    parser.add_argument("--config", type=Path, default=Path("config/live.json"))
    parser.add_argument("--last", type=int, default=30, help="replay: events to print")
    parser.add_argument("--near", type=float, default=0.5, help="levels: almost-SMT distance %%")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout
    )
    try:
        cfg = load_config(args.config)
        feeds = make_feeds(cfg)
    except (ConfigError, FeedError, OSError) as exc:
        print(f"config: {exc}", file=sys.stderr)
        return 2
    commands = {"check": cmd_check, "replay": cmd_replay, "levels": cmd_levels, "run": cmd_run}
    try:
        return commands[args.command](cfg, feeds, args)
    except FeedError as exc:
        print(f"feed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
