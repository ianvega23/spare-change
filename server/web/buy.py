"""The weekly buy for the hosted app (docs/adr/0012 phase 5).

Every money decision is spare.core.invest.run, unchanged: buy day, amount within the monthly cap, the split by
targets, every guard check, deterministic client_order_ids, no retried submit, reconciliation. This module only
decides whether orders may be real:

- Real orders only when the owner's live switch is on AND the Alpaca connection is a live account.
- A paper connection places practice orders in the paper account and records them in their own ledger file (ADR 0015).
  The real ledger is never used with a paper account.
- Anything else is a dry run: the broker handed to the engine cannot place an order at all (NoOrders), whatever the
  config says.
- The switch turns on only when the owner types the confirmation phrase (ADR 0013), after MIN_DRY_RUNS_BEFORE_LIVE dry runs that produced a
  plan, with a live Alpaca connection and valid targets. Turning it off needs nothing.
- Pause (flags.json) stops everything. One writer at a time on the state folder (locks.state_lock).
"""
from __future__ import annotations

import dataclasses
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone as djtz

from spare.core import config as config_mod
from spare.core import guard
from spare.core.bank import BankError
from spare.core.broker import BrokerAuthError, BrokerError
from spare.core.broker_alpaca import AlpacaBroker
from spare.core.invest import run as invest_run
from spare.core.ledger import Ledger
from spare.core.state import State, StateError
from spare.jobs import load_config

from . import alpaca, notify, plaid, tokens
from .locks import Busy, state_lock
from .models import AuditEvent, TradingSwitch


PRACTICE_LEDGER = "practice-ledger.jsonl"  # in the state folder, so it is backed up with the rest


class NoOrders:
    """Wraps a broker for dry runs: every read passes through, placing an order is impossible."""

    def __init__(self, inner):
        self._inner = inner

    def submit_notional_buy(self, *args, **kwargs):
        raise BrokerError("dry run: orders are switched off")

    def __getattr__(self, name):
        return getattr(self._inner, name)


def switch() -> TradingSwitch:
    row, _ = TradingSwitch.objects.get_or_create(pk=1)
    return row


def _last_id(*kinds: str) -> int:
    """The newest audit event id of these kinds (ids only grow, unlike clock readings, which can tie)."""
    row = AuditEvent.objects.filter(kind__in=kinds).order_by("-id").values_list("id", flat=True).first()
    return row or 0


def live_for(conn: dict | None) -> bool:
    """Real orders only when: the switch is on, its approval (live_on) came after the current Alpaca and bank
    connections were made, the Alpaca connection is a live account, and the bank is a production Plaid link."""
    row = switch()
    approved = _last_id("live_on")
    return bool(row.live and conn and conn.get("env") == "live" and settings.PLAID_ENV == "production"
                and plaid.stored() is not None and approved > _last_id("alpaca_connected", "plaid_connected"))


def is_live() -> bool:
    return live_for(alpaca.stored())


def order_mode(conn: dict | None) -> str | None:
    """"live" (real money), "paper" (practice orders in the paper account) or None (dry run, nothing is placed)."""
    if live_for(conn):
        return "live"
    return "paper" if conn and conn.get("env") == "paper" else None


def _practice_ledger(real: Ledger) -> Ledger:
    """Practice buys live in their own file, never in the real ledger. It starts from the real round-ups, copied in
    one direction only, so practice can neither spend real round-ups nor be mistaken for a real buy."""
    practice = Ledger(str(Path(settings.STATE_DIR) / PRACTICE_LEDGER))
    for e in missing_roundups(real.events, practice.events):
        practice.append(**e)
    return practice


def missing_roundups(real: list[dict], practice: list[dict]) -> list[dict]:
    seen = {e.get("txn_id") for e in practice if e["type"] == "roundup"}
    return [e for e in real if e["type"] == "roundup" and e["txn_id"] not in seen]


def dry_runs_with_plan() -> int:
    """Distinct days with a dry run that produced an order plan, after Alpaca was last connected (by event order)."""
    connected = _last_id("alpaca_connected")
    if not connected:
        return 0
    return len({e.at.date() for e in AuditEvent.objects.filter(kind="buy_dry_run", id__gt=connected)})


def state() -> State:
    return State(settings.STATE_DIR).ensure()


def paused() -> bool:
    return state().paused()


def set_paused(value: bool) -> None:
    s = state()
    with state_lock(settings.STATE_DIR):
        s._write_json("flags.json", {"paused": bool(value)})
    AuditEvent.objects.create(kind="paused" if value else "resumed")


def live_blockers() -> list[str]:
    """Why the live switch cannot be turned on yet (empty when it can)."""
    out = []
    conn = alpaca.stored()
    if not conn:
        out.append("Connect Alpaca first.")
    elif conn["env"] != "live":
        out.append("The Alpaca connection is a paper account. Connect your live account.")
    if not plaid.stored():
        out.append("Link your bank first.")
    elif settings.PLAID_ENV != "production":
        out.append("The bank link is Plaid's test bank (sandbox). Real orders need your real bank (production).")
    try:
        targets = state().targets()
        cfg = load_config(state())
        if not targets or guard.validate_targets(targets, config_mod.load_universe(), cfg.limits):
            out.append("Save valid targets first.")
    except (StateError, config_mod.ConfigError, ValueError):
        out.append("The settings or targets file is not valid.")
    need = settings.MIN_DRY_RUNS_BEFORE_LIVE
    seen = dry_runs_with_plan()
    if seen < need:
        out.append(f"Let dry runs show a plan on at least {need} different days first ({seen} so far).")
    return out


CONFIRM_LIVE = "turn on real orders"


def set_live(confirm: str) -> str | None:
    """Turn on real orders. Returns None on success, or a sentence saying why not.
    ADR 0013: no authenticator code; the owner types the phrase so a stray click cannot do it."""
    blockers = live_blockers()
    if blockers:
        return " ".join(blockers)
    if " ".join(confirm.lower().split()) != CONFIRM_LIVE:
        AuditEvent.objects.create(kind="live_switch_refused")
        return f'Type "{CONFIRM_LIVE}" to confirm.'
    with transaction.atomic():
        row = switch()
        row.live, row.changed_at = True, djtz.now()
        row.save()
        AuditEvent.objects.create(kind="live_on")
    notify.send("live orders are on", "Real orders are now switched on. You can switch them off on the Buy page.")
    return None


def set_dry_run() -> None:
    row = switch()
    row.live, row.changed_at = False, djtz.now()
    row.save()
    AuditEvent.objects.create(kind="live_off")


def _usd(cents: int) -> str:
    return f"${cents // 100:,}.{cents % 100:02d}"


def run(day: str | None = None) -> dict:
    """One run of the buy job (the timer calls this daily; the engine decides whether it is a buy day)."""
    day = day or datetime.now(timezone.utc).date().isoformat()
    st = state()
    if alpaca.stored() is None or plaid.bank() is None:
        AuditEvent.objects.create(kind="buy_skipped", detail="connect Alpaca and link the bank first")
        return {"status": "not_connected"}
    try:
        with state_lock(settings.STATE_DIR):
            # Everything that decides "real or dry run" is read once, here, inside the lock.
            conn, bank = alpaca.stored(), plaid.bank()
            if conn is None or bank is None:
                return {"status": "not_connected"}
            mode = order_mode(conn)
            if st.paused():
                st.record_run("paused", day, ok=True)
                AuditEvent.objects.create(kind="buy_paused")
                return {"status": "paused"}
            try:
                cfg = dataclasses.replace(load_config(st), dry_run=mode is None, alpaca_env=conn["env"])
                broker = AlpacaBroker(oauth_token=conn.get("token"), key_id=conn.get("key_id", ""),
                                      secret_key=conn.get("secret_key", ""), env=conn["env"], allow_live=conn["env"] == "live",
                                      transport=alpaca.TRANSPORT, sleep=lambda s: alpaca.SLEEP(s))
                if mode is None:
                    broker = NoOrders(broker)
                ledger = _practice_ledger(st.ledger()) if mode == "paper" else st.ledger()
                result = invest_run(cfg, ledger, bank, broker, st.targets(), config_mod.load_universe(), day)
            except BrokerAuthError:
                st.record_run("error", day, ok=False)
                tokens.delete("alpaca")  # also turns real orders off
                AuditEvent.objects.create(kind="alpaca_refused", detail="token removed; connect again")
                notify.send("buy stopped", "Alpaca no longer accepts the connection. Connect again on the Alpaca page. "
                            "If this happened during a buy, some orders may have been placed; the next run checks.")
                return {"status": "alpaca_refused"}
            except Exception as e:  # anything else: record it, never a traceback without a trace
                st.record_run("error", day, ok=False)
                AuditEvent.objects.create(kind="buy_failed", detail=type(e).__name__[:60])
                notify.send("buy run failed", "The buy run stopped with an error. Some orders may have been placed "
                            "before it stopped; the next run checks Alpaca and records them. Do not buy by hand first.")
                return {"status": "error"}
            st.record_run(result.status, day, ok=result.status != "invalid")
    except Busy:
        return {"status": "busy"}
    plan = ", ".join(f"{s} {_usd(c)}" for s, c in sorted(result.plan.items()))
    detail = {"dry_run": f"would buy: {plan}", "bought": f"{'practice buy (paper money)' if mode == 'paper' else 'bought'}: {plan}"}.get(result.status, result.status)
    AuditEvent.objects.create(kind=f"buy_{result.status}", detail=detail[:200])
    if result.status in ("bought", "dry_run", "invalid", "cash_short"):
        notify.send({"bought": "practice orders placed" if mode == "paper" else "orders placed", "dry_run": "dry run", "invalid": "buy blocked by guardrails",
                     "cash_short": "not enough cash in your paper account" if mode == "paper" else "not enough cash in Alpaca"}[result.status],
                    f"{day}: {detail}. Pot {_usd(result.pot_cents)}.")
    return {"status": result.status, "mode": mode, "plan": dict(result.plan), "orders": len(result.orders),
            "pot_cents": result.pot_cents, "errors": list(result.errors)}


__all__ = ["run", "set_live", "set_dry_run", "set_paused", "paused", "is_live", "order_mode", "live_blockers", "NoOrders"]
