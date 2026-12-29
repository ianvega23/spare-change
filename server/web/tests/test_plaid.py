"""Phase 4 of ADR 0012: Plaid Link and the round-up sync, against a fake Plaid. Offline."""
from __future__ import annotations

import json
import shutil
import tempfile
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase, override_settings

from spare.core.http import Response
from spare.core.state import State
from web import plaid, tokens
from web.models import AuditEvent, StoredToken

ACCESS = "access-sandbox-1234abcd-5678"
PUBLIC = "public-sandbox-abcdef12-3456"
SECRET = "plaid-secret-shh"


class FakePlaid:
    def __init__(self):
        self.calls = []
        self.transactions = [
            {"transaction_id": "t1", "date": "2026-12-01", "name": "Coffee Shop", "amount": 4.25, "pending": False},
            {"transaction_id": "t2", "date": "2026-12-02", "name": "Grocer", "amount": 23.10, "pending": False},
            {"transaction_id": "t3", "date": "2026-12-03", "name": "Still pending", "amount": 9.50, "pending": True},
            {"transaction_id": "t4", "date": "2026-12-03", "name": "Refund", "amount": -5.00, "pending": False},
        ]
        self.errors = {}

    def __call__(self, method, url, headers, body):
        path = url.split("plaid.com", 1)[1]
        data = json.loads(body)
        self.calls.append((path, data))
        if path in self.errors:
            return Response(400, json.dumps(self.errors[path]).encode(), {})
        replies = {
            "/link/token/create": {"link_token": "link-sandbox-xyz"},
            "/item/public_token/exchange": {"access_token": ACCESS, "item_id": "item-1"},
            "/transactions/get": {"transactions": self.transactions, "total_transactions": len(self.transactions)},
            "/item/remove": {"removed": True},
        }
        return Response(200, json.dumps(replies[path]).encode(), {})


@override_settings(PLAID_CLIENT_ID="client-id", PLAID_SECRET=SECRET, PLAID_ENV="sandbox")
class Bank(TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.state, True)
        self.override = override_settings(STATE_DIR=self.state)
        self.override.enable()
        self.addCleanup(self.override.disable)
        user = get_user_model().objects.create_user("owner", password="a long passphrase 123")
        self.c = Client(enforce_csrf_checks=True)
        self.c.force_login(user)
        self.fake = FakePlaid()
        self._orig = plaid.TRANSPORT
        plaid.TRANSPORT = self.fake
        self.addCleanup(setattr, plaid, "TRANSPORT", self._orig)

    def csrf(self):
        page = self.c.get("/bank/")
        return self.c.cookies["spare-csrf"].value, page

    def post_json(self, path, body, csrf=None):
        token = csrf if csrf is not None else self.csrf()[0]
        return self.c.post(path, json.dumps(body), content_type="application/json", HTTP_X_CSRFTOKEN=token)

    def link(self, accounts=None):
        r = self.post_json("/connect/bank/exchange", {"public_token": PUBLIC, "institution": "First Platypus Bank",
                                                      "accounts": accounts or [{"id": "acc1", "name": "Checking", "mask": "0000", "subtype": "checking"}]})
        self.assertEqual(r.status_code, 200, r.content)

    def form_post(self, path):
        token, _ = self.csrf()
        return self.c.post(path, {"csrfmiddlewaretoken": token})

    def test_csp_allows_plaid_on_the_bank_page_only(self):
        _, page = self.csrf()
        self.assertIn("script-src 'self' https://cdn.plaid.com/link/v2/stable/link-initialize.js;", page["Content-Security-Policy"])
        self.assertEqual(page["Cross-Origin-Opener-Policy"], "same-origin-allow-popups")
        self.assertEqual(self.c.get("/account/")["Cross-Origin-Opener-Policy"], "same-origin")
        self.assertIn("frame-src https://cdn.plaid.com", page["Content-Security-Policy"])
        self.assertContains(page, "https://cdn.plaid.com/link/v2/stable/link-initialize.js")
        for path in ("/", "/account/", "/signin/"):
            self.assertNotIn("plaid", self.c.get(path).get("Content-Security-Policy", ""), path)
        with override_settings(PLAID_CLIENT_ID=""):
            page = self.c.get("/bank/")
            self.assertNotIn("plaid.com", page["Content-Security-Policy"])
            self.assertContains(page, "Not set up on this server yet")
            self.assertNotContains(page, "cdn.plaid.com")

    def test_link_token_needs_csrf_json_and_sign_in(self):
        self.assertEqual(self.post_json("/connect/bank/link-token", {}, csrf="wrong").status_code, 403)
        token, _ = self.csrf()
        self.assertEqual(self.c.post("/connect/bank/link-token", {"csrfmiddlewaretoken": token}).status_code, 400)
        self.assertEqual(Client().post("/connect/bank/link-token").status_code, 302)
        r = self.post_json("/connect/bank/link-token", {"relink": False})
        self.assertEqual(r.json(), {"link_token": "link-sandbox-xyz"})
        path, sent = self.fake.calls[-1]
        self.assertEqual((path, sent["products"], sent["secret"]), ("/link/token/create", ["transactions"], SECRET))

    def test_exchange_stores_encrypted_and_cleans_accounts(self):
        self.link(accounts=[{"id": "acc1", "name": "Checking", "mask": "0000", "subtype": "checking"},
                            {"id": "<script>", "name": "x"}, "junk"])
        self.assertNotIn(ACCESS.encode(), bytes(StoredToken.objects.get(name="plaid").ciphertext))
        conn = plaid.stored()
        self.assertEqual(conn["access_token"], ACCESS)
        self.assertEqual([a["id"] for a in conn["accounts"]], ["acc1"])
        page = self.c.get("/bank/")
        self.assertContains(page, "First Platypus Bank")
        self.assertContains(page, "ending 0000")
        for text in (ACCESS, PUBLIC, SECRET):
            self.assertNotContains(page, text)
        for e in AuditEvent.objects.all():
            self.assertNotIn(ACCESS, e.detail)

    def test_bad_public_tokens_and_plaid_errors_store_nothing(self):
        for body in ({"public_token": "access-sandbox-steal"}, {"public_token": "public-sandbox-x y"}, {"public_token": 5}, []):
            with self.subTest(body=body):
                self.assertEqual(self.post_json("/connect/bank/exchange", body).status_code, 400)
        self.fake.errors["/item/public_token/exchange"] = {"error_code": "INVALID_PUBLIC_TOKEN"}
        self.assertEqual(self.post_json("/connect/bank/exchange", {"public_token": PUBLIC}).status_code, 400)
        self.assertIsNone(tokens.get("plaid"))

    def test_relink_keeps_the_access_token_without_a_new_exchange(self):
        self.link()
        self.post_json("/connect/bank/link-token", {"relink": True})
        self.assertEqual(self.fake.calls[-1][1]["access_token"], ACCESS)
        self.assertNotIn("products", self.fake.calls[-1][1])
        before = len([c for c in self.fake.calls if c[0] == "/item/public_token/exchange"])
        self.post_json("/connect/bank/exchange", {"public_token": PUBLIC, "relink": True, "accounts": []})
        self.assertEqual(len([c for c in self.fake.calls if c[0] == "/item/public_token/exchange"]), before)
        conn = plaid.stored()
        self.assertEqual(conn["access_token"], ACCESS)
        self.assertEqual([a["id"] for a in conn["accounts"]], ["acc1"])  # the chosen account survives
        self.assertEqual(conn["institution"], "First Platypus Bank")
        self.post_json("/connect/bank/exchange", {"public_token": PUBLIC, "relink": True, "institution": "",
                                                  "accounts": [{"id": "other-acc", "name": "Savings"}]})
        self.assertEqual([a["id"] for a in plaid.stored()["accounts"]], ["acc1"])  # unknown ids never widen it

    def test_a_new_link_revokes_the_old_one_at_plaid(self):
        self.link()
        self.fake_access = "access-sandbox-new-0000-1111"
        orig = self.fake.__call__

        def new_token(method, url, headers, body):
            if url.endswith("/item/public_token/exchange"):
                self.fake.calls.append(("/item/public_token/exchange", json.loads(body)))
                return Response(200, json.dumps({"access_token": self.fake_access, "item_id": "item-2"}).encode(), {})
            return orig(method, url, headers, body)
        plaid.TRANSPORT = new_token
        self.link()
        removes = [c for c in self.fake.calls if c[0] == "/item/remove"]
        self.assertEqual([c[1]["access_token"] for c in removes], [ACCESS])
        self.assertEqual(plaid.stored()["access_token"], self.fake_access)

    def test_unlink_reaches_plaid_even_for_a_link_from_another_environment(self):
        self.link()
        with override_settings(PLAID_ENV="production"):
            self.assertIsNone(plaid.stored())
            self.form_post("/bank/unlink")
        self.assertEqual(self.fake.calls[-1][0], "/item/remove")
        self.assertIsNone(tokens.get("plaid"))

    def test_non_object_json_is_a_400_not_a_500(self):
        for body in ([], "x", 5, None):
            for path in ("/connect/bank/link-token", "/connect/bank/exchange"):
                self.assertEqual(self.post_json(path, body).status_code, 400, (path, body))

    def test_an_unreadable_token_is_logged(self):
        self.link()
        from web import crypto as c
        with override_settings(TOKEN_KEY=c.new_key()):
            self.assertIsNone(plaid.stored())
        self.assertTrue(AuditEvent.objects.filter(kind="bank_token_unreadable").exists())

    def test_sync_records_posted_purchases_once(self):
        self.link()
        self.form_post("/bank/sync")
        ledger = State(self.state).ledger()
        roundups = [e for e in ledger.events if e["type"] == "roundup"]
        self.assertEqual(sorted((e["txn_id"], e["cents"]) for e in roundups), [("t1", 75), ("t2", 90)])
        self.assertEqual(self.fake.calls[-1][1]["options"]["account_ids"], ["acc1"])
        r = self.form_post("/bank/sync")
        self.assertContains(self.c.get(r["Location"]), "No new purchases.")
        self.assertEqual(len([e for e in State(self.state).ledger().events if e["type"] == "roundup"]), 2)

    def test_sync_when_the_bank_needs_a_relink_or_is_not_linked(self):
        r = self.form_post("/bank/sync")
        self.assertContains(self.c.get(r["Location"]), "Link your bank first")
        self.link()
        self.fake.errors["/transactions/get"] = {"error_code": "ITEM_LOGIN_REQUIRED", "error_message": "login"}
        r = self.form_post("/bank/sync")
        self.assertContains(self.c.get(r["Location"]), "Press Relink")
        self.assertTrue(AuditEvent.objects.filter(kind="bank_relink_needed").exists())

    def test_unlink_revokes_at_plaid_and_forgets_here(self):
        self.link()
        self.form_post("/bank/unlink")
        self.assertEqual(self.fake.calls[-1][0], "/item/remove")
        self.assertEqual(self.fake.calls[-1][1]["access_token"], ACCESS)
        self.assertIsNone(tokens.get("plaid"))
        self.link()
        self.fake.errors["/item/remove"] = {"error_code": "INTERNAL_SERVER_ERROR"}
        self.form_post("/bank/unlink")
        self.assertIsNone(tokens.get("plaid"))
        self.assertTrue(AuditEvent.objects.filter(kind="bank_remove_failed").exists())

    def test_sync_command_for_the_daily_timer(self):
        out, err = StringIO(), StringIO()
        with self.assertRaises(SystemExit):
            call_command("sync_bank", stdout=out, stderr=err)
        self.assertIn("not_linked", err.getvalue())
        self.link()
        call_command("sync_bank", stdout=out, stderr=err)
        self.assertIn("2 new round-up(s)", out.getvalue())

    def test_bank_js_is_served_and_uses_only_this_server(self):
        js = self.c.get("/bank.js")
        self.assertEqual(js["Content-Type"], "text/javascript; charset=utf-8")
        text = b"".join(js.streaming_content).decode() if js.streaming else js.content.decode()
        self.assertIn('post("/connect/bank/link-token"', text)
        self.assertNotIn("http", text.replace("https://cdn.plaid.com", ""))


class StateLock(TestCase):
    def test_two_syncs_at_once_record_each_purchase_once(self):
        import threading
        from web import locks
        state = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, state, True)
        inside = threading.Event()
        release = threading.Event()
        order = []

        def first():
            with locks.state_lock(state):
                order.append("first in")
                inside.set()
                release.wait(5)
                order.append("first out")

        def second():
            inside.wait(5)
            with locks.state_lock(state):
                order.append("second in")
        a, b = threading.Thread(target=first), threading.Thread(target=second)
        a.start()
        b.start()
        inside.wait(5)
        import time as _t
        _t.sleep(0.3)
        self.assertEqual(order, ["first in"])  # the second waits while the first holds the lock
        release.set()
        a.join(5)
        b.join(5)
        self.assertEqual(order, ["first in", "first out", "second in"])

    def test_busy_when_the_wait_runs_out(self):
        import threading
        from web import locks
        state = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, state, True)
        held, done = threading.Event(), threading.Event()

        def hold():
            with locks.state_lock(state):
                held.set()
                done.wait(5)
        t = threading.Thread(target=hold)
        t.start()
        held.wait(5)
        with self.assertRaises(locks.Busy):
            with locks.state_lock(state, wait_s=0.3):
                pass
        done.set()
        t.join(5)



class StateLockAcrossProcesses(TestCase):
    def test_a_lock_held_by_another_process_makes_us_wait(self):
        import subprocess
        import sys
        from pathlib import Path
        from web import locks
        state = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, state, True)
        server = Path(__file__).resolve().parents[2]
        code = ("import sys,time; sys.path.insert(0, sys.argv[1]); from web.locks import state_lock\n"
                "with state_lock(sys.argv[2]):\n print('held', flush=True); time.sleep(3)\n")
        proc = subprocess.Popen([sys.executable, "-c", code, str(server), state], stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(proc.stdout.readline().strip(), "held")
            with self.assertRaises(locks.Busy):
                with locks.state_lock(state, wait_s=0.5):
                    pass
        finally:
            proc.wait(10)
        with locks.state_lock(state, wait_s=2):
            pass  # free again once the other process is done
