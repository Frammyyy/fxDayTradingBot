"""Live trading driver (OANDA practice account).

All trading decisions come from STRATS/engine.py. This file only:
  - fetches candles and the broker's position,
  - turns engine decisions into orders,
  - logs trades.

The broker is passed in (dependency injection), so handle_symbol() can be
tested with a fake broker and no credentials. Nothing connects to OANDA
until main_trade_loop() runs.
"""

from __future__ import annotations

import datetime
import logging
import os
import time
from collections.abc import Callable
from typing import Any, Protocol

import pandas as pd
import pytz

from settings import PAIR_CONFIG, TIME
from STRATS import engine, strat
from STRATS.engine import Decision, Position
from trading_hours import in_trading_window

logger = logging.getLogger(__name__)

DEFAULT_LOOKBACK = 100
LOOP_SECONDS = 300
CLOSED_SLEEP_SECONDS = 60
TRADE_LOG_FILE = "trade_log.csv"


class Broker(Protocol):
    """What the live driver needs from a broker. OandaBroker implements it;
    tests use a fake."""

    def get_position(self, symbol: str) -> tuple[float, float]:
        """Return (net units, average price). Units > 0 long, < 0 short, 0 flat."""
        ...

    def submit_order(self, symbol: str, units: int) -> None:
        """Send a market order. Positive units buy, negative units sell."""
        ...


TradeLogger = Callable[[str, str, int, float, str], None]


class BrokerError(RuntimeError):
    """Broker data could not be fetched or understood.

    Never treat this as "no position": acting on an unknown position can open
    a duplicate trade or abandon an open one. The pair is skipped this loop.
    """


def parse_position(response: dict[str, Any]) -> tuple[float, float]:
    """(net units, average price) from an OANDA PositionDetails response.

    OANDA reports a position as two sides, ``long`` and ``short``, each with
    ``units`` (short units are negative) and ``averagePrice``. There is no
    "net" field. Net units = long + short.

    Raises:
        BrokerError: if the response doesn't have that shape, or a side has
            units but no average price.
    """
    try:
        pos = response["position"]
        long_side, short_side = pos.get("long") or {}, pos.get("short") or {}
        long_units = float(long_side.get("units", 0) or 0)
        short_units = float(short_side.get("units", 0) or 0)
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise BrokerError(f"unexpected position response: {e!r}") from e

    if long_units and short_units:
        logger.warning("Both a long (%s) and a short (%s) side are open; using the net",
                       long_units, short_units)
    net = long_units + short_units
    if net == 0:
        return 0.0, 0.0
    side = long_side if net > 0 else short_side
    try:
        avg = float(side.get("averagePrice") or 0)
    except (TypeError, ValueError) as e:
        raise BrokerError(f"bad averagePrice: {side.get('averagePrice')!r}") from e
    if avg <= 0:
        raise BrokerError(f"position has {net} units but no average price")
    return net, avg


class OandaBroker:
    """OANDA v20 REST implementation of Broker, plus candle and balance calls."""

    def __init__(self, token: str, account_id: str, environment: str) -> None:
        import oandapyV20  # imported here so tests don't need a connection

        self.client = oandapyV20.API(access_token=token, environment=environment)
        self.account_id = account_id

    @classmethod
    def from_env(cls) -> OandaBroker:
        """Build from .env / environment variables (see config.py)."""
        from config import load_credentials

        creds = load_credentials()
        return cls(creds.token, creds.account_id, creds.environment)

    def get_candles(self, symbol: str, lookback: int, granularity: str) -> pd.DataFrame:
        """Completed mid-price candles as a DataFrame with a UTC index and 'Close'."""
        import oandapyV20.endpoints.instruments as instruments

        params = {"count": lookback, "granularity": granularity, "price": "M"}
        r = instruments.InstrumentsCandles(instrument=symbol, params=params)
        self.client.request(r)
        rows = [
            {"time": pd.to_datetime(c["time"]), "Close": float(c["mid"]["c"])}
            for c in r.response["candles"]
            if c["complete"]
        ]
        if not rows:
            return pd.DataFrame(columns=["Close"])
        df = pd.DataFrame(rows).set_index("time")
        df.index = df.index.tz_convert("UTC")
        return df

    def get_position(self, symbol: str) -> tuple[float, float]:
        import oandapyV20.endpoints.positions as positions

        from oandapyV20.exceptions import V20Error

        r = positions.PositionDetails(accountID=self.account_id, instrument=symbol)
        try:
            self.client.request(r)
        except V20Error as e:
            if getattr(e, "code", None) == 404:
                # OANDA's way of saying there is no position for this pair.
                return 0.0, 0.0
            raise BrokerError(f"[{symbol}] position request failed ({e.code}): {e.msg}") from e
        except Exception as e:
            raise BrokerError(f"[{symbol}] position request failed: {e!r}") from e
        return parse_position(r.response)

    def submit_order(self, symbol: str, units: int) -> None:
        import oandapyV20.endpoints.orders as orders

        data = {
            "order": {
                "instrument": symbol,
                "units": str(units),
                "type": "MARKET",
                "positionFill": "DEFAULT",
            }
        }
        self.client.request(orders.OrderCreate(accountID=self.account_id, data=data))

    def get_balance(self) -> float:
        import oandapyV20.endpoints.accounts as accounts

        r = accounts.AccountDetails(accountID=self.account_id)
        self.client.request(r)
        return float(r.response["account"]["balance"])


def is_market_open() -> bool:
    """Return True if the bot may trade now (shared rule in trading_hours.py)."""
    now = datetime.datetime.now(tz=pytz.utc)
    return in_trading_window(now, TIME["START"], TIME["END"])


def log_trade(trade_type: str, symbol: str, qty: int, price: float, reason: str) -> None:
    """Append one trade to trade_log.csv."""
    row = pd.DataFrame([{
        "timestamp": datetime.datetime.now(tz=pytz.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "trade_type": trade_type,
        "symbol": symbol,
        "quantity": qty,
        "price": price,
        "reason": reason,
    }])
    row.to_csv(TRADE_LOG_FILE, mode="a", header=not os.path.isfile(TRADE_LOG_FILE), index=False)


def sync_with_broker(
    position: Position | None, units: float, avg_price: float, config: dict[str, Any]
) -> Position | None:
    """Reconcile local state with the broker, which is the source of truth.

    - Broker flat -> no local position.
    - Broker has a position we don't track (e.g. after a restart) -> adopt it
      at the broker's average price.
    - Otherwise keep the local position (and its ladder state).
    """
    if units == 0:
        return None
    if position is None:
        side = "long" if units > 0 else "short"
        logger.info("Adopting existing %s position at %s from broker", side, avg_price)
        return engine.new_position(side, avg_price, config)
    return position


def handle_symbol(
    symbol: str,
    config: dict[str, Any],
    bars: pd.DataFrame,
    broker: Broker,
    positions: dict[str, Position | None],
    trade_logger: TradeLogger = log_trade,
) -> Decision:
    """Run one bar for one pair: sync, ask the engine, act on the decision.

    Args:
        bars: Candles with indicators calculated; the last row is the newest
            completed candle.
        positions: symbol -> local Position (or None). Updated in place.

    Returns:
        The engine's decision (useful for logging and tests).
    """
    units, avg_price = broker.get_position(symbol)
    position = sync_with_broker(positions.get(symbol), units, avg_price, config)

    decision = engine.on_bar(bars, len(bars) - 1, symbol, config, position)
    close_price = float(bars["Close"].iloc[-1])
    qty = int(config["position_size"])

    if decision.action == "BUY":
        logger.info("[%s] BUY %s @ %s", symbol, qty, close_price)
        broker.submit_order(symbol, qty)
        position = engine.new_position("long", close_price, config)
        trade_logger("ENTRY", symbol, qty, close_price, decision.reason)

    elif decision.action == "SELL":
        logger.info("[%s] SELL %s @ %s", symbol, qty, close_price)
        broker.submit_order(symbol, -qty)
        position = engine.new_position("short", close_price, config)
        trade_logger("ENTRY", symbol, -qty, close_price, decision.reason)

    elif decision.action == "EXIT":
        assert position is not None
        close_units = abs(int(units))
        signed = -close_units if position.side == "long" else close_units
        logger.info("[%s] close %s %s @ %s (%s)", symbol, position.side, close_units,
                    close_price, decision.reason)
        broker.submit_order(symbol, signed)
        trade_logger("EXIT", symbol, signed, close_price,
                     f"{decision.reason} (closing {position.side.upper()})")
        position = None

    else:
        logger.debug("[%s] HOLD (%s)", symbol, position.side if position else "flat")

    positions[symbol] = position
    return decision


def should_process(
    symbol: str,
    config: dict[str, Any],
    broker: Broker,
    positions: dict[str, Position | None],
) -> bool:
    """Whether this pair needs work this loop (and its candles fetched).

    Enabled pairs always do. A disabled pair only does while it still has an
    open position at the broker, so that position keeps being managed until
    it exits. Skipping disabled, flat pairs saves API calls.
    """
    if config.get("enabled", True):
        return True
    units, _ = broker.get_position(symbol)
    if units == 0:
        positions[symbol] = None
        return False
    logger.info("[%s] disabled, but managing open position until it exits", symbol)
    return True


def process_pair(
    symbol: str,
    config: dict[str, Any],
    broker: Any,
    positions: dict[str, Position | None],
) -> Decision | None:
    """One loop's work for one pair. Any error skips the pair until next loop.

    Local state is left exactly as it was when something fails, so the bot
    never acts on information it couldn't get. Returns the decision, or None
    if the pair was skipped.
    """
    try:
        if not should_process(symbol, config, broker, positions):
            return None
        bars = broker.get_candles(
            symbol, config.get("lookback", DEFAULT_LOOKBACK), config.get("granularity", "M5")
        )
        if bars.empty:
            logger.warning("[%s] no candles received; skipping this loop", symbol)
            return None
        bars = strat.calculate_indicators(bars, symbol, config)
        return handle_symbol(symbol, config, bars, broker, positions)
    except Exception:
        logger.exception("[%s] skipped this loop after an error", symbol)
        return None


def main_trade_loop(broker: OandaBroker | None = None) -> None:
    """Run forever: every 5 minutes, process each configured pair."""
    if broker is None:
        broker = OandaBroker.from_env()
    positions: dict[str, Position | None] = {sym: None for sym in PAIR_CONFIG}

    while True:
        if not is_market_open():
            logger.info("Outside trading hours. Sleeping %ss.", CLOSED_SLEEP_SECONDS)
            time.sleep(CLOSED_SLEEP_SECONDS)
            continue

        logger.info("Account balance: $%.2f", broker.get_balance())

        for symbol, cfg in PAIR_CONFIG.items():
            process_pair(symbol, cfg, broker, positions)

        logger.info("Sleeping %ss.", LOOP_SECONDS)
        time.sleep(LOOP_SECONDS)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    main_trade_loop()
