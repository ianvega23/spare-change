"""Plaid Link and the daily round-up sync for the hosted app (docs/adr/0012 phase 4).

Link: the server asks Plaid for a one-time link token; Plaid's own Link window (Plaid's script, on the bank page
only) hands back a short-lived public token; the server exchanges it for the long-lived access token and stores
it encrypted. Only the transactions product is requested. Sync: the existing PlaidBank adapter reads posted
purchases and spare.core.invest.collect_roundups records round-ups in the state folder, exactly as the invest
job always has. Nothing here moves money.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from django.conf import settings

from spare import enroll_plaid
from spare.core.bank import BankError, RelinkNeeded
from spare.core.bank_plaid import PlaidBank
from spare.core.http import make_transport
from spare.core.invest import collect_roundups
from spare.core.state import State
from spare.jobs import load_config

from . import tokens
from .locks import Busy, state_lock
from .models import AuditEvent

TRANSPORT = make_transport(timeout=20)  # tests replace this
SLEEP = __import__("time").sleep
PUBLIC_TOKEN_RE = re.compile(r"public-(sandbox|production)-[A-Za-z0-9-]{8,100}")
ACCOUNT_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


class LinkError(Exception):
    """A plain sentence for the owner. Never carries a token or secret."""


def configured() -> bool:
    return bool(settings.PLAID_CLIENT_ID and settings.PLAID_SECRET)


def _raw() -> dict | None:
    """The stored bank link, whatever environment it was made in. None if absent or unreadable."""
    try:
        raw = tokens.get("plaid")
        data = None if raw is None else json.loads(raw)
    except Exception:
        AuditEvent.objects.create(kind="bank_token_unreadable", detail="link again (key changed or data damaged)")
        return None
    return data if isinstance(data, dict) and isinstance(data.get("access_token"), str) else None


def stored() -> dict | None:
    data = _raw()
    return data if data and data.get("env") == settings.PLAID_ENV else None


def _remove_at_plaid(conn: dict) -> None:
    env = conn.get("env") if conn.get("env") in ("sandbox", "production") else settings.PLAID_ENV
    try:
        enroll_plaid._post(TRANSPORT, env, "/item/remove", {"client_id": settings.PLAID_CLIENT_ID,
                                                            "secret": settings.PLAID_SECRET,
                                                            "access_token": conn["access_token"]})
    except (enroll_plaid.PlaidError, ValueError):
        AuditEvent.objects.create(kind="bank_remove_failed", detail="forgotten here; remove it in Plaid too")


def link_token(relink: bool = False) -> str:
    existing = stored() if relink else None
    try:
        return enroll_plaid.link_token(settings.PLAID_CLIENT_ID, settings.PLAID_SECRET, environment=settings.PLAID_ENV,
                                       access_token=existing["access_token"] if existing else None,
                                       transport=TRANSPORT)
    except (enroll_plaid.PlaidError, KeyError, ValueError) as e:
        raise LinkError("Plaid would not start linking. Check the Plaid settings on the server.") from e


def _clean_accounts(raw) -> list[dict]:
    out = []
    for a in raw if isinstance(raw, list) else []:
        if not isinstance(a, dict) or not isinstance(a.get("id"), str) or not ACCOUNT_ID_RE.fullmatch(a["id"]):
            continue
        out.append({"id": a["id"], "name": str(a.get("name") or "")[:40], "mask": str(a.get("mask") or "")[:4],
                    "subtype": str(a.get("subtype") or "")[:20]})
    return out[:10]


def finish(payload) -> dict:
    """Exchange the public token (new link) or keep the existing access token (relink), then store."""
    if not isinstance(payload, dict):
        raise LinkError("Plaid sent nothing usable. Try again.")
    public = payload.get("public_token")
    if not isinstance(public, str) or not PUBLIC_TOKEN_RE.fullmatch(public):
        raise LinkError("That does not look like a Plaid token. Try again.")
    existing = stored()
    accounts = _clean_accounts(payload.get("accounts"))
    institution = str(payload.get("institution") or "")[:60]
    if payload.get("relink") is True and existing:
        # Relink keeps the same bank login, the same chosen accounts and the bank name. Plaid's update mode often
        # sends no accounts; only a non-empty choice among the accounts already stored may narrow it.
        access, item_id = existing["access_token"], existing.get("item_id")
        known = {a["id"]: a for a in existing.get("accounts") or []}
        chosen = [known[a["id"]] for a in accounts if a["id"] in known]
        accounts = chosen if chosen and len(chosen) == len(accounts) else list(known.values())
        institution = existing.get("institution") or institution
    else:
        try:
            data = enroll_plaid._post(TRANSPORT, settings.PLAID_ENV, "/item/public_token/exchange",
                                      {"client_id": settings.PLAID_CLIENT_ID, "secret": settings.PLAID_SECRET,
                                       "public_token": public})
        except (enroll_plaid.PlaidError, ValueError) as e:
            raise LinkError("Plaid did not accept the link. Try again.") from e
        access, item_id = data.get("access_token"), data.get("item_id")
        if not isinstance(access, str) or not access.startswith("access-") or len(access) > 200:
            raise LinkError("Plaid sent an answer the app does not understand.")
        old = _raw()
        if old is not None and old["access_token"] != access:
            _remove_at_plaid(old)  # a new link replaces the old one: revoke the old login at Plaid first
    tokens.put("plaid", json.dumps({"access_token": access, "item_id": item_id if isinstance(item_id, str) else None,
                                    "env": settings.PLAID_ENV, "institution": institution, "accounts": accounts}))
    AuditEvent.objects.create(kind="bank_linked", detail=f"{institution or 'bank'}, {len(accounts)} account(s)")
    return {"institution": institution, "accounts": accounts}


def bank() -> PlaidBank | None:
    conn = stored()
    if conn is None:
        return None
    accounts = conn.get("accounts") or []
    account_id = accounts[0]["id"] if len(accounts) == 1 else None  # one chosen account: only that one
    return PlaidBank(settings.PLAID_CLIENT_ID, settings.PLAID_SECRET, conn["access_token"],
                     environment=settings.PLAID_ENV, account_id=account_id, transport=TRANSPORT,
                     sleep=lambda seconds: SLEEP(seconds))


def sync(day: str | None = None) -> dict:
    """Record new posted purchases as round-ups. Safe to run any number of times (txn ids are deduplicated)."""
    day = day or datetime.now(timezone.utc).date().isoformat()
    b = bank()
    if b is None:
        return {"ok": False, "reason": "not_linked"}
    state = State(settings.STATE_DIR).ensure()
    try:
        with state_lock(settings.STATE_DIR):  # one writer at a time: the timer, Sync now and the buy job
            cfg = load_config(state)
            added = collect_roundups(state.ledger(), b, cfg, day)
    except Busy:
        return {"ok": False, "reason": "busy"}
    except RelinkNeeded:
        AuditEvent.objects.create(kind="bank_relink_needed")
        return {"ok": False, "reason": "relink"}
    except (BankError, ValueError, KeyError, TypeError) as e:
        AuditEvent.objects.create(kind="bank_sync_failed", detail=type(e).__name__)
        return {"ok": False, "reason": "failed"}
    AuditEvent.objects.create(kind="bank_sync", detail=f"{added} new round-up(s)")
    return {"ok": True, "added": added}


def unlink() -> bool:
    """Tell Plaid to remove the item (this revokes the access token), then forget it here. Trial slots are not
    given back by removal either way, so revoking costs nothing and leaves no live bank token anywhere."""
    conn = _raw()  # whatever environment it was made in
    if conn is not None:
        _remove_at_plaid(conn)
    return tokens.delete("plaid")
