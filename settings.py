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
# DEFAULT STRATEGY SETTINGS
# ---------------------------------------------------------------
# Every pair starts from these values. Override a value per pair below only
# with evidence (e.g. a sweep result that held up out-of-sample): per-pair
# tuning on little data is the fastest way to overfit.
DEFAULT_STRATEGY: dict[str, Any] = {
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
    "tp_pct": 0.02,  # FIXED take-profit, used when the ladder is off (2%)
    # -- Backtest trading costs (live pays the real ones) --
    # Placeholders until measured from real OANDA fills. Charged on entry AND
    # exit: each fill is half the spread plus the slippage worse than the
    # candle close, so a round trip costs spread + 2 x slippage pips.
    "spread_pips": 1.5,
    "slippage_pips": 0.5,
    # -- Data fetching --
    "lookback": 100,  # number of candles to pull
    "granularity": "M5",  # candle size, e.g. M1, M5, M15, H1
    # -- Trailing take-profit ladder (dynamic_tp_sl.py) --
    # On:  no fixed take-profit. Reaching trail_tp_start locks it as the new
    #      stop; each further trail_tp_step of profit moves the stop up again.
    # Off: fixed take-profit at tp_pct. The stop-loss (sl_pct) applies either way.
    # Intended for lower-volatility pairs (hypothesis: verify in backtest).
    "trail_tp_enabled": False,
    "trail_tp_start": 0.002,  # first rung (0.2%), used only when the ladder is on
    "trail_tp_step": 0.001,  # distance between rungs (0.1%)
    "trail_tp_decay": 1.0,  # step multiplier per rung; < 1 caps total profit
}


def _pair(enabled: bool, **overrides: Any) -> dict[str, Any]:
    """A pair's settings: a fresh COPY of the defaults plus overrides.

    Each pair gets its own dict, so changing one pair never changes another.
    """
    return {**DEFAULT_STRATEGY, "enabled": enabled, **overrides}


# ---------------------------------------------------------------
# PAIRS
# ---------------------------------------------------------------
# enabled=True:  the bot may open new trades on this pair.
# enabled=False: no NEW trades. A position that is already open keeps being
#                managed (stop-loss / take-profit / ladder) until it exits.
# Candles are cached for every pair listed here, enabled or not, so history
# builds up for pairs you may trade later (python backtest.py --refresh).
PAIR_CONFIG: dict[str, dict[str, Any]] = {
    "EUR_USD": _pair(enabled=True),
    "GBP_USD": _pair(enabled=False),
    "USD_CAD": _pair(enabled=False),
}


def enabled_pairs() -> list[str]:
    """Pairs the bot may open new trades on, in settings order."""
    return [symbol for symbol, cfg in PAIR_CONFIG.items() if cfg.get("enabled", False)]
