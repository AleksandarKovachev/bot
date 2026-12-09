import pandas as pd

TF_SECONDS = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "1h": 3600}
# Every timeframe resample and the multi-timeframe combine accept. TF_SECONDS stays the Polymarket
# set (its markets and the search space); the CFD research also reads 30m and 4h (UTC buckets).
ALL_TF_SECONDS = {**TF_SECONDS, "30m": 1800, "4h": 14400}

BAR_COLUMNS = ["ts", "close_ts", "open", "high", "low", "close", "volume", "n_minutes"]


def resample(df_1m: pd.DataFrame, tf: str) -> pd.DataFrame:
    """Aggregate sorted 1m candles into epoch-aligned bars of the given timeframe.

    A bar's ts is the minute ts floored to a multiple of the timeframe, which matches
    TradingView's UTC-midnight alignment for every timeframe in TF_SECONDS. A bar exists
    only if at least one minute falls in its bucket (n_minutes says how many), so gaps in
    the input stay gaps and nothing is forward-filled.
    """
    if tf not in ALL_TF_SECONDS:
        raise ValueError(f"unsupported timeframe {tf!r}, expected one of {list(ALL_TF_SECONDS)}")
    tf_secs = ALL_TF_SECONDS[tf]

    bars = (
        df_1m.assign(bar_ts=df_1m["ts"] // tf_secs * tf_secs)
        .groupby("bar_ts", sort=True)
        .agg(
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            volume=("volume", "sum"),
            n_minutes=("ts", "count"),
        )
        .rename_axis("ts")
        .reset_index()
    )
    bars["close_ts"] = bars["ts"] + tf_secs
    return bars[BAR_COLUMNS].astype(
        {"ts": "int64", "close_ts": "int64", "n_minutes": "int64"}
    )
