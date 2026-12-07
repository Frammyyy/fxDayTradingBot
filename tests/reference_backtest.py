"""Frozen copy of the ORIGINAL (slow, O(n^2)) backtest loop, from v0.1.1.

Used only by tests/test_backtest_speed.py to prove the fast version makes
exactly the same trades. Do not "improve" this file: its value is that it
does not change.
"""

from __future__ import annotations

import logging
from typing import Any

import pandas as pd

from backtest import INITIAL_BALANCE, BacktestResult, profit_in_usd

# The v0.1.1 cost model, frozen here (backtest.py moved to spread/slippage
# fills in v0.2.1). Only this file's DECISIONS are compared with backtest.py.
SLIPPAGE = 0.001
COMMISSION_RATE = 0.000035
from settings import PAIR_CONFIG, TIME
from STRATS import engine, strat
from STRATS.engine import Position
from trading_hours import in_trading_window

logger = logging.getLogger(__name__)


def run_backtest_reference(
    data: dict[str, pd.DataFrame],
    initial_balance: float = INITIAL_BALANCE,
) -> BacktestResult:
    """Simulate the strategy over historical candles.

    Every decision comes from STRATS.engine.on_bar, the same function live.py
    uses. This driver only simulates fills, costs and the balance.

    Args:
        data: OANDA symbol -> DataFrame with a tz-aware index and a 'Close'
            column. Every symbol must exist in settings.PAIR_CONFIG.
        initial_balance: Starting account balance in USD.
    """
    unknown = set(data) - set(PAIR_CONFIG)
    if unknown:
        raise KeyError(f"Symbols not in settings.PAIR_CONFIG: {sorted(unknown)}")

    balance = initial_balance
    trades: list[dict[str, Any]] = []

    frames = []
    for symbol, df in data.items():
        df = strat.calculate_indicators(df.copy(), symbol)
        df["Symbol"] = symbol
        frames.append(df)
    combined = pd.concat(frames).sort_index()

    positions: dict[str, Position | None] = {sym: None for sym in data}

    for idx, row in combined.iterrows():
        if not in_trading_window(idx, TIME["START"], TIME["END"]):
            continue

        symbol = row["Symbol"]
        cfg = PAIR_CONFIG[symbol]
        close_price = float(row["Close"])

        # TODO(issue 5): this re-filters the whole DataFrame every row -> O(n^2).
        symbol_df = combined[combined["Symbol"] == symbol]
        try:
            i = symbol_df.index.get_loc(idx)
        except KeyError:
            continue

        position = positions[symbol]
        decision = engine.on_bar(symbol_df, i, symbol, cfg, position)

        if decision.action in ("BUY", "SELL"):
            side = "long" if decision.action == "BUY" else "short"
            positions[symbol] = engine.new_position(side, close_price, cfg)
            trades.append({
                "Date": idx,
                "Type": "Buy" if side == "long" else "Short Sell",
                "Price": close_price,
                "Reason": decision.reason,
                "Symbol": symbol,
            })
            continue

        if decision.action != "EXIT":
            continue

        assert position is not None
        if position.side == "long":
            exit_price = close_price - SLIPPAGE
            profit = (exit_price - position.entry_price) * cfg["position_size"]
        else:
            exit_price = close_price + SLIPPAGE
            profit = (position.entry_price - exit_price) * cfg["position_size"]

        profit = profit_in_usd(profit, symbol, exit_price)
        profit -= max(COMMISSION_RATE * cfg["position_size"] * close_price, 0.01)
        balance += profit

        trades.append({
            "Date": idx,
            "Type": "Sell" if position.side == "long" else "Buy to Cover",
            "Price": close_price,
            "Profit": profit,
            "Balance": balance,
            "Reason": decision.reason,
            "Symbol": symbol,
        })
        logger.info("%s exit %s %s: profit %.2f, balance %.2f (%s)",
                    idx, symbol, position.side, profit, balance, decision.reason)
        positions[symbol] = None

    still_open = {sym: pos for sym, pos in positions.items() if pos is not None}
    for sym, pos in still_open.items():
        logger.warning("%s %s position still open at end of data (entry %s); "
                       "not included in final balance", sym, pos.side, pos.entry_price)
    return BacktestResult(trades, balance, still_open)
