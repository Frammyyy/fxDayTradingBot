"""Parity test: live and backtest must make identical trades on identical candles.

This is the guard against the two drivers drifting apart again. It runs the
REAL strategy (no mocked signals) on a seeded random walk:

  * backtest path: backtest.run_backtest on the whole series.
  * live path: for each candle, recompute indicators on all candles so far
    (what live.py sees), then live.handle_symbol with a FakeBroker.

Both must produce the same sequence of (time, side, price, reason).
"""

import numpy as np
import pandas as pd
import pytest

import backtest
import live
from settings import PAIR_CONFIG, TIME
from STRATS import strat
from tests.fakes import FakeBroker, TradeRecorder
from trading_hours import in_trading_window

SYMBOL = "EUR_USD"
N_BARS = 600

# Fixed strategy values for this test. The test must not depend on whatever
# is currently in settings.py: tuning your settings should never break it.
PINNED = {
    "rsi_period": 14, "rsi_up": 55, "rsi_down": 45,
    "ema_short": 12, "ema_long": 26,
    "position_size": 1000, "sl_pct": 0.01, "tp_pct": 0.02,
    "lookback": 100, "granularity": "M5",
    "trail_tp_enabled": False, "trail_tp_start": 0.02, "trail_tp_step": 0.005,
    "trail_tp_decay": 1.0,
}


@pytest.fixture(autouse=True)
def pinned_settings(monkeypatch):
    """Replace the pair's settings (in place, so strat.py sees them too)."""
    for key, value in PINNED.items():
        monkeypatch.setitem(PAIR_CONFIG[SYMBOL], key, value)


def random_walk(seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    prices = 1.10 * np.exp(np.cumsum(rng.normal(0, 0.0015, N_BARS)))
    idx = pd.date_range("2026-12-01 13:00", periods=N_BARS, freq="5min", tz="UTC")  # Tue-Thu
    return pd.DataFrame({"Close": prices}, index=idx)


def backtest_trades(raw: pd.DataFrame) -> list[tuple]:
    result = backtest.run_backtest({SYMBOL: raw})
    side = {"Buy": "open long", "Short Sell": "open short",
            "Sell": "close long", "Buy to Cover": "close short"}
    return [(t["Date"], side[t["Type"]], round(t["Price"], 10), t["Reason"]) for t in result.trades]


def live_trades(raw: pd.DataFrame) -> list[tuple]:
    cfg = PAIR_CONFIG[SYMBOL]
    broker, positions = FakeBroker(), {}
    trades = []
    for i in range(len(raw)):
        ts = raw.index[i]
        if not in_trading_window(ts, TIME["START"], TIME["END"]):
            continue
        bars = strat.calculate_indicators(raw.iloc[: i + 1].copy(), SYMBOL)
        broker.price = float(raw["Close"].iloc[i])
        rec = TradeRecorder()
        side_before = positions.get(SYMBOL).side if positions.get(SYMBOL) else None
        live.handle_symbol(SYMBOL, cfg, bars, broker, positions, rec)
        for row in rec.rows:
            if row["trade_type"] == "ENTRY":
                label = "open long" if row["qty"] > 0 else "open short"
                reason = row["reason"]
            else:
                label = f"close {side_before}"
                reason = row["reason"].rsplit(" (closing", 1)[0]
            trades.append((ts, label, round(row["price"], 10), reason))
    return trades


@pytest.mark.parametrize("trailing", [False, True], ids=["fixed-tp", "ladder"])
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_live_and_backtest_make_identical_trades(monkeypatch, seed, trailing):
    monkeypatch.setitem(PAIR_CONFIG[SYMBOL], "trail_tp_enabled", trailing)
    raw = random_walk(seed)

    from_backtest = backtest_trades(raw)
    from_live = live_trades(raw)

    # A parity test with no trades proves nothing.
    assert len(from_backtest) >= 4, "series too quiet: pick a different seed"
    assert from_live == from_backtest


def test_parity_catches_drift(monkeypatch):
    """Sanity check on the test itself: if live used a different stop-loss
    than the backtest, the comparison must fail."""
    raw = random_walk(1)
    from_backtest = backtest_trades(raw)
    monkeypatch.setitem(PAIR_CONFIG[SYMBOL], "sl_pct", PAIR_CONFIG[SYMBOL]["sl_pct"] / 4)
    assert live_trades(raw) != from_backtest
