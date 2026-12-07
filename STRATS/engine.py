"""Shared trading engine: every trading decision for live AND backtest.

live.py and backtest.py are thin drivers around ``on_bar``. They fetch
candles and carry out decisions (real orders vs simulated fills), but never
decide anything themselves. That way a backtest measures exactly the logic
that runs live.

Decision order for an open position (the same for both drivers):
    1. Strategy exit signal (e.g. RSI reversal)
    2. Trailing take-profit ladder, if enabled for the pair
    3. Stop-loss, plus fixed take-profit when trailing is off
"""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable
from typing import Any, Literal

import pandas as pd

from STRATS import dynamic_tp_sl, strat
from STRATS.dynamic_tp_sl import Side, TrailingState

Action = Literal["BUY", "SELL", "EXIT", "HOLD"]


@dataclass
class Position:
    """An open position as the engine sees it.

    Attributes:
        side: "long" or "short".
        entry_price: Price used for P&L, stop and ladder calculations.
        trailing: Ladder state, created on the first bar it is needed.
    """

    side: Side
    entry_price: float
    trailing: TrailingState | None = None


@dataclass(frozen=True)
class Decision:
    """What the engine wants the driver to do on this bar."""

    action: Action
    reason: str = ""


def new_position(side: Side, entry_price: float, config: dict[str, Any]) -> Position:
    """Open a fresh position, with a fresh ladder if the pair uses one."""
    trailing = (
        dynamic_tp_sl.initialize_trailing_state(config)
        if config.get("trail_tp_enabled")
        else None
    )
    return Position(side=side, entry_price=entry_price, trailing=trailing)


EntrySignalFn = Callable[[pd.DataFrame, int, str, dict[str, Any]], str]


def on_bar(
    df: pd.DataFrame,
    index: int,
    symbol: str,
    config: dict[str, Any],
    position: Position | None,
    entry_signal_fn: EntrySignalFn | None = None,
) -> Decision:
    """Decide what to do at row ``index`` of ``df``.

    Args:
        df: Candles with a 'Close' column and indicator columns already
            calculated (see strat.calculate_indicators).
        index: Row to evaluate. Only rows up to and including ``index`` may
            influence the decision (no look-ahead).
        symbol: OANDA pair name, e.g. "EUR_USD".
        config: The pair's settings (settings.PAIR_CONFIG[symbol]).
        position: The open position, or None if flat. Its ladder state is
            updated in place.

    ``entry_signal_fn`` replaces the strategy's entry signal (research only,
    e.g. random entries as a baseline). Exits are never replaced.

    A pair with ``enabled`` False gets no new entries, but an open position
    on it is still managed by the exit rules. Missing ``enabled`` counts as
    True.

    Returns:
        BUY / SELL (open long / short), EXIT (close the position) or HOLD.
    """
    if position is None:
        # A disabled pair opens no new trades. (An already-open position on
        # it falls through below and is still managed until it exits.)
        if not config.get("enabled", True):
            return Decision("HOLD", "Pair disabled")
        entry_fn = entry_signal_fn or strat.generate_entry_signal
        signal = entry_fn(df, index, symbol, config)
        if signal == "BUY":
            return Decision("BUY", "Long Entry Signal")
        if signal == "SELL":
            return Decision("SELL", "Short Entry Signal")
        return Decision("HOLD")

    close_price = float(df["Close"].iloc[index])

    # 1. Strategy exit signal
    exit_now, reason = strat.generate_exit_signal(df, index, position.side, symbol, config)

    # 2. Trailing take-profit ladder
    if not exit_now and config.get("trail_tp_enabled"):
        if position.trailing is None:
            position.trailing = dynamic_tp_sl.initialize_trailing_state(config)
        exit_now, reason = dynamic_tp_sl.update_trailing_tp(
            position.trailing, close_price, position.entry_price, position.side
        )

    # 3. Stop-loss always; fixed take-profit only when trailing is off
    if not exit_now:
        exit_now, reason = dynamic_tp_sl.fixed_exit(
            close_price, position.entry_price, position.side, config
        )

    return Decision("EXIT", reason) if exit_now else Decision("HOLD")
