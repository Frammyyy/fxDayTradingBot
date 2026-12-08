"""Performance metrics for one backtest result."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

import numpy as np

from backtest import BacktestResult


@dataclass(frozen=True)
class Metrics:
    """Summary of a backtest's closed trades.

    Attributes:
        n_trades: Closed trades (entries without an exit are not counted).
        net_profit: Sum of closed trades' profit (USD, after backtest costs).
        score: net_profit - per-trade penalty - fee on winning trades.
        win_rate: Share of closed trades with profit > 0 (nan if no trades).
        profit_factor: Gross wins / gross losses (inf if no losses, nan if no trades).
        expectancy: Average profit per closed trade (nan if no trades).
        max_drawdown: Largest peak-to-trough fall of the closed-trade equity (USD).
        max_drawdown_pct: The same as a share of the peak.
        open_positions: Positions still open when the data ended.
    """

    n_trades: int
    net_profit: float
    score: float
    win_rate: float
    profit_factor: float
    expectancy: float
    max_drawdown: float
    max_drawdown_pct: float
    open_positions: int

    def as_dict(self) -> dict[str, float]:
        return asdict(self)


def compute_metrics(
    result: BacktestResult,
    initial_balance: float,
    per_trade_penalty: float,
    win_fee_rate: float,
) -> Metrics:
    """Compute Metrics from a BacktestResult."""
    profits = np.array([t["Profit"] for t in result.trades if "Profit" in t], dtype=float)
    n = len(profits)
    wins = profits[profits > 0]
    losses = profits[profits < 0]
    net = float(profits.sum())
    score = net - per_trade_penalty * n - win_fee_rate * float(wins.sum())

    if n == 0:
        win_rate = profit_factor = expectancy = math.nan
    else:
        win_rate = len(wins) / n
        gross_loss = -float(losses.sum())
        if gross_loss > 0:
            profit_factor = float(wins.sum()) / gross_loss
        else:
            profit_factor = math.inf if len(wins) else math.nan
        expectancy = net / n

    equity = initial_balance + np.concatenate([[0.0], np.cumsum(profits)])
    peaks = np.maximum.accumulate(equity)
    drawdowns = peaks - equity
    worst = int(np.argmax(drawdowns))
    max_dd = float(drawdowns[worst])
    max_dd_pct = max_dd / float(peaks[worst]) if peaks[worst] > 0 else math.nan

    return Metrics(
        n_trades=n,
        net_profit=net,
        score=score,
        win_rate=win_rate,
        profit_factor=profit_factor,
        expectancy=expectancy,
        max_drawdown=max_dd,
        max_drawdown_pct=max_dd_pct,
        open_positions=len(result.open_positions),
    )


# --- exit types and per-trade rows -------------------------------------------------

# Short keys used in column names, and the label shown in reports.
EXIT_TYPES: dict[str, str] = {
    "signal": "Signal exit",
    "stop_loss": "Stop Loss",
    "take_profit": "Take Profit",
    "ladder": "Ladder",
}


def exit_type(reason: str) -> str:
    """Classify an exit reason from the engine into one of EXIT_TYPES' keys.

    "Trailing TP hit (locked 2.50%)" -> "ladder"; "Stop Loss" -> "stop_loss";
    "Take Profit" -> "take_profit"; anything else is the strategy's own exit
    signal (currently "RSI Reversal").
    """
    if reason.startswith("Trailing TP"):
        return "ladder"
    if reason == "Stop Loss":
        return "stop_loss"
    if reason == "Take Profit":
        return "take_profit"
    return "signal"


def exit_breakdown(result: BacktestResult) -> dict[str, float]:
    """Count and P&L of closed trades per exit type.

    Returns flat keys, e.g. {"signal_n": 12, "signal_pnl": -3.1, "ladder_n": 0, ...}.
    Every type is always present, so a zero means "never happened".
    """
    out: dict[str, float] = {}
    for key in EXIT_TYPES:
        out[f"{key}_n"] = 0
        out[f"{key}_pnl"] = 0.0
    for t in result.trades:
        if "Profit" in t:
            key = exit_type(t["Reason"])
            out[f"{key}_n"] += 1
            out[f"{key}_pnl"] += float(t["Profit"])
    return out


def trade_rows(result: BacktestResult) -> list[dict]:
    """One row per closed trade: entry and exit side by side.

    Pairs each pair's exits with its preceding entry (a pair holds at most
    one position at a time). Entries still open at the end are not included.
    """
    open_entries: dict[str, dict] = {}
    rows = []
    for t in result.trades:
        symbol = t["Symbol"]
        if "Profit" not in t:
            open_entries[symbol] = t
            continue
        entry = open_entries.pop(symbol, None)
        if entry is None:  # cannot happen in a backtest; skip defensively
            continue
        rows.append({
            "symbol": symbol,
            "side": "long" if entry["Type"] == "Buy" else "short",
            "entry_time": entry["Date"],
            "exit_time": t["Date"],
            "entry_price": entry["Price"],
            "exit_price": t["Price"],
            "entry_fill": entry.get("Fill", entry["Price"]),
            "exit_fill": t.get("Fill", t["Price"]),
            "profit": float(t["Profit"]),
            "exit_type": EXIT_TYPES[exit_type(t["Reason"])],
            "reason": t["Reason"],
        })
    return rows
