"""Unit tests for STRATS.engine.on_bar: the single decision function."""

import pandas as pd
import pytest

from STRATS import engine, strat
from STRATS.engine import Decision, Position, new_position, on_bar

SYMBOL = "EUR_USD"
BASE_CFG = {
    "sl_pct": 0.01, "tp_pct": 0.02,
    "trail_tp_enabled": False, "trail_tp_step": 0.005, "trail_tp_decay": 1.0,
}


def candles(prices):
    idx = pd.date_range("2026-12-02 14:00", periods=len(prices), freq="5min", tz="UTC")
    return pd.DataFrame({"Close": prices}, index=idx)


@pytest.fixture
def no_signals(monkeypatch):
    """Strategy signals always neutral, so tests isolate the risk logic."""
    monkeypatch.setattr(strat, "generate_entry_signal", lambda df, i, s, config=None: "HOLD")
    monkeypatch.setattr(strat, "generate_exit_signal", lambda df, i, side, s, config=None: (False, ""))


# --- Flat: entries ------------------------------------------------------------

@pytest.mark.parametrize(
    ("signal", "expected"),
    [("BUY", Decision("BUY", "Long Entry Signal")),
     ("SELL", Decision("SELL", "Short Entry Signal")),
     ("HOLD", Decision("HOLD"))],
)
def test_flat_follows_entry_signal(monkeypatch, signal, expected):
    monkeypatch.setattr(strat, "generate_entry_signal", lambda df, i, s, config=None: signal)
    assert on_bar(candles([1.0]), 0, SYMBOL, BASE_CFG, None) == expected


def test_flat_never_asks_for_exit(monkeypatch):
    called = []
    monkeypatch.setattr(strat, "generate_entry_signal", lambda df, i, s, config=None: "HOLD")
    monkeypatch.setattr(strat, "generate_exit_signal", lambda *a: called.append(1))
    on_bar(candles([1.0]), 0, SYMBOL, BASE_CFG, None)
    assert called == []


# --- Open position: exit order --------------------------------------------------

def test_strategy_exit_signal_comes_first(monkeypatch):
    # Price is also past the stop-loss, but the signal is checked first.
    monkeypatch.setattr(strat, "generate_exit_signal", lambda df, i, side, s, config=None: (True, "RSI Reversal"))
    pos = new_position("long", 1.0, BASE_CFG)
    assert on_bar(candles([0.98]), 0, SYMBOL, BASE_CFG, pos) == Decision("EXIT", "RSI Reversal")


def test_fixed_take_profit_when_trailing_off(no_signals):
    pos = new_position("long", 1.0, BASE_CFG)
    assert on_bar(candles([1.02]), 0, SYMBOL, BASE_CFG, pos) == Decision("EXIT", "Take Profit")


def test_ladder_replaces_fixed_take_profit_when_trailing_on(no_signals):
    cfg = {**BASE_CFG, "trail_tp_enabled": True}
    pos = new_position("long", 1.0, cfg)
    assert on_bar(candles([1.021]), 0, SYMBOL, cfg, pos) == Decision("HOLD")
    assert pos.trailing.locked_pct == pytest.approx(0.02)


def test_ladder_exit_when_price_falls_back(no_signals):
    cfg = {**BASE_CFG, "trail_tp_enabled": True}
    pos = new_position("long", 1.0, cfg)
    df = candles([1.021, 1.019])
    assert on_bar(df, 0, SYMBOL, cfg, pos).action == "HOLD"
    decision = on_bar(df, 1, SYMBOL, cfg, pos)
    assert decision.action == "EXIT"
    assert "Trailing TP" in decision.reason


@pytest.mark.parametrize("trailing", [False, True])
@pytest.mark.parametrize(("side", "price"), [("long", 0.99), ("short", 1.01)])
def test_stop_loss_applies_with_or_without_ladder(no_signals, trailing, side, price):
    cfg = {**BASE_CFG, "trail_tp_enabled": trailing}
    pos = new_position(side, 1.0, cfg)
    assert on_bar(candles([price]), 0, SYMBOL, cfg, pos) == Decision("EXIT", "Stop Loss")


def test_hold_between_stop_and_target(no_signals):
    pos = new_position("short", 1.0, BASE_CFG)
    assert on_bar(candles([0.995]), 0, SYMBOL, BASE_CFG, pos) == Decision("HOLD")


# --- Positions and ladder state ----------------------------------------------

def test_new_position_gets_ladder_only_when_enabled():
    assert new_position("long", 1.0, BASE_CFG).trailing is None
    assert new_position("long", 1.0, {**BASE_CFG, "trail_tp_enabled": True}).trailing is not None


def test_each_new_position_gets_a_fresh_ladder():
    cfg = {**BASE_CFG, "trail_tp_enabled": True}
    a, b = new_position("long", 1.0, cfg), new_position("long", 1.0, cfg)
    assert a.trailing is not b.trailing


def test_ladder_created_lazily_for_adopted_position(no_signals):
    # A position adopted from the broker without a ladder still gets one.
    cfg = {**BASE_CFG, "trail_tp_enabled": True}
    pos = Position("long", 1.0, trailing=None)
    on_bar(candles([1.021]), 0, SYMBOL, cfg, pos)
    assert pos.trailing is not None and pos.trailing.locked_pct == pytest.approx(0.02)


# --- No look-ahead ------------------------------------------------------------

def test_decision_ignores_rows_after_index():
    # Real strategy code: changing FUTURE rows must not change today's decision.
    from settings import PAIR_CONFIG

    cfg = PAIR_CONFIG[SYMBOL]
    prices = [1.0 + 0.001 * ((i * 7) % 11 - 5) for i in range(80)]
    base = strat.calculate_indicators(candles(prices), SYMBOL)
    changed_future = strat.calculate_indicators(candles(prices[:60] + [2.0] * 20), SYMBOL)
    for i in range(30, 60):
        assert on_bar(base, i, SYMBOL, cfg, None) == on_bar(changed_future, i, SYMBOL, cfg, None)


# --- enabled switch -----------------------------------------------------------

def test_disabled_pair_opens_no_new_trades(monkeypatch):
    monkeypatch.setattr(strat, "generate_entry_signal", lambda df, i, s, config=None: "BUY")
    cfg = {**BASE_CFG, "enabled": False}
    assert on_bar(candles([1.0]), 0, SYMBOL, cfg, None) == Decision("HOLD", "Pair disabled")


@pytest.mark.parametrize(("side", "price", "reason"),
                         [("long", 0.99, "Stop Loss"), ("short", 0.98, "Take Profit")])
def test_disabled_pair_still_manages_open_position(no_signals, side, price, reason):
    cfg = {**BASE_CFG, "enabled": False}
    pos = new_position(side, 1.0, cfg)
    assert on_bar(candles([price]), 0, SYMBOL, cfg, pos) == Decision("EXIT", reason)


def test_disabled_pair_ladder_keeps_working(no_signals):
    cfg = {**BASE_CFG, "enabled": False, "trail_tp_enabled": True}
    pos = new_position("long", 1.0, cfg)
    df = candles([1.026, 1.024])
    assert on_bar(df, 0, SYMBOL, cfg, pos).action == "HOLD"   # locks 2.5%
    assert on_bar(df, 1, SYMBOL, cfg, pos).action == "EXIT"   # falls back


def test_missing_enabled_key_counts_as_enabled(monkeypatch):
    monkeypatch.setattr(strat, "generate_entry_signal", lambda df, i, s, config=None: "BUY")
    assert on_bar(candles([1.0]), 0, SYMBOL, BASE_CFG, None).action == "BUY"


def test_engine_ladder_starts_at_trail_tp_start(no_signals):
    # Fixed TP at 2%, ladder first rung at 0.2%: with the ladder on, a +0.25%
    # close locks 0.2%, and a fall back to +0.2% exits via the ladder.
    cfg = {**BASE_CFG, "tp_pct": 0.02, "trail_tp_start": 0.002, "trail_tp_step": 0.001,
           "trail_tp_enabled": True}
    pos = new_position("long", 1.0, cfg)
    df = candles([1.0025, 1.002])
    assert on_bar(df, 0, SYMBOL, cfg, pos).action == "HOLD"
    decision = on_bar(df, 1, SYMBOL, cfg, pos)
    assert decision.action == "EXIT" and "Trailing TP" in decision.reason


def test_engine_same_prices_with_ladder_off_hold_until_fixed_tp(no_signals):
    cfg = {**BASE_CFG, "tp_pct": 0.02, "trail_tp_start": 0.002, "trail_tp_enabled": False}
    pos = new_position("long", 1.0, cfg)
    df = candles([1.0025, 1.002, 1.02])
    assert on_bar(df, 0, SYMBOL, cfg, pos).action == "HOLD"
    assert on_bar(df, 1, SYMBOL, cfg, pos).action == "HOLD"
    assert on_bar(df, 2, SYMBOL, cfg, pos) == Decision("EXIT", "Take Profit")
