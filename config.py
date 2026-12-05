"""Load broker credentials from environment variables (or a local .env file).

Secrets never live in .py files. Copy ``.env.example`` to ``.env``, fill in your
values, and this module reads them at startup. Non-secret settings (pairs,
trading hours, strategy parameters) live in ``settings.py``.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

REQUIRED_VARS: tuple[str, ...] = ("OANDA_TOKEN", "OANDA_ACCOUNT_ID")

# This is an educational paper-trading project: only the practice environment
# is accepted. Allowing "live" should be a deliberate code change, not a typo
# in a .env file.
ALLOWED_ENVIRONMENTS: frozenset[str] = frozenset({"practice"})


class ConfigError(RuntimeError):
    """Raised when required configuration is missing or invalid."""


@dataclass(frozen=True)
class OandaCredentials:
    """OANDA connection settings.

    ``token`` is excluded from ``repr`` so that logging or printing this object
    can never leak the secret.
    """

    token: str = field(repr=False)
    account_id: str
    environment: str = "practice"


def load_credentials(env: Mapping[str, str] | None = None) -> OandaCredentials:
    """Read and validate OANDA credentials.

    Args:
        env: Mapping to read variables from. ``None`` (the default) loads a
            ``.env`` file if one exists and then reads ``os.environ``. Tests
            pass a plain dict instead, so they never touch real secrets.

    Returns:
        Validated, immutable credentials.

    Raises:
        ConfigError: If a required variable is missing or blank, or if the
            environment is not an allowed value. The message names the
            variable but never includes its value.
    """
    if env is None:
        # Imported lazily so tests that pass `env` don't need python-dotenv.
        from dotenv import load_dotenv

        load_dotenv()  # does not override variables already set in the shell
        env = os.environ

    missing = [name for name in REQUIRED_VARS if not env.get(name, "").strip()]
    if missing:
        raise ConfigError(
            f"Missing required environment variable(s): {', '.join(missing)}. "
            "Copy .env.example to .env and fill them in."
        )

    environment = env.get("OANDA_ENV", "practice").strip().lower() or "practice"
    if environment not in ALLOWED_ENVIRONMENTS:
        raise ConfigError(
            f"OANDA_ENV={environment!r} is not allowed. This project only runs "
            f"against: {', '.join(sorted(ALLOWED_ENVIRONMENTS))}."
        )

    creds = OandaCredentials(
        token=env["OANDA_TOKEN"].strip(),
        account_id=env["OANDA_ACCOUNT_ID"].strip(),
        environment=environment,
    )
    logger.info("Loaded OANDA credentials for %s environment", creds.environment)
    return creds
