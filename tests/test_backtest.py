"""Tests for backtest.run_backtest using synthetic candles (no network)."""

import pandas as pd
import pytest

import backtest
from settings import PAIR_CONFIG
from STRATS import strat

SYMBOL = "EUR_USD"


def make_candles(prices, start="2026-12-02 14:00"):
    """5-minute candles on a Wednesday, inside any normal trading window."""
    idx = pd.date_range(start, periods=len(prices), freq="5min", tz="UTC")
    return pd.DataFrame({"Close": prices}, index=idx)


def exits(trades):
    return [t for t in trades if t["Type"] in ("Sell", "Buy to Cover")]


@pytest.fixture
def buy_on_first_bar(monkeypatch):
    """Force a single long entry on the first bar and no signal-based exits,
    so the test isolates the stop-loss / take-profit maths."""
    calls = {"n": 0}

    def fake_entry(df, index, symbol, config=None):
        calls["n"] += 1
        return "BUY" if calls["n"] == 1 else "HOLD"

    monkeypatch.setattr(strat, "generate_entry_signal", fake_entry)
    monkeypatch.setattr(strat, "generate_exit_signal", lambda *a, **k: (False, ""))


def test_runs_with_oanda_symbol_names():
    # The old backtest crashed here with KeyError: 'EURUSD=X'.
    result = backtest.run_backtest({SYMBOL: make_candles([1.10] * 50)})
    assert result.trades == []
    assert result.final_balance == backtest.INITIAL_BALANCE


def test_unknown_symbol_fails_loudly():
    with pytest.raises(KeyError, match="GBP_JPY"):
        backtest.run_backtest({"GBP_JPY": make_candles([150.0] * 5)})


def test_no_data_rows_means_no_trades():
    trades = backtest.run_backtest({SYMBOL: make_candles([1.10])}).trades
    assert trades == []


def test_stop_loss_uses_sl_pct_from_settings(monkeypatch, buy_on_first_bar):
    monkeypatch.setitem(PAIR_CONFIG[SYMBOL], "sl_pct", 0.01)
    monkeypatch.setitem(PAIR_CONFIG[SYMBOL], "tp_pct", 0.50)
    # Entry at 1.0000; stop at exactly 0.9900 (price exactly at the stop exits).
    trades = backtest.run_backtest({SYMBOL: make_candles([1.0, 0.995, 0.99, 0.98])}).trades
    exit_rows = exits(trades)
    assert len(exit_rows) == 1
    assert exit_rows[0]["Reason"] == "Stop Loss"
    assert exit_rows[0]["Price"] == 0.99


def test_changing_settings_changes_the_backtest(monkeypatch, buy_on_first_bar):
    # Same candles, wider stop: the 0.99 bar must no longer trigger an exit.
    monkeypatch.setitem(PAIR_CONFIG[SYMBOL], "sl_pct", 0.05)
    monkeypatch.setitem(PAIR_CONFIG[SYMBOL], "tp_pct", 0.50)
    trades = backtest.run_backtest({SYMBOL: make_candles([1.0, 0.995, 0.99, 0.98])}).trades
    assert exits(trades) == []


def test_take_profit(monkeypatch, buy_on_first_bar):
    monkeypatch.setitem(PAIR_CONFIG[SYMBOL], "sl_pct", 0.50)
    monkeypatch.setitem(PAIR_CONFIG[SYMBOL], "tp_pct", 0.02)
    trades = backtest.run_backtest({SYMBOL: make_candles([1.0, 1.01, 1.02, 1.03])}).trades
    exit_rows = exits(trades)
    assert exit_rows[0]["Reason"] == "Take Profit"
    assert exit_rows[0]["Price"] == 1.02


def test_candles_outside_trading_hours_are_skipped(monkeypatch, buy_on_first_bar):
    # Saturday candles: nothing should trade even with a forced BUY.
    trades = backtest.run_backtest(
        {SYMBOL: make_candles([1.0, 0.9, 0.8], start="2026-12-05 15:00")}
    ).trades
    assert trades == []


# --- USD conversion ---------------------------------------------------------

def test_profit_already_in_usd_for_xxx_usd():
    assert backtest.profit_in_usd(10.0, "EUR_USD", exit_price=1.1) == 10.0


def test_profit_converted_for_usd_xxx():
    # 13.5 CAD at USD/CAD 1.35 = 10 USD
    assert backtest.profit_in_usd(13.5, "USD_CAD", exit_price=1.35) == pytest.approx(10.0)


def test_cross_pair_conversion_is_refused_not_guessed():
    with pytest.raises(NotImplementedError):
        backtest.profit_in_usd(10.0, "EUR_GBP", exit_price=0.85)
