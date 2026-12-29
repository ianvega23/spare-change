"""Store and read encrypted tokens by name."""
from __future__ import annotations

from . import crypto
from .models import AuditEvent, StoredToken


def put(name: str, value: str) -> None:
    StoredToken.objects.update_or_create(name=name, defaults={"ciphertext": crypto.encrypt(f"token:{name}", value)})
    AuditEvent.objects.create(kind=f"{name}_connected")


def get(name: str) -> str | None:
    row = StoredToken.objects.filter(name=name).first()
    return None if row is None else crypto.decrypt(f"token:{name}", row.ciphertext)


def delete(name: str) -> bool:
    deleted, _ = StoredToken.objects.filter(name=name).delete()
    if deleted:
        AuditEvent.objects.create(kind=f"{name}_disconnected")
    return bool(deleted)
