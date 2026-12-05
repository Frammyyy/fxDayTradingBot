"""Non-secret bot settings: trading hours and per-symbol strategy parameters.

This file is committed. Credentials live in .env (see config.py).
"""

from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------
# TRADING SCHEDULE
# ---------------------------------------------------------------
# Hours the bot may trade (US/Eastern, 24h "HH:MM").
# FX trades ~24/5; the window below is for testing. A narrower window
# such as 09:30-16:00 is a strategy choice, not a market constraint.
TIME: dict[str, str] = {
    "START": "00:00",
    "END": "23:59",
}

# ---------------------------------------------------------------
# PER-SYMBOL STRATEGY SETTINGS
# ---------------------------------------------------------------
# One entry per symbol, keyed by OANDA instrument name.
PAIR_CONFIG: dict[str, dict[str, Any]] = {
    "EUR_USD": {
        # -- RSI settings (rsi_strat.py) --
        "rsi_period": 14,  # lookback window for RSI
        "rsi_up": 55,  # overbought threshold -> SELL signal
        "rsi_down": 45,  # oversold threshold -> BUY signal
        # -- EMA settings (ema_strat.py) --
        "ema_short": 12,  # fast EMA period
        "ema_long": 26,  # slow EMA period
        # -- Order sizing / risk --
        "position_size": 1000,  # units per trade
        "sl_pct": 0.01,  # stop-loss as a fraction of entry (1%)
        "tp_pct": 0.02,  # take-profit as a fraction of entry (2%)
        # -- Data fetching --
        "lookback": 100,  # number of candles to pull
        "granularity": "M5",  # candle size, e.g. M1, M5, M15, H1
        # -- Trailing take-profit (dynamic_tp_sl.py) --
        # Keep disabled until the locked_profit_pct=0 bug is fixed.
        "trail_tp_enabled": False,
        "trail_tp_start": 0.01,  # profit that triggers first lock-in (1%)
        "trail_tp_step": 0.005,  # how much the next target increases by
        "trail_tp_decay": 0.5,  # shrinks the step each time a target is hit
    },
}
