"""Trading-hours check shared by live.py and backtest.py.

Both drivers must agree on when the bot is allowed to trade, otherwise the
backtest measures a different strategy from the one that runs live.
"""

from __future__ import annotations

import datetime as dt

import pandas as pd
import pytz

EASTERN = pytz.timezone("US/Eastern")


def parse_hhmm(value: str) -> dt.time:
    """Parse a "HH:MM" string (24h) into a time. Raises ValueError if malformed."""
    return dt.datetime.strptime(value, "%H:%M").time()


def in_trading_window(ts: dt.datetime | pd.Timestamp, start: str, end: str) -> bool:
    """Return True if ``ts`` is a weekday and between ``start`` and ``end`` US/Eastern.

    Both ends are inclusive. ``ts`` must be timezone-aware; a naive timestamp
    is ambiguous (UTC? local?) so it is rejected rather than guessed.

    Args:
        ts: The moment to check, any timezone.
        start: Window start, "HH:MM" in US/Eastern.
        end: Window end, "HH:MM" in US/Eastern.
    """
    if ts.tzinfo is None:
        raise ValueError("in_trading_window needs a timezone-aware timestamp")
    local = ts.astimezone(EASTERN)
    if local.weekday() >= 5:  # Saturday=5, Sunday=6
        return False
    return parse_hhmm(start) <= local.time() <= parse_hhmm(end)
