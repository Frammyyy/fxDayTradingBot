"""Backtester. Every decision comes from STRATS/engine.py, same as live.py.

Candles come from the local cache in data/ (see market_data.py), so every run
uses the same data until you pass --refresh. The simulation (run_backtest) is
separate from data loading, so tests feed synthetic candles.

Usage:
    python backtest.py            # use cached candles (downloads on first run)
    python backtest.py --refresh  # download new candles and merge into the cache
"""

from __future__ import annotations

import argparse
import logging
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from settings import PAIR_CONFIG, TIME
from STRATS import engine, strat
from STRATS.engine import Position
from market_data import load_candles
from symbols import split_pair
from trading_hours import in_trading_window

logger = logging.getLogger(__name__)

# --- Backtest-only settings (not strategy settings: those live in settings.py) ---
INITIAL_BALANCE = 100.0
SLIPPAGE = 0.001  # TODO: replace with a spread + slippage model measured from live fills
COMMISSION_RATE = 0.000035


def profit_in_usd(profit_in_quote: float, symbol: str, exit_price: float) -> float:
    """Convert a P&L in the pair's quote currency to USD.

    Supported: XXX_USD (already USD) and USD_XXX (divide by the USD/XXX rate).
    Cross pairs like EUR_GBP need a third rate, so they raise instead of
    silently returning a wrong number.
    """
    base, quote = split_pair(symbol)
    if quote == "USD":
        return profit_in_quote
    if base == "USD":
        return profit_in_quote / exit_price
    raise NotImplementedError(f"USD conversion for cross pair {symbol} is not supported")


@dataclass
class BacktestResult:
    """Output of run_backtest.

    Attributes:
        trades: One dict per entry and per exit, in time order.
        final_balance: Balance after all closed trades (USD).
        open_positions: Positions still open when the data ran out. Their
            P&L is NOT in final_balance; report them rather than hide them.
    """

    trades: list[dict[str, Any]]
    final_balance: float
    open_positions: dict[str, Position] = field(default_factory=dict)


def run_backtest(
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


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Backtest the strategy in settings.py")
    parser.add_argument("--refresh", action="store_true",
                        help="download new candles and merge them into the cache")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    data = {symbol: load_candles(symbol, refresh=args.refresh) for symbol in PAIR_CONFIG}
    result = run_backtest(data)
    trades, balance = result.trades, result.final_balance

    if not trades:
        logger.warning("No trades executed.")
        return
    result_df = pd.DataFrame(trades)
    result_df["Date"] = result_df["Date"].dt.tz_localize(None)
    result_df.to_excel("backtest_results.xlsx", index=False)
    logger.info("Final balance: $%.2f over %d trade records", balance, len(trades))


if __name__ == "__main__":
    main()
