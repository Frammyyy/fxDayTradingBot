"""Tests for live.handle_symbol with a fake broker (no OANDA, no credentials)."""

import os
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

import live
from STRATS import strat
from STRATS.engine import new_position
from tests.fakes import FakeBroker, TradeRecorder

SYMBOL = "EUR_USD"
REPO_ROOT = Path(__file__).resolve().parent.parent
CFG = {
    "position_size": 1000, "sl_pct": 0.01, "tp_pct": 0.02,
    "trail_tp_enabled": False, "trail_tp_step": 0.005, "trail_tp_decay": 1.0,
}


def bars(close):
    idx = pd.date_range("2026-12-02 14:00", periods=1, freq="5min", tz="UTC")
    return pd.DataFrame({"Close": [close]}, index=idx)


@pytest.fixture
def signal(monkeypatch):
    """Set the entry signal; exit signal is always neutral."""
    state = {"entry": "HOLD"}
    monkeypatch.setattr(strat, "generate_entry_signal", lambda df, i, s, config=None: state["entry"])
    monkeypatch.setattr(strat, "generate_exit_signal", lambda df, i, side, s, config=None: (False, ""))
    return state


def run(broker, positions, close, recorder=None):
    broker.price = close
    return live.handle_symbol(SYMBOL, CFG, bars(close), broker, positions, recorder or TradeRecorder())


def test_importing_live_needs_no_credentials():
    # Before this refactor, `import live` connected to OANDA and crashed
    # without a .env. Run in a clean process with no OANDA variables.
    env = {k: v for k, v in os.environ.items() if not k.startswith("OANDA_")}
    result = subprocess.run(
        [sys.executable, "-c", "import live"],
        env=env, cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr


def test_buy_signal_sends_long_order_and_logs(signal):
    signal["entry"] = "BUY"
    broker, positions, rec = FakeBroker(), {}, TradeRecorder()
    decision = run(broker, positions, 1.10, rec)
    assert decision.action == "BUY"
    assert broker.orders == [(SYMBOL, 1000)]
    assert positions[SYMBOL].side == "long" and positions[SYMBOL].entry_price == 1.10
    assert rec.rows == [{"trade_type": "ENTRY", "symbol": SYMBOL, "qty": 1000,
                         "price": 1.10, "reason": "Long Entry Signal"}]


def test_sell_signal_sends_short_order(signal):
    signal["entry"] = "SELL"
    broker, positions = FakeBroker(), {}
    run(broker, positions, 1.10)
    assert broker.orders == [(SYMBOL, -1000)]
    assert positions[SYMBOL].side == "short"


def test_hold_sends_no_orders(signal):
    broker, positions = FakeBroker(), {}
    assert run(broker, positions, 1.10).action == "HOLD"
    assert broker.orders == []
    assert positions[SYMBOL] is None


def test_stop_loss_closes_long_with_broker_units(signal):
    broker = FakeBroker(units=1000, avg_price=1.0)
    positions = {SYMBOL: new_position("long", 1.0, CFG)}
    rec = TradeRecorder()
    run(broker, positions, 0.99, rec)
    assert broker.orders == [(SYMBOL, -1000)]
    assert positions[SYMBOL] is None
    assert rec.rows[0]["reason"] == "Stop Loss (closing LONG)"


def test_take_profit_closes_short(signal):
    broker = FakeBroker(units=-1000, avg_price=1.0)
    positions = {SYMBOL: new_position("short", 1.0, CFG)}
    run(broker, positions, 0.98)
    assert broker.orders == [(SYMBOL, 1000)]


def test_adopts_broker_position_after_restart(signal):
    # Bot restarts with no local state, but the broker holds a short.
    broker, positions = FakeBroker(units=-1000, avg_price=1.05), {}
    run(broker, positions, 1.05)
    assert positions[SYMBOL].side == "short"
    assert positions[SYMBOL].entry_price == 1.05
    assert broker.orders == []  # adopting is not trading


def test_local_position_dropped_when_broker_is_flat(signal):
    # E.g. the position was closed manually on OANDA's website.
    broker = FakeBroker(units=0)
    positions = {SYMBOL: new_position("long", 1.0, CFG)}
    run(broker, positions, 1.0)
    assert positions[SYMBOL] is None


def test_ladder_state_survives_between_bars(signal):
    cfg = {**CFG, "trail_tp_enabled": True}
    broker = FakeBroker(units=1000, avg_price=1.0)
    positions = {SYMBOL: new_position("long", 1.0, cfg)}
    for close in (1.021, 1.026):
        broker.price = close
        live.handle_symbol(SYMBOL, cfg, bars(close), broker, positions, TradeRecorder())
    assert positions[SYMBOL].trailing.locked_pct == pytest.approx(0.025)


def test_log_trade_appends_with_single_header(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    live.log_trade("ENTRY", SYMBOL, 1000, 1.1, "a")
    live.log_trade("EXIT", SYMBOL, -1000, 1.2, "b")
    df = pd.read_csv(tmp_path / live.TRADE_LOG_FILE)
    assert list(df["trade_type"]) == ["ENTRY", "EXIT"]


# --- enabled switch -----------------------------------------------------------

class CountingBroker(FakeBroker):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.position_calls = 0

    def get_position(self, symbol):
        self.position_calls += 1
        return super().get_position(symbol)


def test_enabled_pair_is_always_processed_without_extra_api_call():
    broker = CountingBroker()
    assert live.should_process(SYMBOL, {**CFG, "enabled": True}, broker, {}) is True
    assert broker.position_calls == 0


def test_disabled_flat_pair_is_skipped_and_local_state_cleared():
    positions = {SYMBOL: new_position("long", 1.0, CFG)}  # stale local copy
    assert live.should_process(SYMBOL, {**CFG, "enabled": False}, FakeBroker(units=0), positions) is False
    assert positions[SYMBOL] is None


def test_disabled_pair_with_open_position_is_still_processed():
    broker = FakeBroker(units=1000, avg_price=1.0)
    assert live.should_process(SYMBOL, {**CFG, "enabled": False}, broker, {}) is True


def test_disabled_pair_exits_open_position_then_stays_flat(signal):
    signal["entry"] = "BUY"  # strategy keeps saying BUY: must be ignored
    cfg = {**CFG, "enabled": False}
    broker = FakeBroker(units=1000, avg_price=1.0)
    positions = {SYMBOL: new_position("long", 1.0, cfg)}

    broker.price = 0.99
    live.handle_symbol(SYMBOL, cfg, bars(0.99), broker, positions, TradeRecorder())
    assert broker.orders == [(SYMBOL, -1000)]  # stop-loss closed it

    broker.price = 1.0
    decision = live.handle_symbol(SYMBOL, cfg, bars(1.0), broker, positions, TradeRecorder())
    assert decision.action == "HOLD"
    assert broker.orders == [(SYMBOL, -1000)]  # no new entry afterwards
