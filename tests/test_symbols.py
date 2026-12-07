"""Spec for symbols.split_pair (yours to write) and the helpers built on it."""

import pytest

from symbols import quote_currency, split_pair, to_yfinance


# --- split_pair: valid input ---------------------------------------------

@pytest.mark.parametrize(
    ("symbol", "expected"),
    [
        ("EUR_USD", ("EUR", "USD")),
        ("USD_CAD", ("USD", "CAD")),
        ("GBP_JPY", ("GBP", "JPY")),
        ("eur_usd", ("EUR", "USD")),  # lower case is accepted...
        ("Eur_Usd", ("EUR", "USD")),  # ...and returned upper case
    ],
)
def test_split_pair_valid(symbol, expected):
    assert split_pair(symbol) == expected


# --- split_pair: invalid input must raise ValueError ----------------------

@pytest.mark.parametrize(
    "symbol",
    [
        "",            # empty
        "EURUSD",      # no separator
        "EUR-USD",     # wrong separator
        "EURUSD=X",    # yfinance format, not OANDA
        "EUR_US",      # quote too short
        "EURO_USD",    # base too long
        "EUR_USD_X",   # too many parts
        "_USD",        # missing base
        "EUR_",        # missing quote
        "EU1_USD",     # digits are not currency codes
        " EUR_USD",    # leading space: don't silently fix typos in config
        "EUR_USD\n",   # trailing newline: re.match with "$" would wrongly accept this
    ],
)
def test_split_pair_invalid_raises(symbol):
    with pytest.raises(ValueError):
        split_pair(symbol)


def test_split_pair_error_message_names_the_bad_symbol():
    with pytest.raises(ValueError, match="EURUSD"):
        split_pair("EURUSD")


# --- helpers built on split_pair -------------------------------------------

def test_to_yfinance():
    assert to_yfinance("EUR_USD") == "EURUSD=X"
    assert to_yfinance("usd_cad") == "USDCAD=X"


def test_to_yfinance_rejects_bad_input():
    with pytest.raises(ValueError):
        to_yfinance("EURUSD=X")


def test_quote_currency():
    assert quote_currency("EUR_USD") == "USD"
    assert quote_currency("USD_CAD") == "CAD"
