"""Store and read encrypted tokens by name."""
from __future__ import annotations

from . import crypto
from .models import AuditEvent, StoredToken, TradingSwitch


def _switch_off(reason: str) -> None:
    """Any change to the broker or bank connection turns real orders off; the owner re-approves with a code."""
    row = TradingSwitch.objects.filter(pk=1, live=True).first()
    if row is not None:
        from django.utils import timezone
        row.live, row.changed_at = False, timezone.now()
        row.save()
        AuditEvent.objects.create(kind="live_off", detail=reason)


def put(name: str, value: str) -> None:
    _switch_off(f"{name} connection changed")
    StoredToken.objects.update_or_create(name=name, defaults={"ciphertext": crypto.encrypt(f"token:{name}", value)})
    AuditEvent.objects.create(kind=f"{name}_connected")


def get(name: str) -> str | None:
    row = StoredToken.objects.filter(name=name).first()
    return None if row is None else crypto.decrypt(f"token:{name}", row.ciphertext)


def delete(name: str) -> bool:
    deleted, _ = StoredToken.objects.filter(name=name).delete()
    if deleted:
        _switch_off(f"{name} disconnected")
        AuditEvent.objects.create(kind=f"{name}_disconnected")
    return bool(deleted)
