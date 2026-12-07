"""Test doubles shared by several test files."""

from __future__ import annotations


class FakeBroker:
    """In-memory stand-in for OandaBroker.

    Fills every market order at ``self.price``, which the test sets before
    each bar. Records every order so tests can assert on them.
    """

    def __init__(self, units: float = 0.0, avg_price: float = 0.0) -> None:
        self.units = units
        self.avg_price = avg_price
        self.price = 0.0
        self.orders: list[tuple[str, int]] = []

    def get_position(self, symbol: str) -> tuple[float, float]:
        return self.units, self.avg_price

    def submit_order(self, symbol: str, units: int) -> None:
        self.orders.append((symbol, units))
        if self.units == 0:
            self.avg_price = self.price
        self.units += units
        if self.units == 0:
            self.avg_price = 0.0


class TradeRecorder:
    """Callable that records trades instead of writing trade_log.csv."""

    def __init__(self) -> None:
        self.rows: list[dict] = []

    def __call__(self, trade_type, symbol, qty, price, reason) -> None:
        self.rows.append(
            {"trade_type": trade_type, "symbol": symbol, "qty": qty, "price": price, "reason": reason}
        )
