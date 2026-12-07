"""The fast backtest must make exactly the same trades as the original slow one.

tests/reference_backtest.py is a frozen copy of the original O(n^2) loop.
Every scenario here runs both and compares trade by trade.
"""

import numpy as np
import pandas as pd
import pytest

import backtest
from settings import PAIR_CONFIG
from tests.reference_backtest import run_backtest_reference

BASE = {
    "rsi_period": 14, "rsi_up": 55, "rsi_down": 45,
    "ema_short": 12, "ema_long": 26,
    "position_size": 1000, "sl_pct": 0.01, "tp_pct": 0.02,
    "lookback": 100, "granularity": "M5",
    "trail_tp_enabled": False, "trail_tp_step": 0.005, "trail_tp_decay": 1.0,
}


@pytest.fixture
def three_pairs(monkeypatch):
    """EUR_USD, GBP_USD and USD_CAD with the same pinned settings."""
    for sym in ("EUR_USD", "GBP_USD", "USD_CAD"):
        monkeypatch.setitem(PAIR_CONFIG, sym, dict(BASE))
    return ["EUR_USD", "GBP_USD", "USD_CAD"]


def walk(seed, n=900, start="2026-12-01 13:00", price=1.10, vol=0.0015):
    rng = np.random.default_rng(seed)
    prices = price * np.exp(np.cumsum(rng.normal(0, vol, n)))
    idx = pd.date_range(start, periods=n, freq="5min", tz="UTC")
    return pd.DataFrame({"Close": prices}, index=idx)


def comparable(trades):
    """Trades as sortable tuples; floats rounded to ignore last-bit noise."""
    rows = []
    for t in trades:
        rows.append((
            t["Date"], t["Symbol"], t["Type"], round(t["Price"], 10), t["Reason"],
            round(t["Profit"], 8) if "Profit" in t else None,
        ))
    return sorted(rows)


def assert_same(fast, slow):
    assert comparable(fast.trades) == comparable(slow.trades)
    assert fast.final_balance == pytest.approx(slow.final_balance, abs=1e-8)
    assert {s: (p.side, p.entry_price) for s, p in fast.open_positions.items()} == \
           {s: (p.side, p.entry_price) for s, p in slow.open_positions.items()}


@pytest.mark.parametrize("seed", [1, 2, 3, 4])
@pytest.mark.parametrize("trailing", [False, True], ids=["fixed-tp", "ladder"])
def test_same_trades_three_pairs(three_pairs, monkeypatch, seed, trailing):
    for sym in three_pairs:
        monkeypatch.setitem(PAIR_CONFIG[sym], "trail_tp_enabled", trailing)
    data = {
        "EUR_USD": walk(seed),
        "GBP_USD": walk(seed + 100, price=1.27),
        "USD_CAD": walk(seed + 200, price=1.36),
    }
    fast, slow = backtest.run_backtest(data), run_backtest_reference(data)
    assert len(slow.trades) >= 10, "scenario too quiet to prove anything"
    assert_same(fast, slow)


def test_same_trades_across_a_weekend_and_with_gaps(three_pairs):
    # Starts Friday, runs through the weekend (no trading) into Monday, and
    # each pair is missing a different random 10% of candles.
    rng = np.random.default_rng(7)
    data = {}
    for n, sym in enumerate(three_pairs):
        df = walk(10 + n, n=1500, start="2026-12-04 10:00")
        data[sym] = df[rng.random(len(df)) > 0.10]
    fast, slow = backtest.run_backtest(data), run_backtest_reference(data)
    assert len(slow.trades) >= 10
    assert_same(fast, slow)


def test_same_trades_when_pairs_cover_different_periods(three_pairs):
    data = {
        "EUR_USD": walk(21, n=900, start="2026-12-01 13:00"),
        "GBP_USD": walk(22, n=300, start="2026-12-02 09:00"),
    }
    assert_same(backtest.run_backtest(data), run_backtest_reference(data))


def test_same_result_with_no_trades(three_pairs):
    flat = pd.DataFrame(
        {"Close": [1.1] * 200},
        index=pd.date_range("2026-12-02 10:00", periods=200, freq="5min", tz="UTC"),
    )
    assert_same(backtest.run_backtest({"EUR_USD": flat}), run_backtest_reference({"EUR_USD": flat}))


def test_balance_is_running_total_in_time_order(three_pairs):
    data = {"EUR_USD": walk(1), "GBP_USD": walk(101, price=1.27)}
    result = backtest.run_backtest(data)
    exits = [t for t in result.trades if "Profit" in t]
    dates = [t["Date"] for t in result.trades]
    assert dates == sorted(dates)
    running = backtest.INITIAL_BALANCE
    for t in exits:
        running += t["Profit"]
        assert t["Balance"] == pytest.approx(running)
    assert result.final_balance == pytest.approx(running)
