import calendar
import io
import os
import time
import zipfile
from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests

MONTHLY_URL = "https://data.binance.vision/data/spot/monthly/klines/{symbol}/1m/{symbol}-1m-{period}.zip"
DAILY_URL = "https://data.binance.vision/data/spot/daily/klines/{symbol}/1m/{symbol}-1m-{period}.zip"
REST_URL = "https://data-api.binance.vision/api/v3/klines"

REQUEST_TIMEOUT_S = 30
REST_PAGE_LIMIT = 1000
CANDLE_MS = 60_000
DAY_MS = 86_400_000

PRICE_COLUMNS = ["open", "high", "low", "close", "volume"]

REPLACE_ATTEMPTS = 20


def _empty_frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ts": pd.Series(dtype="int64"),
            **{name: pd.Series(dtype="float64") for name in PRICE_COLUMNS},
        }
    )


def parse_kline_lines(lines: list[str]) -> pd.DataFrame:
    """Parse header-less Binance kline CSV lines into a sorted, de-duplicated frame.

    Open times are normalised to unix seconds from seconds, milliseconds or microseconds.
    """
    rows = []
    for line in lines:
        fields = line.strip().split(",")
        if fields[0].isdigit():  # skips blank lines and any header row
            rows.append(fields[:6])
    if not rows:
        return _empty_frame()

    raw = pd.DataFrame(rows, columns=["open_time", *PRICE_COLUMNS])
    open_time = raw["open_time"].astype("int64").to_numpy()
    ts = np.where(
        open_time >= 10**15,
        open_time // 1_000_000,
        np.where(open_time >= 10**12, open_time // 1_000, open_time),
    )
    frame = pd.DataFrame({"ts": ts.astype("int64")})
    for name in PRICE_COLUMNS:
        frame[name] = raw[name].astype("float64").to_numpy()
    return _sorted_unique(frame)


def _sorted_unique(frame: pd.DataFrame) -> pd.DataFrame:
    return (
        frame.drop_duplicates(subset="ts", keep="last")
        .sort_values("ts")
        .reset_index(drop=True)
    )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_date(ts: int) -> date:
    return datetime.fromtimestamp(ts, tz=timezone.utc).date()


def _day_start_ms(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp()) * 1000


def _download_zip_lines(url: str) -> list[str] | None:
    """Return the CSV lines of the zip at url, or None when it is not published (404)."""
    response = requests.get(url, timeout=REQUEST_TIMEOUT_S)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        return archive.read(archive.namelist()[0]).decode("utf-8").splitlines()


def _fetch_rest_day(symbol: str, day: date, now: datetime) -> pd.DataFrame:
    """Fetch the closed candles of one UTC day from the REST API, paging by startTime."""
    start_ms = _day_start_ms(day)
    day_end_ms = start_ms + DAY_MS
    now_ms = int(now.timestamp() * 1000)
    lines: list[str] = []
    while start_ms < day_end_ms:
        response = requests.get(
            REST_URL,
            params={
                "symbol": symbol,
                "interval": "1m",
                "startTime": start_ms,
                "endTime": day_end_ms - 1,
                "limit": REST_PAGE_LIMIT,
            },
            timeout=REQUEST_TIMEOUT_S,
        )
        response.raise_for_status()
        page = response.json()
        # the candle still forming is not final, so it is never returned
        lines.extend(
            ",".join(str(value) for value in row[:6])
            for row in page
            if row[0] + CANDLE_MS <= now_ms
        )
        if len(page) < REST_PAGE_LIMIT:
            break
        start_ms = page[-1][0] + CANDLE_MS
    return parse_kline_lines(lines)


def _write_parquet(frame: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # a per-process temp name, so concurrent workers filling one cold cache never share a file
    tmp_path = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        frame.to_parquet(tmp_path, index=False)
        for attempt in range(REPLACE_ATTEMPTS):
            try:
                os.replace(tmp_path, path)
                return
            except PermissionError:  # Windows: another process has the destination open
                if attempt == REPLACE_ATTEMPTS - 1:
                    if path.exists():
                        return  # another process wrote the same data
                    raise
                time.sleep(0.05)
    finally:
        tmp_path.unlink(missing_ok=True)


def _load_day(symbol: str, day: date, cache_dir: Path, now: datetime) -> pd.DataFrame:
    if day == now.date():
        return _fetch_rest_day(symbol, day, now)  # today is still changing: never cached
    path = cache_dir / "binance" / symbol / "daily" / f"{day.isoformat()}.parquet"
    if path.exists():
        return pd.read_parquet(path)
    lines = _download_zip_lines(DAILY_URL.format(symbol=symbol, period=day.isoformat()))
    frame = (
        parse_kline_lines(lines)
        if lines is not None
        else _fetch_rest_day(symbol, day, now)  # daily zip not published yet
    )
    if not frame.empty:
        _write_parquet(frame, path)
    return frame


def _load_days(
    symbol: str, first_day: date, last_day: date, cache_dir: Path, now: datetime
) -> list[pd.DataFrame]:
    day_count = (last_day - first_day).days + 1
    return [
        _load_day(symbol, first_day + timedelta(days=offset), cache_dir, now)
        for offset in range(day_count)
    ]


def _load_complete_month(
    symbol: str,
    month_start: date,
    first_day: date,
    last_day: date,
    range_ts: tuple[int, int],
    cache_dir: Path,
    now: datetime,
) -> list[pd.DataFrame]:
    period = f"{month_start.year:04d}-{month_start.month:02d}"
    path = cache_dir / "binance" / symbol / f"{period}.parquet"
    if not path.exists():
        lines = _download_zip_lines(MONTHLY_URL.format(symbol=symbol, period=period))
        if lines is None:  # monthly zip not published yet: use the daily zips instead
            return _load_days(symbol, first_day, last_day, cache_dir, now)
        _write_parquet(parse_kline_lines(lines), path)
    start_ts, end_ts = range_ts
    return [pd.read_parquet(path, filters=[("ts", ">=", start_ts), ("ts", "<", end_ts)])]


def _month_starts(first_day: date, last_day: date) -> Iterator[date]:
    month_start = first_day.replace(day=1)
    while month_start <= last_day:
        yield month_start
        month_start = (month_start + timedelta(days=32)).replace(day=1)


def load_1m(symbol: str, start_ts: int, end_ts: int, cache_dir: Path) -> pd.DataFrame:
    """Load 1-minute candles with start_ts <= ts < end_ts.

    Complete UTC months come from monthly zips, cached permanently as {YYYY-MM}.parquet.
    The current month comes from daily zips cached per day; days whose zip is not
    published yet (usually yesterday and today) fall back to the REST API, and today's
    data is never cached.
    """
    now = _utc_now()
    today = now.date()
    frames: list[pd.DataFrame] = []
    if start_ts < end_ts:
        first_day = _utc_date(start_ts)
        last_day = min(today, _utc_date(end_ts - 1))
        for month_start in _month_starts(first_day, last_day):
            month_end = month_start.replace(
                day=calendar.monthrange(month_start.year, month_start.month)[1]
            )
            span = (max(first_day, month_start), min(last_day, month_end))
            if month_start < today.replace(day=1):
                frames += _load_complete_month(
                    symbol, month_start, *span, (start_ts, end_ts), cache_dir, now
                )
            else:
                frames += _load_days(symbol, *span, cache_dir, now)
    frames = [frame for frame in frames if not frame.empty]
    if not frames:
        return _empty_frame()
    combined = pd.concat(frames, ignore_index=True)
    return _sorted_unique(combined[(combined.ts >= start_ts) & (combined.ts < end_ts)])
