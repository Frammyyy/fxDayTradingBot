"""Tests for research.metrics.compute_metrics with hand-computed answers."""

import math

import pytest

from backtest import BacktestResult
from research.metrics import compute_metrics
from STRATS.engine import Position


def result(profits, open_positions=0):
    trades = []
    for p in profits:
        trades.append({"Type": "Buy"})
        trades.append({"Type": "Sell", "Profit": p})
    opens = {f"P{i}": Position("long", 1.0) for i in range(open_positions)}
    return BacktestResult(trades, 100 + sum(profits), opens)


def test_known_example():
    # Equity: 100 -> 105 -> 103 -> 106 -> 105. Worst fall: 105 -> 103.
    m = compute_metrics(result([5, -2, 3, -1]), 100, per_trade_penalty=0.10, win_fee_rate=0.10)
    assert m.n_trades == 4
    assert m.net_profit == pytest.approx(5)
    assert m.win_rate == pytest.approx(0.5)
    assert m.profit_factor == pytest.approx(8 / 3)
    assert m.expectancy == pytest.approx(1.25)
    assert m.max_drawdown == pytest.approx(2)
    assert m.max_drawdown_pct == pytest.approx(2 / 105)
    # 5 - 0.10 * 4 - 0.10 * (5 + 3)
    assert m.score == pytest.approx(3.8)


def test_fee_is_never_applied_to_losses():
    m = compute_metrics(result([-10, -10]), 100, per_trade_penalty=0, win_fee_rate=0.10)
    assert m.score == pytest.approx(-20)  # not -18


def test_more_trades_cost_more_at_equal_profit():
    few = compute_metrics(result([4, 4]), 100, 0.10, 0.10)
    many = compute_metrics(result([1] * 8), 100, 0.10, 0.10)
    assert few.net_profit == many.net_profit
    assert few.score > many.score


def test_no_trades():
    m = compute_metrics(result([]), 100, 0.10, 0.10)
    assert m.n_trades == 0 and m.score == 0 and m.max_drawdown == 0
    assert math.isnan(m.win_rate) and math.isnan(m.profit_factor) and math.isnan(m.expectancy)


def test_profit_factor_with_no_losses_is_infinite():
    assert compute_metrics(result([1, 2]), 100, 0, 0).profit_factor == math.inf


def test_drawdown_from_the_start():
    # Losing from the first trade: peak is the starting balance.
    m = compute_metrics(result([-3, -2, 1]), 100, 0, 0)
    assert m.max_drawdown == pytest.approx(5)
    assert m.max_drawdown_pct == pytest.approx(0.05)


def test_entries_without_exit_are_not_trades():
    r = BacktestResult([{"Type": "Buy"}], 100, {"EUR_USD": Position("long", 1.0)})
    m = compute_metrics(r, 100, 0.10, 0.10)
    assert m.n_trades == 0 and m.open_positions == 1
