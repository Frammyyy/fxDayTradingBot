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

import numpy as np
import pandas as pd

from settings import PAIR_CONFIG, TIME, enabled_pairs
from STRATS import engine, strat
from STRATS.engine import EntrySignalFn, Position
from market_data import load_candles
from symbols import pip_size, split_pair
from trading_hours import trading_window_mask

logger = logging.getLogger(__name__)

# --- Backtest-only settings (not strategy settings: those live in settings.py) ---
INITIAL_BALANCE = 100.0
COMMISSION_RATE = 0.000035  # once per round trip; small next to the spread for OANDA


def fill_price(close_price: float, side: str, opening: bool, symbol: str,
               cfg: dict[str, Any]) -> float:
    """Simulated fill: the candle close moved against us by half the spread
    plus slippage (both in pips, from the pair's settings).

    Buying (opening a long, closing a short) fills higher; selling fills lower.
    """
    cost = (cfg.get("spread_pips", 0) / 2 + cfg.get("slippage_pips", 0)) * pip_size(symbol)
    buying = (side == "long") == opening
    return close_price + cost if buying else close_price - cost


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
    configs: dict[str, dict[str, Any]] | None = None,
    start_trading_at: pd.Timestamp | None = None,
    entry_signal_fn: EntrySignalFn | None = None,
) -> BacktestResult:
    """Simulate the strategy over historical candles.

    Every decision comes from STRATS.engine.on_bar, the same function live.py
    uses. This driver only simulates fills, costs and the balance.

    Args:
        data: OANDA symbol -> DataFrame with a tz-aware index and a 'Close'
            column. Every symbol must exist in settings.PAIR_CONFIG.
        initial_balance: Starting account balance in USD.
        configs: Per-pair settings to use instead of settings.PAIR_CONFIG
            (the parameter sweep passes candidate values here).
        start_trading_at: Candles before this time only warm up the
            indicators; no trades are made on them. Used for out-of-sample
            runs, so the indicators are not "cold" at the split point.
        entry_signal_fn: Replace the strategy's entry signal (e.g. random
            entries for a baseline). Exits always use the real rules.
    """
    configs = PAIR_CONFIG if configs is None else configs
    unknown = set(data) - set(configs)
    if unknown:
        raise KeyError(f"Symbols not in settings.PAIR_CONFIG: {sorted(unknown)}")

    # Each pair is simulated on its own candles. Positions never interact
    # across pairs, so this gives the same trades as walking all pairs'
    # candles interleaved, without re-filtering the data on every candle.
    events: list[dict[str, Any]] = []
    still_open: dict[str, Position] = {}
    for symbol, df in data.items():
        symbol_events, open_position = _simulate_symbol(
            symbol, df, configs[symbol], start_trading_at, entry_signal_fn
        )
        events.extend(symbol_events)
        if open_position is not None:
            still_open[symbol] = open_position

    # Merge all pairs in time order (ties: order of `data`), then apply the
    # shared balance. Python's sort is stable, so the order is deterministic.
    symbol_order = {sym: n for n, sym in enumerate(data)}
    events.sort(key=lambda e: (e["Date"], symbol_order[e["Symbol"]]))

    balance = initial_balance
    for event in events:
        if "Profit" in event:
            balance += event["Profit"]
            event["Balance"] = balance
            logger.info("%s exit %s: profit %.2f, balance %.2f (%s)",
                        event["Date"], event["Symbol"], event["Profit"], balance, event["Reason"])

    for sym, pos in still_open.items():
        logger.warning("%s %s position still open at end of data (entry %s); "
                       "not included in final balance", sym, pos.side, pos.entry_price)
    return BacktestResult(events, balance, still_open)


def _simulate_symbol(
    symbol: str,
    raw: pd.DataFrame,
    cfg: dict[str, Any],
    start_trading_at: pd.Timestamp | None = None,
    entry_signal_fn: EntrySignalFn | None = None,
) -> tuple[list[dict[str, Any]], Position | None]:
    """Walk one pair's candles once, in order: O(n) for n candles.

    Returns the pair's entry and exit events (exits carry Profit but not yet
    Balance) and the position still open at the end, if any.
    """
    df = strat.calculate_indicators(raw.copy(), symbol, cfg)
    tradable = trading_window_mask(df.index, TIME["START"], TIME["END"])
    if start_trading_at is not None:
        tradable &= np.asarray(df.index >= start_trading_at)
    closes = df["Close"].to_numpy(dtype=float)
    times = df.index

    events: list[dict[str, Any]] = []
    position: Position | None = None
    entry_fill: float | None = None

    for i in range(len(df)):
        if not tradable[i]:
            continue
        close_price = float(closes[i])
        decision = engine.on_bar(df, i, symbol, cfg, position, entry_signal_fn)

        if decision.action in ("BUY", "SELL"):
            side = "long" if decision.action == "BUY" else "short"
            # Decisions (stops, ladder) use the candle close, exactly like
            # live; costs only affect the simulated fills used for P&L.
            position = engine.new_position(side, close_price, cfg)
            entry_fill = fill_price(close_price, side, True, symbol, cfg)
            events.append({
                "Date": times[i],
                "Type": "Buy" if side == "long" else "Short Sell",
                "Price": close_price,
                "Fill": entry_fill,
                "Reason": decision.reason,
                "Symbol": symbol,
            })

        elif decision.action == "EXIT":
            assert position is not None and entry_fill is not None
            exit_fill = fill_price(close_price, position.side, False, symbol, cfg)
            events.append({
                "Date": times[i],
                "Type": "Sell" if position.side == "long" else "Buy to Cover",
                "Price": close_price,
                "Fill": exit_fill,
                "Profit": trade_profit(position.side, entry_fill, exit_fill, symbol, cfg),
                "Reason": decision.reason,
                "Symbol": symbol,
            })
            position, entry_fill = None, None

    return events, position


def trade_profit(side: str, entry_fill: float, exit_fill: float, symbol: str,
                 cfg: dict[str, Any]) -> float:
    """Net USD profit of a round trip between two fill prices, after commission."""
    move = exit_fill - entry_fill if side == "long" else entry_fill - exit_fill
    profit = profit_in_usd(move * cfg["position_size"], symbol, exit_fill)
    return profit - max(COMMISSION_RATE * cfg["position_size"] * exit_fill, 0.01)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Backtest the strategy in settings.py")
    parser.add_argument("--refresh", action="store_true",
                        help="download new candles and merge them into the cache")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # Cache every pair in settings (builds history for pairs you may enable
    # later), but simulate only enabled pairs.
    cached = {symbol: load_candles(symbol, refresh=args.refresh) for symbol in PAIR_CONFIG}
    active = enabled_pairs()
    if not active:
        logger.warning("No pairs enabled in settings.py; nothing to backtest.")
        return
    logger.info("Backtesting enabled pairs: %s", ", ".join(active))
    result = run_backtest({symbol: cached[symbol] for symbol in active})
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
