"""Phase 7 of ADR 0012: encrypted backups and restore. Offline."""
from __future__ import annotations

import base64
import io
import os
import shutil
import tarfile
import tempfile
from pathlib import Path

from django.core.management import CommandError, call_command
from django.test import TransactionTestCase, override_settings

from spare.core.state import State
from web import backup, crypto, tokens
from web.models import AuditEvent

KEY = base64.urlsafe_b64encode(os.urandom(32)).decode()


class Backups(TransactionTestCase):  # no wrapping transaction: SQLite's online backup waits for open ones
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / "state").mkdir()
        st = State(self.root / "state").ensure()
        st._write_json("targets.json", {"targets": {"VTI": 1.0}})
        (st.root / "ledger.jsonl").write_text('{"type":"roundup"}\n', encoding="utf-8")
        o = override_settings(STATE_DIR=str(self.root / "state"), BACKUP_DIR=str(self.root / "backups"), BACKUP_KEY=KEY)
        o.enable()
        self.addCleanup(o.disable)
        tokens.put("alpaca", '{"token": "secret-token", "env": "live"}')

    def test_backup_is_encrypted_and_restores(self):
        path = backup.make()
        blob = path.read_bytes()
        self.assertTrue(blob.startswith(backup.MAGIC))
        for text in (b"secret-token", b"roundup", b"VTI", b"SQLite format"):
            self.assertNotIn(text, blob)
        names = backup.restore(path, self.root / "restore")
        self.assertIn("db/app.sqlite3", names)
        self.assertIn("state/ledger.jsonl", names)
        self.assertIn("state/targets.json", names)
        self.assertEqual((self.root / "restore" / "state" / "ledger.jsonl").read_text(encoding="utf-8"), '{"type":"roundup"}\n')
        import sqlite3
        db = sqlite3.connect(self.root / "restore" / "db" / "app.sqlite3")
        try:
            kinds = {r[0] for r in db.execute("select kind from web_auditevent")}
            stored = db.execute("select ciphertext from web_storedtoken").fetchone()[0]
        finally:
            db.close()
        self.assertIn("alpaca_connected", kinds)
        self.assertNotIn(b"secret-token", bytes(stored))  # tokens stay encrypted with the token key inside the backup

    def test_wrong_key_damaged_file_and_live_folder_are_refused(self):
        path = backup.make()
        with override_settings(BACKUP_KEY=base64.urlsafe_b64encode(os.urandom(32)).decode()):
            with self.assertRaises(Exception):
                backup.restore(path, self.root / "r1")
        damaged = self.root / "damaged.bin"
        blob = bytearray(path.read_bytes())
        blob[-1] ^= 1
        damaged.write_bytes(bytes(blob))
        with self.assertRaises(Exception):
            backup.restore(damaged, self.root / "r2")
        with self.assertRaises(backup.BackupError):
            backup.restore(path, self.root / "state")  # never over the live data

    def test_hostile_archive_entries_are_refused(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            info = tarfile.TarInfo("../escape.txt")
            data = b"x"
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        bad = self.root / "bad.bin"
        bad.write_bytes(backup.encrypt(buf.getvalue()))
        with self.assertRaises(backup.BackupError):
            backup.restore(bad, self.root / "r3")
        self.assertFalse((self.root / "escape.txt").exists())

    def test_keeps_the_newest_30_and_needs_a_key(self):
        folder = self.root / "backups"
        folder.mkdir()
        for i in range(35):
            (folder / f"{backup.NAME_PREFIX}2026010{i:02d}.bin").write_bytes(b"old")
        backup.make()
        self.assertEqual(len(list(folder.glob("*.bin"))), 30)
        with override_settings(BACKUP_KEY=""):
            with self.assertRaises(CommandError):
                call_command("backup")
        with override_settings(BACKUP_DIR=""):
            with self.assertRaises(CommandError):
                call_command("backup")

    def test_refuses_a_backup_key_equal_to_the_token_key(self):
        from django.conf import settings
        with override_settings(BACKUP_KEY=settings.TOKEN_KEY):
            with self.assertRaises(backup.BackupError):
                backup.make()

    def test_sessions_are_left_out(self):
        from django.contrib.sessions.backends.db import SessionStore
        s = SessionStore()
        s["x"] = 1
        s.create()
        path = backup.make()
        backup.restore(path, self.root / "rs")
        import sqlite3
        db = sqlite3.connect(self.root / "rs" / "db" / "app.sqlite3")
        try:
            self.assertEqual(db.execute("select count(*) from django_session").fetchone()[0], 0)
        finally:
            db.close()

    def test_commands(self):
        out = io.StringIO()
        call_command("backup", stdout=out)
        name = out.getvalue().split()[-1]
        out = io.StringIO()
        call_command("restore_backup", str(self.root / "backups" / name), str(self.root / "r4"), stdout=out)
        self.assertIn("restored", out.getvalue())
        _ = (AuditEvent, crypto)
