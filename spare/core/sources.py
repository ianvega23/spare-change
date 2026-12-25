"""Build the configured bank source from config plus secrets in environment variables."""
from __future__ import annotations

import os

from .bank import Bank
from .bank_plaid import PlaidBank
from .config import Config

PLAID_ENV = ("PLAID_CLIENT_ID", "PLAID_SECRET", "PLAID_ACCESS_TOKEN")


def _env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise SystemExit(f"{name} isn't set.")
    return value


def bank_from_env(cfg: Config) -> Bank:
    """Plaid is the only bank source (config.load refuses anything else)."""
    return PlaidBank(_env("PLAID_CLIENT_ID"), _env("PLAID_SECRET"), _env("PLAID_ACCESS_TOKEN"),
                     environment="sandbox" if cfg.bank_environment == "sandbox" else "production",
                     account_id=cfg.bank_account_id or None)
