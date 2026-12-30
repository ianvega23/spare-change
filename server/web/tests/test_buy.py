"""Phase 5 of ADR 0012: the weekly buy, against fake Alpaca and Plaid. Offline."""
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
from web import alpaca, buy, notify, plaid, tokens
from web.models import AuditEvent

MONDAY = "2026-12-28"
TARGETS = {"VTI": 0.35, "VXUS": 0.20, "BND": 0.20, "SGOV": 0.15, "VNQ": 0.10}


class FakeAlpaca:
    def __init__(self):
        self.calls, self.hosts = [], set()
        self.account = (200, {"status": "ACTIVE", "cash": "500.00"})

    def __call__(self, method, url, headers, body):
        path = url.split("alpaca.markets", 1)[1].split("?", 1)[0]
        self.hosts.add(url.split("/")[2])
        self.calls.append((method, path, headers, body))
        if method == "POST" and path == "/v2/orders":
            data = json.loads(body)
            return Response(200, json.dumps({**data, "status": "accepted", "submitted_at": MONDAY + "T15:00:00Z"}).encode(), {})
        if path == "/v2/account":
            return Response(self.account[0], json.dumps(self.account[1]).encode(), {})
        if path == "/v2/clock":
            return Response(200, b'{"is_open": true}', {})
        if path.startswith("/v2/assets/"):
            return Response(200, b'{"tradable": true, "status": "active", "fractionable": true}', {})
        if path in ("/v2/orders", "/v2/positions"):
            return Response(200, b"[]", {})
        return Response(404, b"{}", {})

    def orders(self):
        return [c for c in self.calls if c[0] == "POST" and c[1] == "/v2/orders"]


class FakePlaid:
    def __call__(self, method, url, headers, body):
        txns = [{"transaction_id": f"t{i}", "date": "2026-12-2" + str(i), "name": "Shop", "amount": 10.01 + i, "pending": False}
                for i in range(1, 6)]
        return Response(200, json.dumps({"transactions": txns, "total_transactions": len(txns)}).encode(), {})


@override_settings(PLAID_CLIENT_ID="c", PLAID_SECRET="s", PLAID_ENV="production", SMTP_HOST="smtp.example",
                   SMTP_FROM="app@example.com", SMTP_TO="owner@example.com")
class Buy(TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        o = override_settings(STATE_DIR=self.dir)
        o.enable()
        self.addCleanup(o.disable)
        st = State(self.dir).ensure()
        st._write_json("targets.json", {"targets": TARGETS, "source": "test"})
        self.user = get_user_model().objects.create_user("owner", password="a long passphrase 123")
        self.alp, self.pl = FakeAlpaca(), FakePlaid()
        for mod, fake in ((alpaca, self.alp), (plaid, self.pl)):
            orig = mod.TRANSPORT
            mod.TRANSPORT = fake
            self.addCleanup(setattr, mod, "TRANSPORT", orig)
        orig_sleep = alpaca.SLEEP
        alpaca.SLEEP = lambda s: None
        self.addCleanup(setattr, alpaca, "SLEEP", orig_sleep)
        self.mail = []
        notify.SEND = self.mail.append
        self.addCleanup(setattr, notify, "SEND", None)
        tokens.put("alpaca", json.dumps({"token": "tok-abc", "env": "live"}))
        tokens.put("plaid", json.dumps({"access_token": "access-production-1", "env": "production", "accounts": []}))
        self.c = Client()
        self.c.force_login(self.user)

    def two_dry_run_days(self):
        """Two dry runs with a plan, on two different days (the earlier one moved back a day)."""
        from datetime import timedelta
        buy.run(MONDAY)
        first = AuditEvent.objects.filter(kind="buy_dry_run").order_by("at").first()
        AuditEvent.objects.filter(pk=first.pk).update(at=first.at - timedelta(days=1))
        AuditEvent.objects.filter(kind__in=("alpaca_connected", "plaid_connected")).update(at=first.at - timedelta(days=2))
        buy.run(MONDAY)

    def test_dry_run_plans_but_never_orders(self):
        r = buy.run(MONDAY)
        self.assertEqual(r["status"], "dry_run")
        self.assertTrue(r["plan"])
        self.assertTrue(0 < sum(r["plan"].values()) <= r["pot_cents"])
        self.assertEqual(self.alp.orders(), [])
        self.assertTrue(AuditEvent.objects.filter(kind="buy_dry_run").exists())
        self.assertIn("dry run", self.mail[-1]["Subject"])

    def test_paper_keys_plan_a_dry_run_but_can_never_place_real_orders(self):
        tokens.put("alpaca", json.dumps({"key_id": "PKTEST1234", "secret_key": "secret1234", "env": "paper"}))
        self.two_dry_run_days()
        self.assertEqual(self.alp.calls[-1][2]["APCA-API-KEY-ID"], "PKTEST1234")
        self.assertNotIn("api.alpaca.markets", self.alp.hosts)
        self.assertIn("paper-api.alpaca.markets", self.alp.hosts)
        self.assertEqual(buy.dry_runs_with_plan(), 2)
        self.assertIn("paper account", buy.set_live("turn on real orders"))
        row = buy.switch()
        row.live = True  # even if the switch were somehow on
        row.save()
        AuditEvent.objects.create(kind="live_on")
        self.assertFalse(buy.is_live())
        self.assertEqual(buy.run(MONDAY)["status"], "dry_run")
        self.assertEqual(self.alp.orders(), [])

    def test_config_cannot_switch_off_dry_run_without_the_live_switch(self):
        (State(self.dir).config_path).write_text("dry_run = false\nalpaca_env = \"live\"\n", encoding="utf-8")
        self.assertEqual(buy.run(MONDAY)["status"], "dry_run")
        self.assertEqual(self.alp.orders(), [])

    def test_no_orders_wrapper_refuses_even_if_called(self):
        from spare.core.broker import BrokerError
        with self.assertRaises(BrokerError):
            buy.NoOrders(object()).submit_notional_buy("VTI", 100, "x", MONDAY)

    def test_live_needs_dry_runs_a_live_account_and_the_typed_phrase(self):
        self.assertIn("dry runs", " ".join(buy.live_blockers()))
        self.assertIsNotNone(buy.set_live(buy.CONFIRM_LIVE))
        buy.run(MONDAY)
        buy.run(MONDAY)
        self.assertIn("different days", " ".join(buy.live_blockers()))  # two runs on one day are not enough
        self.two_dry_run_days()
        self.assertEqual(buy.live_blockers(), [])
        for wrong in ("", "yes", "turn on orders", "000000"):
            self.assertEqual(buy.set_live(wrong), 'Type "turn on real orders" to confirm.')
        self.assertFalse(buy.is_live())
        self.assertTrue(AuditEvent.objects.filter(kind="live_switch_refused").exists())
        self.assertIsNone(buy.set_live("  Turn On  Real orders "))  # case and spacing do not matter
        self.assertTrue(buy.is_live())

    def test_live_run_places_orders_once_with_deterministic_ids(self):
        self.two_dry_run_days()
        self.assertIsNone(buy.set_live(buy.CONFIRM_LIVE))
        r = buy.run(MONDAY)
        self.assertEqual(r["status"], "bought")
        posts = self.alp.orders()
        self.assertEqual(len(posts), len(r["plan"]))
        for _, _, headers, body in posts:
            self.assertEqual(headers["Authorization"], "Bearer tok-abc")
            order = json.loads(body)
            self.assertEqual((order["side"], order["type"]), ("buy", "market"))
            self.assertTrue(order["client_order_id"].startswith("spare-"))
        self.assertEqual(buy.run(MONDAY)["status"], "not_buy_day")  # already bought this week
        self.assertEqual(len(self.alp.orders()), len(posts))
        self.assertTrue(any("orders placed" in m["Subject"] for m in self.mail))

    def test_a_paper_connection_never_goes_live(self):
        tokens.put("alpaca", json.dumps({"token": "tok-abc", "env": "paper"}))
        buy.run(MONDAY)
        buy.run(MONDAY)
        self.assertIn("paper account", " ".join(buy.live_blockers()))
        self.assertIsNotNone(buy.set_live(buy.CONFIRM_LIVE))
        self.assertEqual(buy.run(MONDAY)["status"], "dry_run")

    def test_pause_stops_everything(self):
        buy.set_paused(True)
        self.assertEqual(buy.run(MONDAY)["status"], "paused")
        self.assertFalse([c for c in self.alp.calls if c[1] != "/v2/account"])
        buy.set_paused(False)
        self.assertEqual(buy.run(MONDAY)["status"], "dry_run")

    def test_a_refused_token_stops_the_run_and_is_removed(self):
        self.alp.account = (401, {"message": "unauthorized"})
        orig = self.alp.__call__

        def refuse(method, url, headers, body):
            if "/v2/" in url:
                return Response(401, b'{"message":"unauthorized"}', {})
            return orig(method, url, headers, body)
        alpaca.TRANSPORT = refuse
        self.assertEqual(buy.run(MONDAY)["status"], "alpaca_refused")
        self.assertIsNone(tokens.get("alpaca"))

    def test_not_connected(self):
        tokens.delete("alpaca")
        self.assertEqual(buy.run(MONDAY)["status"], "not_connected")

    def test_busy_while_another_writer_holds_the_lock(self):
        import threading
        from web import locks
        held, done = threading.Event(), threading.Event()

        def hold():
            with locks.state_lock(self.dir):
                held.set()
                done.wait(5)
        t = threading.Thread(target=hold)
        t.start()
        held.wait(5)
        orig = locks.WAIT_S
        try:
            import web.buy as b
            real = b.state_lock
            b.state_lock = lambda d: real(d, wait_s=0.3)
            self.assertEqual(buy.run(MONDAY)["status"], "busy")
        finally:
            b.state_lock = real
            done.set()
            t.join(5)
        self.assertEqual(locks.WAIT_S, orig)

    def test_pages_and_controls(self):
        page = self.c.get("/buy/")
        self.assertContains(page, "Dry run")
        self.assertNotContains(page, "tok-abc")
        r = self.c.post("/buy/run")
        self.assertContains(self.c.get(r["Location"]), "Dry run done")
        self.c.post("/buy/pause", {"paused": "1"})
        self.assertTrue(buy.paused())
        self.c.post("/buy/pause", {"paused": "0"})
        self.assertFalse(buy.paused())
        self.two_dry_run_days()
        r = self.c.post("/buy/live", {"live": "1", "confirm": "yes"})
        self.assertContains(self.c.get(r["Location"]), "to confirm.")
        self.assertFalse(buy.is_live())
        self.assertEqual(self.c.get("/buy/run").status_code, 405)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.user)
        self.assertEqual(csrf.post("/buy/live", {"live": "1", "confirm": buy.CONFIRM_LIVE}).status_code, 403)

    def test_run_buy_command(self):
        out = StringIO()
        call_command("run_buy", stdout=out)
        self.assertIn("status:", out.getvalue())

    def test_a_sandbox_bank_never_goes_live(self):
        self.two_dry_run_days()
        with override_settings(PLAID_ENV="sandbox"):
            tokens.put("plaid", json.dumps({"access_token": "access-sandbox-1", "env": "sandbox", "accounts": []}))
            self.assertIn("test bank", " ".join(buy.live_blockers()))
            self.assertIsNotNone(buy.set_live(buy.CONFIRM_LIVE))
            self.assertFalse(buy.is_live())

    def test_any_connection_change_turns_real_orders_off(self):
        self.two_dry_run_days()
        self.assertIsNone(buy.set_live(buy.CONFIRM_LIVE))
        self.assertTrue(buy.is_live())
        tokens.put("alpaca", json.dumps({"token": "another-account", "env": "live"}))
        self.assertFalse(buy.is_live())
        self.assertFalse(buy.switch().live)
        self.assertEqual(buy.run(MONDAY)["status"], "dry_run")
        self.assertEqual(self.alp.orders(), [])
        self.assertIn("dry runs", " ".join(buy.live_blockers()))  # the new account starts its own dry runs

    def test_switch_approved_before_the_current_connection_does_not_count(self):
        from datetime import timedelta
        from django.utils import timezone as tz
        from web.models import TradingSwitch
        self.two_dry_run_days()
        AuditEvent.objects.create(kind="live_on")
        tokens.put("alpaca", json.dumps({"token": "tok-abc", "env": "live"}))  # a newer connection
        TradingSwitch.objects.update_or_create(pk=1, defaults={"live": True, "changed_at": tz.now() - timedelta(days=30)})
        self.assertFalse(buy.is_live())  # the approval predates the current connection

    def test_blockers_win_over_the_phrase(self):
        self.assertIsNotNone(buy.set_live(buy.CONFIRM_LIVE))  # no dry runs yet
        self.assertFalse(buy.is_live())

    def test_unexpected_errors_are_recorded_not_raised(self):
        import web.buy as b
        real = b.invest_run

        def boom(*a, **k):
            raise KeyError("odd")
        b.invest_run = boom
        try:
            self.assertEqual(buy.run(MONDAY)["status"], "error")
        finally:
            b.invest_run = real
        self.assertTrue(AuditEvent.objects.filter(kind="buy_failed", detail="KeyError").exists())
        self.assertIn("may have been placed", self.mail[-1].get_content())

