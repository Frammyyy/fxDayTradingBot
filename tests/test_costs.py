"""Tests for the backtest cost model: spread and slippage on both fills."""

import pandas as pd
import pytest

import backtest
from backtest import fill_price, trade_profit
from settings import PAIR_CONFIG
from STRATS import strat
from symbols import pip_size

CFG = {"spread_pips": 1.5, "slippage_pips": 0.5, "position_size": 1000}


def test_pip_size():
    assert pip_size("EUR_USD") == 0.0001
    assert pip_size("USD_CAD") == 0.0001
    assert pip_size("USD_JPY") == 0.01


@pytest.mark.parametrize(("side", "opening", "direction"), [
    ("long", True, +1),    # buy to open: pay up
    ("long", False, -1),   # sell to close: receive less
    ("short", True, -1),   # sell to open: receive less
    ("short", False, +1),  # buy to close: pay up
])
def test_every_fill_is_worse_than_the_close(side, opening, direction):
    # half of 1.5 pips + 0.5 pips = 1.25 pips = 0.000125
    fill = fill_price(1.1000, side, opening, "EUR_USD", CFG)
    assert fill == pytest.approx(1.1000 + direction * 0.000125)


@pytest.mark.parametrize("side", ["long", "short"])
def test_flat_round_trip_loses_spread_plus_twice_slippage(side):
    # Price doesn't move: the loss is 1.5 + 2 x 0.5 = 2.5 pips = $0.25 at
    # 1,000 units, plus the $0.04 commission.
    entry = fill_price(1.1000, side, True, "EUR_USD", CFG)
    exit_ = fill_price(1.1000, side, False, "EUR_USD", CFG)
    commission = max(backtest.COMMISSION_RATE * 1000 * exit_, 0.01)
    assert trade_profit(side, entry, exit_, "EUR_USD", CFG) == pytest.approx(-0.25 - commission)


def test_zero_costs_leave_only_the_price_move_and_commission():
    free = {**CFG, "spread_pips": 0, "slippage_pips": 0}
    entry = fill_price(1.1000, "long", True, "EUR_USD", free)
    exit_ = fill_price(1.1010, "long", False, "EUR_USD", free)
    commission = max(backtest.COMMISSION_RATE * 1000 * exit_, 0.01)
    assert trade_profit("long", entry, exit_, "EUR_USD", free) == pytest.approx(1.0 - commission)


def test_yen_pair_uses_yen_pips():
    assert fill_price(150.00, "long", True, "USD_JPY", CFG) == pytest.approx(150.0125)


def test_old_flat_10_pip_charge_is_gone():
    # v0.2.0 charged ~$1 per trade; a flat trade should now cost ~$0.29.
    entry = fill_price(1.1, "long", True, "EUR_USD", CFG)
    exit_ = fill_price(1.1, "long", False, "EUR_USD", CFG)
    assert -0.35 < trade_profit("long", entry, exit_, "EUR_USD", CFG) < -0.2


# --- inside the backtest -------------------------------------------------------------

def candles(prices):
    idx = pd.date_range("2026-12-02 14:00", periods=len(prices), freq="5min", tz="UTC")
    return pd.DataFrame({"Close": prices}, index=idx)


@pytest.fixture
def one_long(monkeypatch):
    calls = {"n": 0}

    def entry(df, i, s, config=None):
        calls["n"] += 1
        return "BUY" if calls["n"] == 1 else "HOLD"

    monkeypatch.setattr(strat, "generate_entry_signal", entry)
    monkeypatch.setattr(strat, "generate_exit_signal", lambda *a, **k: (False, ""))


def test_backtest_charges_costs_on_entry_and_exit(one_long, monkeypatch):
    monkeypatch.setitem(PAIR_CONFIG["EUR_USD"], "sl_pct", 0.01)
    monkeypatch.setitem(PAIR_CONFIG["EUR_USD"], "tp_pct", 0.5)
    result = backtest.run_backtest({"EUR_USD": candles([1.0, 0.995, 0.99])})
    entry, exit_ = result.trades
    assert entry["Fill"] == pytest.approx(1.0 + 0.000125)
    assert exit_["Fill"] == pytest.approx(0.99 - 0.000125)
    # Decisions still use the close: stop hit exactly at 0.99, as in live.
    assert exit_["Price"] == 0.99 and exit_["Reason"] == "Stop Loss"
    assert exit_["Profit"] == pytest.approx(
        (exit_["Fill"] - entry["Fill"]) * 1000 - max(backtest.COMMISSION_RATE * 1000 * exit_["Fill"], 0.01))


def test_costs_come_from_each_pairs_settings(monkeypatch):
    # Same single long trade twice; only the pair's spread differs.
    monkeypatch.setattr(strat, "generate_entry_signal",
                        lambda df, i, s, config=None: "BUY" if i == 0 else "HOLD")
    monkeypatch.setattr(strat, "generate_exit_signal", lambda *a, **k: (False, ""))
    data = {"EUR_USD": candles([1.0, 0.995, 0.99])}
    base = {**PAIR_CONFIG["EUR_USD"], "sl_pct": 0.01, "tp_pct": 0.5}
    cheap = backtest.run_backtest(data, configs={"EUR_USD": {**base, "spread_pips": 0.5}})
    dear = backtest.run_backtest(data, configs={"EUR_USD": {**base, "spread_pips": 5.0}})
    # 4.5 extra pips across the round trip = $0.45 at 1,000 units. (Commission
    # is a % of the exit fill, which the spread also moves: < $0.0001 here.)
    assert cheap.final_balance - dear.final_balance == pytest.approx(0.45, abs=1e-4)
