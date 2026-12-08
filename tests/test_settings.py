"""Sanity checks on settings.py, so a typo fails here instead of mid-trade."""

import pytest

from settings import DEFAULT_STRATEGY, PAIR_CONFIG, TIME, enabled_pairs
from symbols import split_pair
from trading_hours import parse_hhmm

REQUIRED_KEYS = {
    "rsi_period", "rsi_up", "rsi_down",
    "ema_short", "ema_long",
    "position_size", "sl_pct", "tp_pct",
    "trail_tp_enabled", "trail_tp_start", "trail_tp_step", "trail_tp_decay", "enabled",
    "spread_pips", "slippage_pips",
}

PAIRS = sorted(PAIR_CONFIG)


def test_at_least_one_pair():
    assert PAIR_CONFIG


@pytest.mark.parametrize("symbol", PAIRS)
def test_symbol_is_oanda_format(symbol):
    split_pair(symbol)  # raises ValueError on e.g. "EURUSD=X"


@pytest.mark.parametrize("symbol", PAIRS)
def test_required_keys_present(symbol):
    missing = REQUIRED_KEYS - set(PAIR_CONFIG[symbol])
    assert not missing, f"{symbol} missing {sorted(missing)}"


@pytest.mark.parametrize("symbol", PAIRS)
def test_values_make_sense(symbol):
    cfg = PAIR_CONFIG[symbol]
    assert 0 < cfg["rsi_down"] < cfg["rsi_up"] < 100
    assert 0 < cfg["ema_short"] < cfg["ema_long"]
    assert cfg["rsi_period"] > 1
    assert 0 < cfg["sl_pct"] < 1
    assert 0 < cfg["tp_pct"] < 1
    assert cfg["position_size"] > 0


def test_trading_hours_parse_and_are_ordered():
    assert parse_hhmm(TIME["START"]) < parse_hhmm(TIME["END"])


@pytest.mark.parametrize("symbol", PAIRS)
def test_trailing_settings_make_sense(symbol):
    cfg = PAIR_CONFIG[symbol]
    assert isinstance(cfg["trail_tp_enabled"], bool)
    assert 0 < cfg["trail_tp_start"] < 1
    assert 0 < cfg["trail_tp_step"] < 1
    # decay < 1 makes the rung steps a geometric series with a finite sum,
    # so the ladder could never lock more than tp_pct + step / (1 - decay).
    assert cfg["trail_tp_decay"] >= 1, (
        f"{symbol}: trail_tp_decay < 1 caps the ladder at "
        f"{(cfg['trail_tp_start'] + cfg['trail_tp_step'] / (1 - cfg['trail_tp_decay'])) * 100:.2f}% profit"
    )


@pytest.mark.parametrize("symbol", PAIRS)
def test_lookback_is_long_enough_for_indicators(symbol):
    # live.py recomputes EMA/RSI from only the last `lookback` candles; the
    # backtest uses the full history. EMA/RSI depend (weakly) on where the
    # history starts, so too short a window makes live disagree with the
    # backtest. With >= 3x the longest period, the start's weight is tiny
    # (measured: no differing trades at 100 candles for EMA 26 / RSI 14).
    cfg = PAIR_CONFIG[symbol]
    longest = max(cfg["ema_long"], cfg["rsi_period"])
    assert cfg.get("lookback", 100) >= 3 * longest, (
        f"{symbol}: lookback {cfg.get('lookback', 100)} < 3 x {longest}; raise lookback"
    )



@pytest.mark.parametrize("symbol", PAIRS)
def test_enabled_is_a_real_bool(symbol):
    # "False" (a string) would be truthy and silently enable the pair.
    assert isinstance(PAIR_CONFIG[symbol]["enabled"], bool)


def test_at_least_one_pair_enabled():
    assert enabled_pairs(), "no pair has enabled=True: the bot would never trade"


def test_enabled_pairs_follows_the_flags(monkeypatch):
    for sym in PAIR_CONFIG:
        monkeypatch.setitem(PAIR_CONFIG[sym], "enabled", sym == "USD_CAD")
    assert enabled_pairs() == ["USD_CAD"]


def test_each_pair_has_its_own_settings_dict():
    # If pairs shared one dict, changing GBP_USD would silently change EUR_USD.
    dicts = list(PAIR_CONFIG.values())
    assert len({id(d) for d in dicts}) == len(dicts)
    assert all(d is not DEFAULT_STRATEGY for d in dicts)



@pytest.mark.parametrize("symbol", PAIRS)
def test_cost_settings_are_plausible(symbol):
    cfg = PAIR_CONFIG[symbol]
    assert 0 <= cfg["spread_pips"] < 20
    assert 0 <= cfg["slippage_pips"] < 20
