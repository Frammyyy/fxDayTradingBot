"""Tests for config.load_credentials.

Every test passes an explicit dict as `env`, so no test reads your real .env
or shell environment.
"""

import logging

import pytest

from config import ConfigError, OandaCredentials, load_credentials

FAKE_TOKEN = "fake-token-should-never-appear-in-output"
VALID_ENV = {"OANDA_TOKEN": FAKE_TOKEN, "OANDA_ACCOUNT_ID": "101-001-0000000-001"}


def test_loads_valid_credentials_and_defaults_to_practice():
    creds = load_credentials(dict(VALID_ENV))
    assert creds == OandaCredentials(
        token=FAKE_TOKEN, account_id="101-001-0000000-001", environment="practice"
    )


def test_strips_surrounding_whitespace():
    env = {"OANDA_TOKEN": f"  {FAKE_TOKEN}\n", "OANDA_ACCOUNT_ID": " abc "}
    creds = load_credentials(env)
    assert creds.token == FAKE_TOKEN
    assert creds.account_id == "abc"


@pytest.mark.parametrize("missing", ["OANDA_TOKEN", "OANDA_ACCOUNT_ID"])
def test_missing_variable_raises_and_names_it(missing):
    env = {k: v for k, v in VALID_ENV.items() if k != missing}
    with pytest.raises(ConfigError, match=missing):
        load_credentials(env)


@pytest.mark.parametrize("blank", ["", "   ", "\n"])
def test_blank_value_counts_as_missing(blank):
    # `OANDA_TOKEN=` with nothing after it is the easiest mistake to make
    # after copying .env.example.
    env = {**VALID_ENV, "OANDA_TOKEN": blank}
    with pytest.raises(ConfigError, match="OANDA_TOKEN"):
        load_credentials(env)


def test_reports_all_missing_variables_at_once():
    with pytest.raises(ConfigError) as exc:
        load_credentials({})
    assert "OANDA_TOKEN" in str(exc.value)
    assert "OANDA_ACCOUNT_ID" in str(exc.value)


@pytest.mark.parametrize("value", ["live", "LIVE", "prod", "practise"])
def test_rejects_non_practice_environment(value):
    env = {**VALID_ENV, "OANDA_ENV": value}
    with pytest.raises(ConfigError, match="not allowed"):
        load_credentials(env)


@pytest.mark.parametrize("value", ["practice", "PRACTICE", " practice ", ""])
def test_accepts_practice_case_insensitively(value):
    env = {**VALID_ENV, "OANDA_ENV": value}
    assert load_credentials(env).environment == "practice"


def test_token_never_appears_in_repr_or_str():
    creds = load_credentials(dict(VALID_ENV))
    assert FAKE_TOKEN not in repr(creds)
    assert FAKE_TOKEN not in str(creds)


def test_token_never_appears_in_logs(caplog):
    with caplog.at_level(logging.DEBUG):
        load_credentials(dict(VALID_ENV))
    assert caplog.records, "expected an info log on successful load"
    assert FAKE_TOKEN not in caplog.text


def test_error_message_never_contains_a_value():
    # Account ID present, token missing: the error must not echo what was given.
    env = {"OANDA_ACCOUNT_ID": "secret-ish-account-id"}
    with pytest.raises(ConfigError) as exc:
        load_credentials(env)
    assert "secret-ish-account-id" not in str(exc.value)


def test_credentials_are_immutable():
    creds = load_credentials(dict(VALID_ENV))
    with pytest.raises(AttributeError):
        creds.token = "changed"  # type: ignore[misc]
