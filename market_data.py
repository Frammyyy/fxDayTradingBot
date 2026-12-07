"""Historical candles with a local cache.

Why a cache:
  * Reproducibility: yfinance only serves the last ~60 days of 5-minute
    data, a window that moves every day. Comparing two settings is only fair
    on identical candles, so backtests read from a saved file.
  * More history over time: each refresh MERGES new candles into the file,
    so running --refresh every few weeks builds a longer history than any
    single download can give.

Files live in data/ (git-ignored), one CSV per symbol, e.g. data/EUR_USD_5m.csv.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

import pandas as pd

from symbols import split_pair, to_yfinance

logger = logging.getLogger(__name__)

DATA_DIR = Path("data")
INTERVAL = "5m"
INTERVAL_DELTA = pd.Timedelta(minutes=5)
FETCH_PERIOD = "60d"

Downloader = Callable[[str], pd.DataFrame]


def download_yfinance(symbol: str) -> pd.DataFrame:
    """Download recent 5-minute candles for an OANDA-named symbol from yfinance."""
    import yfinance as yf  # imported here so tests don't need it

    df = yf.download(to_yfinance(symbol), period=FETCH_PERIOD, interval=INTERVAL, progress=False)
    if df.empty:
        return df
    df.columns = df.columns.get_level_values(0)
    df.columns.name = None
    return normalize(df)


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    """UTC DatetimeIndex named 'time' (no freq), sorted, unique, no NaN closes."""
    df = df.copy()
    if not isinstance(df.index, pd.DatetimeIndex):
        df.index = pd.to_datetime(df.index, utc=True)
    elif df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    else:
        df.index = df.index.tz_convert("UTC")
    # Clear the frequency label so a fresh download and a CSV read-back are
    # identical objects (CSV can't store it, and gaps make it wrong anyway).
    df.index = pd.DatetimeIndex(df.index, freq=None, name="time")
    df = df.dropna(subset=["Close"])
    df = df[~df.index.duplicated(keep="last")]
    return df.sort_index()


def drop_incomplete(df: pd.DataFrame, now: pd.Timestamp) -> pd.DataFrame:
    """Drop candles that had not closed yet at ``now``.

    yfinance includes the candle currently forming. Saving it would freeze a
    half-finished price into the cache; it is re-downloaded complete next time.
    """
    return df[df.index + INTERVAL_DELTA <= now]


def merge_candles(old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """Combine cached and freshly downloaded candles.

    For a timestamp present in both, the NEW value wins (a provider can
    revise recent data). Result is sorted with unique timestamps.
    """
    if old.empty:
        return normalize(new)
    if new.empty:
        return normalize(old)
    combined = pd.concat([old, new])
    combined = combined[~combined.index.duplicated(keep="last")]
    return normalize(combined)


def cache_path(symbol: str, data_dir: Path = DATA_DIR) -> Path:
    base, quote = split_pair(symbol)  # validates the name before using it in a path
    return data_dir / f"{base}_{quote}_{INTERVAL}.csv"


def read_cache(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, index_col="time", parse_dates=["time"])
    return normalize(df)


def load_candles(
    symbol: str,
    refresh: bool = False,
    data_dir: Path = DATA_DIR,
    downloader: Downloader = download_yfinance,
    now: pd.Timestamp | None = None,
) -> pd.DataFrame:
    """Return cached candles for ``symbol``, downloading only when needed.

    Args:
        symbol: OANDA pair name, e.g. "EUR_USD".
        refresh: Download new candles and merge them into the cache. Without
            it, an existing cache is used as-is (same data every run).
        data_dir: Where cache files live.
        downloader: Function that fetches candles (injected so tests never
            touch the network).
        now: Current time, for dropping the still-forming candle. Defaults
            to the real clock.

    Raises:
        RuntimeError: if there is no cache and the download returned nothing.
    """
    path = cache_path(symbol, data_dir)
    cached = read_cache(path) if path.exists() else pd.DataFrame()

    if not cached.empty and not refresh:
        logger.info("%s: using %d cached candles from %s (%s to %s)", symbol, len(cached),
                    path, cached.index[0], cached.index[-1])
        return cached

    now = now if now is not None else pd.Timestamp.now(tz="UTC")
    fresh = downloader(symbol)
    if not fresh.empty:
        fresh = drop_incomplete(normalize(fresh), now)

    if cached.empty and fresh.empty:
        raise RuntimeError(f"No cached data for {symbol} and the download returned nothing")

    merged = merge_candles(cached, fresh)
    data_dir.mkdir(parents=True, exist_ok=True)
    merged.to_csv(path)
    logger.info("%s: cache now has %d candles (%d new) in %s",
                symbol, len(merged), len(merged) - len(cached), path)
    return merged
