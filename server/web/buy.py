"""The weekly buy for the hosted app (docs/adr/0012 phase 5).

Every money decision is spare.core.invest.run, unchanged: buy day, amount within the monthly cap, the split by
targets, every guard check, deterministic client_order_ids, no retried submit, reconciliation. This module only
decides whether orders may be real:

- Dry run unless the owner's live switch is on AND the Alpaca connection is a live account. In a dry run the broker
  handed to the engine cannot place an order at all (NoOrders), whatever the config says.
- The switch turns on only with a fresh authenticator code, after MIN_DRY_RUNS_BEFORE_LIVE dry runs that produced a
  plan, with a live Alpaca connection and valid targets. Turning it off needs no code.
- Pause (flags.json) stops everything. One writer at a time on the state folder (locks.state_lock).
"""
from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.db import transaction
from django.utils import timezone as djtz

from spare.core import config as config_mod
from spare.core import guard
from spare.core.bank import BankError
from spare.core.broker import BrokerAuthError, BrokerError
from spare.core.broker_alpaca import AlpacaBroker
from spare.core.invest import run as invest_run
from spare.core.state import State, StateError
from spare.jobs import load_config

from . import alpaca, crypto, notify, plaid, tokens, totp
from .locks import Busy, state_lock
from .models import AuditEvent, OwnerSecurity, SigninGuard, TradingSwitch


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


def check_code(user, code: str, *, refused_kind: str) -> str | None:
    """A fresh authenticator code for a money-affecting action. Shares sign-in's lockout and replay guard.
    Call inside transaction.atomic(). Returns None when the code is good, else a sentence."""
    guard_row, _ = SigninGuard.objects.select_for_update().get_or_create(pk=1)
    now = djtz.now()
    if guard_row.locked_until and guard_row.locked_until > now:
        return "Too many wrong codes. Wait 15 minutes, then try again."
    sec = OwnerSecurity.objects.select_for_update().filter(user=user).first()
    if sec is None:
        return "No authenticator is set up for this account."
    step = totp.verify(crypto.decrypt("totp", sec.totp_secret), code, last_step=sec.last_totp_step)
    if step is None:
        guard_row.failures += 1
        if guard_row.failures >= settings.SIGNIN_MAX_FAILURES:
            guard_row.locked_until = now + timedelta(seconds=settings.SIGNIN_LOCKOUT_SECONDS)
            guard_row.failures = 0
        guard_row.save()
        AuditEvent.objects.create(kind=refused_kind)
        return "That code did not work."
    guard_row.failures, guard_row.locked_until = 0, None
    guard_row.save()
    sec.last_totp_step = step
    sec.save(update_fields=["last_totp_step"])
    return None


def set_live(user, code: str) -> str | None:
    """Turn on real orders. Returns None on success, or a sentence saying why not."""
    blockers = live_blockers()
    if blockers:
        return " ".join(blockers)
    with transaction.atomic():
        problem = check_code(user, code, refused_kind="live_switch_refused")
        if problem:
            return problem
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
            live = live_for(conn)
            if st.paused():
                st.record_run("paused", day, ok=True)
                AuditEvent.objects.create(kind="buy_paused")
                return {"status": "paused"}
            try:
                cfg = dataclasses.replace(load_config(st), dry_run=not live, alpaca_env=conn["env"])
                broker = AlpacaBroker(oauth_token=conn["token"], env=conn["env"], allow_live=conn["env"] == "live",
                                      transport=alpaca.TRANSPORT, sleep=lambda s: alpaca.SLEEP(s))
                if not live:
                    broker = NoOrders(broker)
                result = invest_run(cfg, st.ledger(), bank, broker, st.targets(), config_mod.load_universe(), day)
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
    detail = {"dry_run": f"would buy: {plan}", "bought": f"bought: {plan}"}.get(result.status, result.status)
    AuditEvent.objects.create(kind=f"buy_{result.status}", detail=detail[:200])
    if result.status in ("bought", "dry_run", "invalid", "cash_short"):
        notify.send({"bought": "orders placed", "dry_run": "dry run", "invalid": "buy blocked by guardrails",
                     "cash_short": "not enough cash in Alpaca"}[result.status],
                    f"{day}: {detail}. Pot {_usd(result.pot_cents)}.")
    return {"status": result.status, "plan": dict(result.plan), "orders": len(result.orders),
            "pot_cents": result.pot_cents, "errors": list(result.errors)}


__all__ = ["run", "set_live", "set_dry_run", "set_paused", "paused", "is_live", "live_blockers", "NoOrders"]
