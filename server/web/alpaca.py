"""Alpaca Connect (OAuth 2.0 authorization code flow) for the owner's own account, docs/adr/0012.

Connect: a POST from a signed-in session makes a single-use random `state`, keeps it in the session with the
time, and redirects to Alpaca. Callback: the `state` must match (constant-time) and be under 10 minutes old;
then the code is exchanged server-side (the client secret never reaches the browser), the token is tried on
GET /v2/account, and only then stored, encrypted, with the environment it is for.

Paper keys (docs/adr/0014): while Connect is unavailable, a paper account can be connected with its own API keys.
They are tried on the paper address first, stored encrypted the same way, and never accepted for a live account.
"""
from __future__ import annotations

import json
import re
import secrets
import time
import urllib.parse

from django.conf import settings

from spare.core.broker import BrokerAuthError, BrokerError
from spare.core.broker_alpaca import AlpacaBroker, dollars_to_cents
from spare.core.http import NetworkError, make_transport

from . import tokens
from .models import AuditEvent

AUTHORIZE_URL = "https://app.alpaca.markets/oauth/authorize"
TOKEN_URL = "https://api.alpaca.markets/oauth/token"
SCOPE = "trading"
STATE_TTL_S = 600
SESSION_KEY = "alpaca_oauth"
TOKEN_RE = re.compile(r"[A-Za-z0-9._~+/=-]{1,4096}")  # RFC 6750 bearer token characters
KEY_RE = re.compile(r"[A-Za-z0-9]{8,128}")  # an Alpaca API key id or secret
TRANSPORT = make_transport(timeout=15)  # tests replace this
SLEEP = time.sleep                      # retry back-off; tests replace this


class ConnectError(Exception):
    """A plain sentence for the owner. Never carries a token, code or secret."""


def configured() -> bool:
    return bool(settings.ALPACA_CLIENT_ID and settings.ALPACA_CLIENT_SECRET and settings.ALPACA_REDIRECT_URI)


def authorize_url(session) -> str:
    state = secrets.token_urlsafe(32)
    session[SESSION_KEY] = {"state": state, "at": time.time(), "env": settings.ALPACA_ENV}
    query = urllib.parse.urlencode({"response_type": "code", "client_id": settings.ALPACA_CLIENT_ID,
                                    "redirect_uri": settings.ALPACA_REDIRECT_URI, "state": state,
                                    "scope": SCOPE, "env": settings.ALPACA_ENV})
    return f"{AUTHORIZE_URL}?{query}"


def check_state(session, returned: str) -> str:
    """The environment the Connect was started for, if the state matches; else ConnectError."""
    saved = session.pop(SESSION_KEY, None)  # single use, whatever happens next
    if not isinstance(saved, dict) or not isinstance(returned, str) or not returned:
        raise ConnectError("That Alpaca answer did not match a Connect started here. Start again.")
    if not secrets.compare_digest(saved.get("state", ""), returned):
        raise ConnectError("That Alpaca answer did not match a Connect started here. Start again.")
    if time.time() - float(saved.get("at", 0)) > STATE_TTL_S:
        raise ConnectError("The Connect took longer than 10 minutes. Start again.")
    if saved.get("env") not in ("paper", "live") or saved["env"] != settings.ALPACA_ENV:
        raise ConnectError("The server's Alpaca setting changed during the Connect. Start again.")
    return saved["env"]


def exchange(code: str) -> str:
    if not isinstance(code, str) or not code or len(code) > 2048:
        raise ConnectError("Alpaca did not send a usable code. Start again.")
    body = urllib.parse.urlencode({"grant_type": "authorization_code", "code": code,
                                   "client_id": settings.ALPACA_CLIENT_ID,
                                   "client_secret": settings.ALPACA_CLIENT_SECRET,
                                   "redirect_uri": settings.ALPACA_REDIRECT_URI}).encode()
    try:
        resp = TRANSPORT("POST", TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded",
                                             "Accept": "application/json", "User-Agent": "spare-change"}, body)
    except NetworkError as e:
        raise ConnectError("Could not reach Alpaca. Try again in a minute.") from e
    if resp.status != 200:
        raise ConnectError("Alpaca did not accept the Connect. Start again.")
    try:
        data = json.loads(resp.body)
    except ValueError as e:
        raise ConnectError("Alpaca sent an answer the app does not understand.") from e
    token = data.get("access_token") if isinstance(data, dict) else None
    if not isinstance(token, str) or not TOKEN_RE.fullmatch(token) or str(data.get("token_type", "")).lower() != "bearer":
        raise ConnectError("Alpaca sent an answer the app does not understand.")
    if SCOPE not in str(data.get("scope", "")).split():
        raise ConnectError("The Connect did not include trading permission. Start again and allow trading.")
    return token


class ReadOnlyAlpaca:
    """The only Alpaca handle the app has until the dry-run and live switch exist (ADR 0012 phase 5): it can
    read the account and positions and nothing else. A test fails if app code calls the order method."""

    def __init__(self, token: str | None, env: str, key_id: str = "", secret_key: str = ""):
        self._b = AlpacaBroker(oauth_token=token, key_id=key_id, secret_key=secret_key, env=env,
                               allow_live=env == "live", transport=TRANSPORT, sleep=lambda seconds: SLEEP(seconds))

    def account(self) -> dict:
        data = self._b.account()
        if not isinstance(data, dict):
            raise BrokerError("unexpected account answer from Alpaca")
        return data

    def positions_cents(self) -> dict[str, int]:
        return self._b.positions_cents()


def broker(token: str, env: str) -> ReadOnlyAlpaca:
    return ReadOnlyAlpaca(token, env)


def finish(session, state: str, code: str) -> dict:
    env = check_state(session, state)
    token = exchange(code)
    try:
        account = broker(token, env).account()
    except (BrokerError, ValueError, TypeError, AttributeError) as e:  # odd answers included (bad JSON is a ValueError)
        raise ConnectError("Alpaca gave a token, but it did not open the account. Start again.") from e
    tokens.put("alpaca", json.dumps({"token": token, "env": env}))
    AuditEvent.objects.create(kind="alpaca_account", detail=f"{env}, status {str(account.get('status', '?'))[:20]}")
    return account


def connect_paper_keys(key_id: str, secret_key: str) -> None:
    """Connect a paper account with its own API keys. Nothing is stored unless Alpaca's paper address accepts them."""
    if settings.ALPACA_ENV != "paper":
        raise ConnectError("API keys are for a paper account only. This server is set to live.")
    key_id, secret_key = key_id.strip(), secret_key.strip()
    if not KEY_RE.fullmatch(key_id) or not KEY_RE.fullmatch(secret_key):
        raise ConnectError("Those do not look like Alpaca keys. Copy the key and the secret again.")
    try:
        account = ReadOnlyAlpaca(None, "paper", key_id, secret_key).account()
    except BrokerAuthError as e:
        raise ConnectError("Alpaca did not accept those keys. Check that they are from your paper account.") from e
    except (BrokerError, ValueError, TypeError, AttributeError) as e:
        raise ConnectError("Alpaca could not be checked just now. Nothing was saved. Try again in a minute.") from e
    tokens.put("alpaca", json.dumps({"key_id": key_id, "secret_key": secret_key, "env": "paper"}))
    AuditEvent.objects.create(kind="alpaca_account", detail=f"paper keys, status {str(account.get('status', '?'))[:20]}")


def _usable(data) -> bool:
    if not isinstance(data, dict):
        return False
    if data.get("token"):
        return data.get("env") in ("paper", "live")
    return data.get("env") == "paper" and bool(data.get("key_id") and data.get("secret_key"))  # keys: never live


def stored() -> dict | None:
    try:
        raw = tokens.get("alpaca")
        data = None if raw is None else json.loads(raw)
    except Exception:  # undecryptable (key changed) or corrupt: treat as not connected; the owner reconnects
        return None
    return data if _usable(data) else None


def summary() -> dict:
    """What the account page shows. A refused token is removed, so nothing keeps using it."""
    conn = stored()
    if conn is None:
        return {"connected": False}
    try:
        b = ReadOnlyAlpaca(conn.get("token"), conn["env"], conn.get("key_id", ""), conn.get("secret_key", ""))
        account = b.account()
        positions = b.positions_cents()
    except BrokerAuthError:
        tokens.delete("alpaca")
        AuditEvent.objects.create(kind="alpaca_refused", detail="token removed; connect again")
        return {"connected": False, "refused": True}
    except (BrokerError, ValueError, TypeError, AttributeError):  # unreachable, or an answer we cannot read
        return {"connected": True, "env": conn["env"], "unreachable": True}
    try:
        cash = dollars_to_cents(account.get("cash"))
    except (BrokerError, ValueError, TypeError):
        cash = None
    return {"connected": True, "env": conn["env"], "status": str(account.get("status", "Unknown"))[:20],
            "blocked": bool(account.get("trading_blocked") or account.get("account_blocked")),
            "cash_cents": cash, "positions": sorted(positions.items())}
