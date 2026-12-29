"""Encrypted backups of everything the app needs to be rebuilt (docs/adr/0012 phase 7).

One file per run: a tar.gz holding a consistent copy of the SQLite database (sqlite3's online backup API) and the
state folder (taken under the state lock), encrypted with AES-256-GCM under SPARE_BACKUP_KEY. The token key is
NOT in the backup: restoring needs both keys, which the owner keeps off the server.
"""
from __future__ import annotations

import base64
import io
import os
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.db import connection

from .locks import state_lock

MAGIC = b"SPAREBK1"
NAME_PREFIX = "spare-backup-"


class BackupError(Exception):
    pass


def _key() -> bytes:
    try:
        key = base64.urlsafe_b64decode(settings.BACKUP_KEY or "")
    except (ValueError, TypeError) as e:
        raise BackupError("SPARE_BACKUP_KEY is not urlsafe base64") from e
    if len(key) != 32:
        raise BackupError("SPARE_BACKUP_KEY must be set and decode to 32 bytes")
    if settings.BACKUP_KEY == settings.TOKEN_KEY:
        raise BackupError("SPARE_BACKUP_KEY must differ from SPARE_TOKEN_KEY")
    return key


def _archive() -> bytes:
    buf = io.BytesIO()
    with tempfile.TemporaryDirectory() as tmp:
        db_copy = Path(tmp) / "app.sqlite3"
        state = Path(settings.STATE_DIR)
        with state_lock(settings.STATE_DIR, wait_s=120):  # database and state copied at one moment
            connection.ensure_connection()
            dest = sqlite3.connect(db_copy)
            try:
                connection.connection.backup(dest)  # consistent even while the app runs
                dest.execute("DELETE FROM django_session")  # live sign-ins never leave the server
                dest.commit()
            finally:
                dest.close()
            files = [p for p in sorted(state.rglob("*")) if p.is_file() and not p.is_symlink() and p.name != ".lock"]
            with tarfile.open(fileobj=buf, mode="w:gz") as tar:
                tar.add(db_copy, arcname="db/app.sqlite3")
                for path in files:
                    tar.add(path, arcname=f"state/{path.relative_to(state).as_posix()}")
    return buf.getvalue()


def encrypt(data: bytes) -> bytes:
    nonce = os.urandom(12)
    return MAGIC + nonce + AESGCM(_key()).encrypt(nonce, data, MAGIC)


def decrypt(blob: bytes) -> bytes:
    if blob[:8] != MAGIC or len(blob) < 8 + 12 + 16:
        raise BackupError("not a Spare Change backup")
    return AESGCM(_key()).decrypt(blob[8:20], blob[20:], MAGIC)


def make() -> Path:
    if not settings.BACKUP_DIR:
        raise BackupError("SPARE_BACKUP_DIR is not set")
    folder = Path(settings.BACKUP_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    blob = encrypt(_archive())
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = folder / f"{NAME_PREFIX}{stamp}.bin"
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(blob)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    old = sorted(folder.glob(f"{NAME_PREFIX}*.bin"))[:-settings.BACKUP_KEEP]
    for p in old:
        p.unlink()
    return path


def restore(backup: Path, into: Path) -> list[str]:
    """Decrypt and unpack into a NEW folder (never over the live data). Returns the file names restored."""
    into = Path(into)
    if into.exists() and any(into.iterdir()):
        raise BackupError("restore into an empty or new folder, never over the live data")
    data = decrypt(Path(backup).read_bytes())
    names = []
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for member in tar.getmembers():
            if not member.isfile() or member.name.startswith("/") or ".." in Path(member.name).parts:
                raise BackupError("unexpected entry in the backup")
            names.append(member.name)
        tar.extractall(into, filter="data")
    return names
