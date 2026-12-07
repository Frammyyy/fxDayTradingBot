"""Currency-pair names.

The whole bot uses OANDA-style names ("EUR_USD"). Other data sources need
other formats; convert only at the edge where you call them.
"""

from __future__ import annotations


def split_pair(symbol: str) -> tuple[str, str]:
    """Split an OANDA-style pair name into (base, quote) currency codes.

    Accepts lower or mixed case and returns upper case.

    Examples:
        split_pair("EUR_USD") -> ("EUR", "USD")
        split_pair("usd_cad") -> ("USD", "CAD")

    Raises:
        ValueError: if ``symbol`` is not two 3-letter codes joined by one
            underscore, e.g. "EURUSD", "EUR-USD", "EUR_US", "EUR_USD_X", "".
    """
    # TODO(you): write this. The tests in tests/test_symbols.py are the spec.
    raise NotImplementedError("split_pair is yours to write")


def to_yfinance(symbol: str) -> str:
    """Convert an OANDA pair name to a yfinance FX ticker: "EUR_USD" -> "EURUSD=X"."""
    base, quote = split_pair(symbol)
    return f"{base}{quote}=X"


def quote_currency(symbol: str) -> str:
    """Return the quote (second) currency of a pair: "USD_CAD" -> "CAD"."""
    return split_pair(symbol)[1]
