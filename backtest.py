"""Backtester. Reads the same settings.py and strategy code as live.py.

Data loading (yfinance) is kept separate from the simulation (run_backtest)
so tests can feed synthetic candles without touching the network.
"""

from __future__ import annotations

import logging
from typing import Any

import pandas as pd

from settings import PAIR_CONFIG, TIME
from STRATS import strat
from symbols import quote_currency, split_pair, to_yfinance
from trading_hours import in_trading_window

logger = logging.getLogger(__name__)

# --- Backtest-only settings (not strategy settings: those live in settings.py) ---
INTERVAL = "5m"
FETCH_PERIOD = "60d"
INITIAL_BALANCE = 100.0
SLIPPAGE = 0.001  # TODO: replace with a spread + slippage model measured from live fills
COMMISSION_RATE = 0.000035


def get_data(symbol: str) -> pd.DataFrame:
    """Download 5-minute candles for an OANDA-named symbol from yfinance.

    Returns a DataFrame with a UTC DatetimeIndex and a 'Close' column.
    """
    import yfinance as yf  # imported here so tests don't need it

    df = yf.download(to_yfinance(symbol), period=FETCH_PERIOD, interval=INTERVAL)
    df = df.dropna()
    df.columns = df.columns.get_level_values(0)
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    return df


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


def run_backtest(
    data: dict[str, pd.DataFrame],
    initial_balance: float = INITIAL_BALANCE,
) -> tuple[list[dict[str, Any]], float]:
    """Simulate the strategy over historical candles.

    Args:
        data: OANDA symbol -> DataFrame with a tz-aware index and a 'Close'
            column. Every symbol must exist in settings.PAIR_CONFIG.
        initial_balance: Starting account balance in USD.

    Returns:
        (trades, final_balance)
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

    symbol_state = {
        sym: {"in_position": False, "position_type": None, "entry_price": None}
        for sym in data
    }

    for idx, row in combined.iterrows():
        if not in_trading_window(idx, TIME["START"], TIME["END"]):
            continue

        symbol = row["Symbol"]
        state = symbol_state[symbol]
        cfg = PAIR_CONFIG[symbol]
        close_price = row["Close"]

        # TODO(issue 5): this re-filters the whole DataFrame every row -> O(n^2).
        symbol_df = combined[combined["Symbol"] == symbol]
        try:
            i = symbol_df.index.get_loc(idx)
        except KeyError:
            continue

        # ENTRY
        if not state["in_position"]:
            signal = strat.generate_entry_signal(symbol_df, index=i, symbol=symbol)
            if signal == "BUY":
                state.update({"in_position": True, "position_type": "long", "entry_price": close_price})
                trades.append({"Date": idx, "Type": "Buy", "Price": close_price, "Symbol": symbol})
            elif signal == "SELL":
                state.update({"in_position": True, "position_type": "short", "entry_price": close_price})
                trades.append({"Date": idx, "Type": "Short Sell", "Price": close_price, "Symbol": symbol})
            continue

        # EXIT
        entry_price = state["entry_price"]
        position_type = state["position_type"]
        if position_type == "long":
            stop_loss = entry_price * (1 - cfg["sl_pct"])
            take_profit = entry_price * (1 + cfg["tp_pct"])
        else:
            stop_loss = entry_price * (1 + cfg["sl_pct"])
            take_profit = entry_price * (1 - cfg["tp_pct"])

        exit_trade, reason = strat.generate_exit_signal(
            symbol_df, index=i, position_type=position_type, symbol=symbol
        )
        if not exit_trade:
            if position_type == "long" and close_price <= stop_loss:
                exit_trade, reason = True, "Stop Loss"
            elif position_type == "long" and close_price >= take_profit:
                exit_trade, reason = True, "Take Profit"
            elif position_type == "short" and close_price >= stop_loss:
                exit_trade, reason = True, "Stop Loss"
            elif position_type == "short" and close_price <= take_profit:
                exit_trade, reason = True, "Take Profit"

        if not exit_trade:
            continue

        if position_type == "long":
            exit_price = close_price - SLIPPAGE
            profit = (exit_price - entry_price) * cfg["position_size"]
        else:
            exit_price = close_price + SLIPPAGE
            profit = (entry_price - exit_price) * cfg["position_size"]

        profit = profit_in_usd(profit, symbol, exit_price)
        profit -= max(COMMISSION_RATE * cfg["position_size"] * close_price, 0.01)
        balance += profit

        trades.append({
            "Date": idx,
            "Type": "Sell" if position_type == "long" else "Buy to Cover",
            "Price": close_price,
            "Profit": profit,
            "Balance": balance,
            "Reason": reason,
            "Symbol": symbol,
        })
        logger.info("%s exit %s %s: profit %.2f, balance %.2f (%s)",
                    idx, symbol, position_type, profit, balance, reason)
        state.update({"in_position": False, "position_type": None, "entry_price": None})

    return trades, balance


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    data = {symbol: get_data(symbol) for symbol in PAIR_CONFIG}
    trades, balance = run_backtest(data)

    if not trades:
        logger.warning("No trades executed.")
        return
    result_df = pd.DataFrame(trades)
    result_df["Date"] = result_df["Date"].dt.tz_localize(None)
    result_df.to_excel("backtest_results.xlsx", index=False)
    logger.info("Final balance: $%.2f over %d trade records", balance, len(trades))


if __name__ == "__main__":
    main()
