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
