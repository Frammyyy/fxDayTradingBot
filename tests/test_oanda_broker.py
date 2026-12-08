"""Tests for reading OANDA positions, with responses shaped like the real API.

OANDA's Position has `long` and `short` sides (each with `units` and
`averagePrice`); there is no `net` field. The original bot read `net`, hit a
KeyError, and a catch-all `except` turned that into "flat" on every call.
"""

import logging

import pandas as pd
import pytest
from oandapyV20.exceptions import V20Error

import live
from live import BrokerError, OandaBroker, parse_position, process_pair
from STRATS.engine import new_position
from tests.fakes import FakeBroker

SYMBOL = "EUR_USD"


def side(units="0", avg=None):
    out = {"units": units, "pl": "0.0", "unrealizedPL": "0.0", "tradeIDs": []}
    if avg is not None:
        out["averagePrice"] = avg
    return out


def response(long=None, short=None):
    return {"position": {"instrument": SYMBOL, "pl": "-12.3", "unrealizedPL": "0.0",
                         "long": long or side(), "short": short or side()},
            "lastTransactionID": "123"}


# --- parse_position --------------------------------------------------------------

def test_flat_position():
    assert parse_position(response()) == (0.0, 0.0)


def test_long_position():
    assert parse_position(response(long=side("1000", "1.16012"))) == (1000.0, 1.16012)


def test_short_position_has_negative_units():
    assert parse_position(response(short=side("-1000", "1.16500"))) == (-1000.0, 1.165)


def test_both_sides_open_uses_net_and_warns(caplog):
    with caplog.at_level(logging.WARNING):
        units, avg = parse_position(response(long=side("3000", "1.16"), short=side("-1000", "1.17")))
    assert (units, avg) == (2000.0, 1.16)
    assert "Both a long" in caplog.text


def test_response_without_net_field_no_longer_crashes():
    # Regression: the exact shape that raised KeyError: 'net' on the user's machine.
    r = response(long=side("1000", "1.16"))
    assert "net" not in r["position"]
    assert parse_position(r) == (1000.0, 1.16)


@pytest.mark.parametrize("bad", [{}, {"position": None}, {"position": {"long": {"units": "abc"}}}])
def test_malformed_response_is_a_broker_error(bad):
    with pytest.raises(BrokerError):
        parse_position(bad)


def test_units_without_average_price_is_a_broker_error():
    with pytest.raises(BrokerError, match="no average price"):
        parse_position(response(long=side("1000")))


# --- OandaBroker.get_position (fake client, no network) ------------------------------

class FakeClient:
    def __init__(self, reply=None, error=None):
        self.reply, self.error = reply, error

    def request(self, endpoint):
        if self.error:
            raise self.error
        endpoint.response = self.reply
        return self.reply


def broker_with(client):
    b = OandaBroker.__new__(OandaBroker)  # skip __init__: no real connection
    b.client, b.account_id = client, "101-000-0000000-001"
    return b


def test_get_position_reads_real_shape():
    b = broker_with(FakeClient(reply=response(short=side("-2000", "1.15"))))
    assert b.get_position(SYMBOL) == (-2000.0, 1.15)


def test_404_means_no_position():
    b = broker_with(FakeClient(error=V20Error(404, '{"errorMessage":"no such position"}')))
    assert b.get_position(SYMBOL) == (0.0, 0.0)


@pytest.mark.parametrize("error", [V20Error(500, "server error"), V20Error(401, "unauthorized"),
                                   ConnectionError("network down")])
def test_api_failure_is_never_reported_as_flat(error):
    b = broker_with(FakeClient(error=error))
    with pytest.raises(BrokerError):
        b.get_position(SYMBOL)


# --- process_pair: errors skip the pair without touching state ----------------------

class BrokenBroker(FakeBroker):
    def __init__(self, fail_on, **kw):
        super().__init__(**kw)
        self.fail_on = fail_on

    def get_position(self, symbol):
        if self.fail_on == "position":
            raise BrokerError("position request failed")
        return super().get_position(symbol)

    def get_candles(self, symbol, lookback, granularity):
        if self.fail_on == "candles":
            raise ConnectionError("timeout")
        idx = pd.date_range("2026-12-02 10:00", periods=50, freq="5min", tz="UTC")
        return pd.DataFrame({"Close": [1.1] * 50}, index=idx)


@pytest.mark.parametrize("fail_on", ["position", "candles"])
def test_error_skips_pair_and_keeps_state(fail_on, caplog):
    cfg = {**live.PAIR_CONFIG[SYMBOL], "enabled": True}
    open_pos = new_position("long", 1.1, cfg)
    positions = {SYMBOL: open_pos}
    broker = BrokenBroker(fail_on, units=1000, avg_price=1.1)
    with caplog.at_level(logging.ERROR):
        assert process_pair(SYMBOL, cfg, broker, positions) is None
    assert positions[SYMBOL] is open_pos  # not dropped, not replaced
    assert broker.orders == []            # no trade on unknown information
    assert "skipped this loop" in caplog.text


def test_loop_continues_to_next_pair_after_an_error(monkeypatch):
    # EUR_USD's position request fails; GBP_USD must still be processed.
    cfg = {**live.PAIR_CONFIG[SYMBOL], "enabled": True}
    monkeypatch.setattr(live, "PAIR_CONFIG", {"EUR_USD": dict(cfg), "GBP_USD": dict(cfg)})
    monkeypatch.setattr(live, "is_market_open", lambda: True)

    def stop(_seconds):
        raise KeyboardInterrupt  # end the endless loop after one pass

    monkeypatch.setattr(live.time, "sleep", stop)

    class HalfBroken(BrokenBroker):
        asked = []

        def get_position(self, symbol):
            self.asked.append(symbol)
            if symbol == "EUR_USD":
                raise BrokerError("down")
            return 0.0, 0.0

        def get_balance(self):
            return 100.0

    broker = HalfBroken(fail_on=None)
    with pytest.raises(KeyboardInterrupt):
        live.main_trade_loop(broker)
    assert broker.asked == ["EUR_USD", "GBP_USD"]
