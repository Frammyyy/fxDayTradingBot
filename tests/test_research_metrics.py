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


# --- exit types and per-trade rows -------------------------------------------------

from research.metrics import exit_breakdown, exit_type, trade_rows  # noqa: E402


@pytest.mark.parametrize(("reason", "expected"), [
    ("RSI Reversal", "signal"),
    ("Stop Loss", "stop_loss"),
    ("Take Profit", "take_profit"),
    ("Trailing TP hit (locked 2.50%)", "ladder"),
])
def test_exit_type(reason, expected):
    assert exit_type(reason) == expected


def round_trips(*legs):
    """legs: (symbol, side, entry, exit, profit, reason), in time order."""
    trades = []
    for n, (sym, side, entry, exit_, profit, reason) in enumerate(legs):
        trades.append({"Date": n * 2, "Symbol": sym, "Type": "Buy" if side == "long" else "Short Sell",
                       "Price": entry, "Fill": entry + 0.0001, "Reason": "x"})
        trades.append({"Date": n * 2 + 1, "Symbol": sym, "Type": "Sell" if side == "long" else "Buy to Cover",
                       "Price": exit_, "Fill": exit_ - 0.0001, "Profit": profit, "Reason": reason})
    return BacktestResult(trades, 0)


def test_exit_breakdown_counts_and_sums_per_type():
    r = round_trips(("EUR_USD", "long", 1.0, 1.01, 9.0, "Trailing TP hit (locked 1.00%)"),
                    ("EUR_USD", "short", 1.0, 1.01, -11.0, "Stop Loss"),
                    ("EUR_USD", "long", 1.0, 1.002, 1.5, "RSI Reversal"),
                    ("EUR_USD", "long", 1.0, 1.003, 2.5, "RSI Reversal"))
    b = exit_breakdown(r)
    assert (b["ladder_n"], b["ladder_pnl"]) == (1, 9.0)
    assert (b["stop_loss_n"], b["stop_loss_pnl"]) == (1, -11.0)
    assert (b["signal_n"], b["signal_pnl"]) == (2, 4.0)
    assert (b["take_profit_n"], b["take_profit_pnl"]) == (0, 0.0)  # always present


def test_exit_breakdown_of_no_trades_is_all_zero():
    b = exit_breakdown(BacktestResult([], 100))
    assert set(b.values()) == {0}
    assert len(b) == 8


def test_trade_rows_pair_entries_with_exits():
    r = round_trips(("EUR_USD", "long", 1.0, 1.01, 9.0, "Take Profit"),
                    ("GBP_USD", "short", 1.3, 1.29, 9.5, "RSI Reversal"))
    rows = trade_rows(r)
    assert [(x["symbol"], x["side"], x["entry_price"], x["exit_price"], x["profit"], x["exit_type"])
            for x in rows] == [("EUR_USD", "long", 1.0, 1.01, 9.0, "Take Profit"),
                               ("GBP_USD", "short", 1.3, 1.29, 9.5, "Signal exit")]
    assert rows[0]["entry_fill"] == pytest.approx(1.0001)


def test_trade_rows_skip_positions_still_open():
    r = round_trips(("EUR_USD", "long", 1.0, 1.01, 9.0, "Take Profit"))
    r.trades.append({"Date": 9, "Symbol": "EUR_USD", "Type": "Buy", "Price": 1.02, "Reason": "x"})
    assert len(trade_rows(r)) == 1
