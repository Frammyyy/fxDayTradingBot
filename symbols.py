"""Currency-pair names.

The whole bot uses OANDA-style names ("EUR_USD"). Other data sources need
other formats; convert only at the edge where you call them.
"""

from __future__ import annotations

import re

# Two 3-letter ISO currency codes joined by one underscore, e.g. "EUR_USD".
_PAIR_RE = re.compile(r"([A-Za-z]{3})_([A-Za-z]{3})")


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
    # fullmatch, not match/search: the WHOLE string must fit the pattern.
    # re.match("...$") would still accept a trailing newline ("EUR_USD\n").
    m = _PAIR_RE.fullmatch(symbol)
    if m is None:
        raise ValueError(
            f"Invalid pair name {symbol!r}: expected OANDA format like 'EUR_USD'"
        )
    base, quote = m.groups()
    return base.upper(), quote.upper()


def to_yfinance(symbol: str) -> str:
    """Convert an OANDA pair name to a yfinance FX ticker: "EUR_USD" -> "EURUSD=X"."""
    base, quote = split_pair(symbol)
    return f"{base}{quote}=X"


def quote_currency(symbol: str) -> str:
    """Return the quote (second) currency of a pair: "USD_CAD" -> "CAD"."""
    return split_pair(symbol)[1]


def pip_size(symbol: str) -> float:
    """Price size of one pip: 0.01 for yen-quoted pairs, else 0.0001."""
    return 0.01 if quote_currency(symbol) == "JPY" else 0.0001
