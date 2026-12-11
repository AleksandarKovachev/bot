# Live alerts

`po3bt.live` runs the same PO3 and SMT port as the backtests on live candles and sends each new
SMT to Telegram. It runs 24/7 on a free Linux server, so your PC can be off.

- **Feeds:** OANDA v20 for CFDs (gold, silver, indices, FX; a free practice account is enough)
  and Binance spot for crypto (no account). TradingView and MT5 stay your charts; they are not
  data sources here.
- **Timeframes:** every instrument runs on several timeframes at once (default 1m, 5m, 15m and
  1h). Each alert names its timeframe and lists the other timeframes where an SMT of the same
  side stands on the chart.
- **Closed bars only:** a bar is stepped once it has closed, so an alert is what the indicator
  shows after the close. An SMT that appears and vanishes inside a forming bar is never sent.
- **DXY:** OANDA has no dollar index. Gold and silver are compared with each other only.
- **Crude oil:** WTI (`WTICO_USD`) is compared with Brent (`BCO_USD`) and with USD/CAD, read
  inverted (`"inverted": true`: CAD follows oil), like ICT SMT Cycles v30.0 does on CFDs. The
  NYMEX futures pairing of the indicator (CL with BZ and RBOB) has no OANDA feed.

## Set up

1. **OANDA practice token.** Open a free practice (demo) account at oanda.com, then "Manage API
   Access" → generate a token. Keep it secret.
2. **Telegram bot.** In Telegram, talk to @BotFather → `/newbot` → copy the bot token. Send your
   bot any message, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy
   `chat.id`.
3. **Config.** Copy `config/live.example.json` to `config/live.json` and edit the instruments.
   `config/live.json` is yours: the server setup never overwrites it.

| Key | Meaning |
|---|---|
| `timeframes` | default timeframes: `1m 5m 15m 30m 1h 4h 1d`; an instrument may set its own |
| `cycles` | SMT cycles, as in ICT SMT Cycles: `3M 10M 30M 90M AM/PM SESS D W M Q Y` |
| `tolerance_pct` | the indicator's correlate tolerance % |
| `warmup_bars` | bars loaded per timeframe at start-up; W needs two full weeks |
| `alerts` | which events are sent: `new`, `gone`, `protected`, `broken`, `new_dealing_range` |
| `instruments[].feed` | `oanda` or `binance`; the correlates use the same feed |
| `instruments[].kind` | `forex`, `forex_jpy`, `index`, `metal`, `crypto` or `other` (the PO3 multiplier) |
| `instruments[].mintick` | the price step, for the PO3 range and the price format |
| `correlates[].inverted` | true for a correlate that moves opposite to the chart |

OANDA symbols use an underscore: `XAU_USD`, `XAG_USD`, `NAS100_USD`, `SPX500_USD`, `US30_USD`,
`WTICO_USD`, `BCO_USD`, `EUR_USD`, `USD_CAD`. Binance symbols do not: `BTCUSDT`.

## Use a MetaTrader 5 broker feed on Windows

The live service can read candles from the logged-in MT5 desktop terminal. This is useful for
broker-specific symbols such as Vantage's `NAS100FT`; use the exact symbols shown in that account's
Market Watch for the Nasdaq chart and its S&P 500 / Dow correlates.

Install the optional Windows connector and sign in to the broker's MT5 desktop terminal:

```
uv sync --extra mt5
```

Then set the instrument's feed to `mt5` in `config/live.json`. For example, replace the placeholder
correlate names below with the exact Market Watch names from your Vantage account:

```json
{
  "feed": "mt5",
  "symbol": "NAS100FT",
  "label": "Nasdaq 100",
  "short": "NAS",
  "kind": "index",
  "mintick": 0.1,
  "correlates": [
    {"symbol": "<Vantage S&P 500 symbol>", "short": "SPX"},
    {"symbol": "<Vantage Dow 30 symbol>", "short": "DJ"}
  ]
}
```

The terminal must be connected and have enough candle history for the selected warm-up periods.
In MT5, increase **Tools → Options → Charts → Max. bars in chart** if the warm-up fetch returns too
few bars. Set `mt5_path` in the top-level JSON config only if the terminal is not discovered
automatically. The feed converts the server's bar times to UTC: `"mt5_server_clock": "ny+7"`
(the default, Vantage: New York + 7 h) or `"utc"` for a server that already runs on UTC.

## Try it

```
export OANDA_TOKEN=...            # never commit it
uv run python -m po3bt.live check  --config config/live.json
uv run python -m po3bt.live replay --config config/live.json --last 30
uv run python -m po3bt.live levels --config config/live.json --near 0.5
```

`check` asks every symbol on every timeframe for its last candle and prints OK or the error.
`replay` warms up on history and prints the last events it found (to `data/live/replay.csv`):
compare a few with TradingView before you trust the alerts. `levels` prints every Year /
Quarter / Month level SMT on the daily candles (marked `[Recent]` when the indicator's default
"Show: Recent" draws it; the rest it draws with "All") and the almost-SMTs it draws dotted
("SMT?"): a level nobody took that one side came within `--near` % of this period.

The cycle windows follow each market's trading day: CFDs and FX open at 17:00 NY, so the Monday
session that opens on Sunday is Monday's (Day, Week) and the first session of a month is that
month's; crypto keeps the 19:00 NY day. ICT SMT Cycles v29.8 uses the same clock.

## Run it 24/7 on a free server

Any always-on Ubuntu machine works, for example an Oracle Cloud "Always Free" VM (x86 or ARM).
The service needs no inbound port.

```
git clone https://github.com/AleksandarKovachev/bot.git && cd bot
./deploy/setup_server.sh          # installs uv, Python 3.12, the app and a systemd service
sudo nano /etc/po3bt-live.env     # OANDA_TOKEN, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
sudo nano /opt/po3bt/app/config/live.json
sudo systemctl restart po3bt-live
journalctl -u po3bt-live -f       # the log; the first message in Telegram says "started"
```

To update: `git pull` in the checkout and run `./deploy/setup_server.sh` again, then
`sudo systemctl restart po3bt-live`. Every event is also written to
`/opt/po3bt/app/data/live/events.csv`.
