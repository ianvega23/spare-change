"""Phase 3 of ADR 0012: Alpaca Connect (OAuth), against a fake Alpaca. Offline."""
from __future__ import annotations

import json
import time
import urllib.parse

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings

from spare.core.http import NetworkError, Response
from web import alpaca, crypto, tokens, totp
from web.models import AuditEvent, OwnerSecurity, StoredToken

TOKEN = "oauth-access-token-xyz"
SECRET = "client-secret-shh"


class FakeAlpaca:
    def __init__(self):
        self.calls = []
        self.token_reply = (200, {"access_token": TOKEN, "token_type": "bearer", "scope": "trading"})
        self.account_reply = (200, {"status": "ACTIVE", "cash": "250.75", "trading_blocked": False})
        self.positions_reply = (200, [{"symbol": "VTI", "market_value": "40.10"}])

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        if isinstance(self.token_reply, Exception) and url == alpaca.TOKEN_URL:
            raise self.token_reply
        reply = {alpaca.TOKEN_URL: self.token_reply}.get(url)
        if reply is None:
            path = url.split("alpaca.markets", 1)[1].split("?", 1)[0]
            reply = {"/v2/account": self.account_reply, "/v2/positions": self.positions_reply}.get(path, (404, {}))
        if isinstance(reply, Exception):
            raise reply
        return Response(reply[0], json.dumps(reply[1]).encode(), {})


@override_settings(ALPACA_CLIENT_ID="client-id", ALPACA_CLIENT_SECRET=SECRET, ALPACA_ENV="live",
                   ALPACA_REDIRECT_URI="https://spare.example.com/connect/alpaca/callback")
class Connect(TestCase):
    SECRET_TOTP = totp.new_secret()

    def setUp(self):
        user = get_user_model().objects.create_user("owner", password="a long passphrase 123")
        OwnerSecurity.objects.create(user=user, totp_secret=crypto.encrypt("totp", self.SECRET_TOTP))
        self.c = Client()
        self.c.force_login(user)
        self.fake = FakeAlpaca()
        self._orig = alpaca.TRANSPORT
        alpaca.TRANSPORT = self.fake

    def tearDown(self):
        alpaca.TRANSPORT = self._orig

    def start(self):
        r = self.c.post("/connect/alpaca/")
        self.assertEqual(r.status_code, 302)
        url = urllib.parse.urlsplit(r["Location"])
        q = dict(urllib.parse.parse_qsl(url.query))
        return url, q

    def test_start_redirects_to_alpaca_with_a_fresh_state(self):
        url, q = self.start()
        self.assertEqual(f"{url.scheme}://{url.netloc}{url.path}", alpaca.AUTHORIZE_URL)
        self.assertEqual({k: q[k] for k in ("response_type", "client_id", "scope", "env", "redirect_uri")},
                         {"response_type": "code", "client_id": "client-id", "scope": "trading", "env": "live",
                          "redirect_uri": "https://spare.example.com/connect/alpaca/callback"})
        self.assertGreaterEqual(len(q["state"]), 40)
        self.assertNotIn(SECRET, url.query)
        _, q2 = self.start()
        self.assertNotEqual(q["state"], q2["state"])

    def test_start_needs_post_and_sign_in(self):
        self.assertEqual(self.c.get("/connect/alpaca/").status_code, 405)
        self.assertEqual(Client().post("/connect/alpaca/").status_code, 302)  # to sign-in
        self.assertEqual(Client().get("/connect/alpaca/callback?code=x&state=y")["Location"][:8], "/signin/")

    def test_full_flow_stores_the_token_encrypted_and_shows_the_account(self):
        _, q = self.start()
        r = self.c.get("/connect/alpaca/callback", {"code": "the-code", "state": q["state"]})
        self.assertEqual(r["Location"], "/account/")
        method, url, headers, body = self.fake.calls[0]
        self.assertEqual((method, url), ("POST", alpaca.TOKEN_URL))
        form = dict(urllib.parse.parse_qsl(body.decode()))
        self.assertEqual(form, {"grant_type": "authorization_code", "code": "the-code", "client_id": "client-id",
                                "client_secret": SECRET, "redirect_uri": "https://spare.example.com/connect/alpaca/callback"})
        self.assertEqual(self.fake.calls[1][2]["Authorization"], f"Bearer {TOKEN}")
        self.assertTrue(self.fake.calls[1][1].startswith("https://api.alpaca.markets/v2/account"))
        self.assertNotIn(TOKEN.encode(), bytes(StoredToken.objects.get(name="alpaca").ciphertext))
        page = self.c.get("/account/")
        self.assertContains(page, "Alpaca is connected.")
        self.assertContains(page, "$250.75")
        self.assertContains(page, "$40.10")
        self.assertContains(page, "Live")
        for text in (TOKEN, SECRET, "the-code"):
            self.assertNotContains(page, text)
        for e in AuditEvent.objects.all():
            for text in (TOKEN, SECRET, "the-code"):
                self.assertNotIn(text, e.detail)

    def test_state_must_match_be_fresh_and_single_use(self):
        _, q = self.start()
        for state in ("", "forged", q["state"] + "x"):
            with self.subTest(state=state):
                r = self.c.get("/connect/alpaca/callback", {"code": "c", "state": state})
                self.assertEqual(r["Location"], "/account/")
                self.assertIsNone(tokens.get("alpaca"))
                _, q = self.start()
        good = q["state"]
        self.c.get("/connect/alpaca/callback", {"code": "c", "state": good})
        self.assertIsNotNone(tokens.get("alpaca"))
        tokens.delete("alpaca")
        self.c.get("/connect/alpaca/callback", {"code": "c", "state": good})  # replay
        self.assertIsNone(tokens.get("alpaca"))
        _, q = self.start()
        s = self.c.session
        s[alpaca.SESSION_KEY]["at"] = time.time() - alpaca.STATE_TTL_S - 1
        s.save()
        self.c.get("/connect/alpaca/callback", {"code": "c", "state": q["state"]})
        self.assertIsNone(tokens.get("alpaca"))
        self.assertEqual(len([c for c in self.fake.calls if c[1] == alpaca.TOKEN_URL]), 1)  # only the good one

    def test_cancel_and_bad_token_answers_store_nothing(self):
        _, q = self.start()
        r = self.c.get("/connect/alpaca/callback", {"error": "access_denied", "state": q["state"]})
        self.assertContains(self.c.get(r["Location"]), "cancelled")
        cases = [(400, {"error": "invalid_grant"}), (200, {"access_token": TOKEN, "token_type": "bearer", "scope": "data"}),
                 (200, {"access_token": "", "token_type": "bearer", "scope": "trading"}),
                 (200, {"access_token": TOKEN, "token_type": "mac", "scope": "trading"}), (200, ["x"]),
                 NetworkError("timeout")]
        for reply in cases:
            with self.subTest(reply=reply):
                self.fake.token_reply = reply
                _, q = self.start()
                self.c.get("/connect/alpaca/callback", {"code": "c", "state": q["state"]})
                self.assertIsNone(tokens.get("alpaca"))

    def test_a_token_that_cannot_open_the_account_is_not_stored(self):
        self.fake.account_reply = (403, {"message": "forbidden"})
        _, q = self.start()
        self.c.get("/connect/alpaca/callback", {"code": "c", "state": q["state"]})
        self.assertIsNone(tokens.get("alpaca"))

    def test_a_refused_token_is_removed_and_the_page_says_connect_again(self):
        _, q = self.start()
        self.c.get("/connect/alpaca/callback", {"code": "c", "state": q["state"]})
        self.fake.account_reply = (401, {"message": "unauthorized"})
        page = self.c.get("/account/")
        self.assertContains(page, "no longer accepts")
        self.assertIsNone(tokens.get("alpaca"))
        self.assertTrue(AuditEvent.objects.filter(kind="alpaca_refused").exists())

    def test_unreachable_alpaca_keeps_the_token_and_shows_unknown(self):
        _, q = self.start()
        self.c.get("/connect/alpaca/callback", {"code": "c", "state": q["state"]})
        self.fake.account_reply = NetworkError("down")
        orig, alpaca.SLEEP = alpaca.SLEEP, (lambda seconds: None)
        try:
            page = self.c.get("/account/")
        finally:
            alpaca.SLEEP = orig
        self.assertContains(page, "could not be reached")
        self.assertIsNotNone(tokens.get("alpaca"))

    def test_disconnect(self):
        _, q = self.start()
        self.c.get("/connect/alpaca/callback", {"code": "c", "state": q["state"]})
        self.assertEqual(self.c.get("/connect/alpaca/disconnect").status_code, 405)
        r = self.c.post("/connect/alpaca/disconnect")
        self.assertContains(self.c.get(r["Location"]), "Connected apps")
        self.assertIsNone(tokens.get("alpaca"))


@override_settings(ALPACA_CLIENT_ID="client-id", ALPACA_CLIENT_SECRET=SECRET, ALPACA_ENV="live",
                   ALPACA_REDIRECT_URI="https://spare.example.com/connect/alpaca/callback")
class OddAnswers(Connect):
    def connect(self):
        _, q = self.start()
        return self.c.get("/connect/alpaca/callback", {"code": "c", "state": q["state"]})

    def test_odd_account_answers_store_nothing_and_never_500(self):
        for reply in ((200, ["not", "a", "dict"]), (200, "x")):
            with self.subTest(reply=reply):
                self.fake.account_reply = reply
                self.assertEqual(self.connect().status_code, 302)
                self.assertIsNone(tokens.get("alpaca"))

    def test_malformed_tokens_are_refused_cleanly(self):
        for bad in ("has space", "tab\there", "nul\x00", "\u00e9t\u00e9"):
            with self.subTest(bad=bad):
                self.fake.token_reply = (200, {"access_token": bad, "token_type": "bearer", "scope": "trading"})
                self.assertEqual(self.connect().status_code, 302)
                self.assertIsNone(tokens.get("alpaca"))

    def test_account_page_survives_odd_answers_and_a_changed_key(self):
        self.connect()
        self.fake.account_reply = (200, ["odd"])
        self.assertEqual(self.c.get("/account/").status_code, 200)
        self.fake.account_reply = (200, {"status": "ACTIVE", "cash": "not money"})
        self.assertEqual(self.c.get("/account/").status_code, 200)
        from web import crypto as c
        with override_settings(TOKEN_KEY=c.new_key()):
            self.assertContains(self.c.get("/account/"), "Connect your Alpaca account")

    def test_env_change_during_connect_is_refused(self):
        _, q = self.start()
        with override_settings(ALPACA_ENV="paper"):
            self.c.get("/connect/alpaca/callback", {"code": "c", "state": q["state"]})
        self.assertIsNone(tokens.get("alpaca"))


class ReadOnly(TestCase):
    def test_only_the_buy_job_can_order_and_only_through_the_live_switch(self):
        from pathlib import Path
        web = Path(__file__).resolve().parents[1]
        for path in web.rglob("*.py"):
            if "tests" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            if path.name == "buy.py":
                self.assertRegex(text, r"if mode is None:\n\s+broker = NoOrders\(broker\)")
                self.assertEqual(text.count("AlpacaBroker("), 1)
                continue
            self.assertNotIn("submit_notional_buy", text, path)
            if path.name != "alpaca.py":
                self.assertNotIn("AlpacaBroker(", text, path)
        self.assertFalse(hasattr(alpaca.ReadOnlyAlpaca("tok", "paper"), "submit_notional_buy"))


@override_settings(ALPACA_ENV="paper")
class PaperKeys(TestCase):
    """docs/adr/0014: a paper account connected with its own API keys."""
    KEY, SECRET_KEY = "PKTESTTESTTESTTEST12", "abcdEFGHijklMNOPqrstUVWXyz0123456789abcd"

    def setUp(self):
        self.user = get_user_model().objects.create_user("owner", password="a long passphrase 123")
        self.c = Client()
        self.c.force_login(self.user)
        self.fake = FakeAlpaca()
        for name, value in (("TRANSPORT", self.fake), ("SLEEP", lambda seconds: None)):
            self.addCleanup(setattr, alpaca, name, getattr(alpaca, name))
            setattr(alpaca, name, value)

    def send(self, **changes):
        return self.c.post("/connect/alpaca/paper-keys", {"key_id": self.KEY, "secret_key": self.SECRET_KEY, **changes})

    def test_connects_on_the_paper_address_and_never_shows_or_logs_the_keys(self):
        self.assertEqual(self.send(key_id=f"  {self.KEY}\n")["Location"], "/account/")
        _, url, headers, _ = self.fake.calls[0]
        self.assertEqual(url, "https://paper-api.alpaca.markets/v2/account")
        self.assertEqual((headers["APCA-API-KEY-ID"], headers["APCA-API-SECRET-KEY"]), (self.KEY, self.SECRET_KEY))
        self.assertNotIn("Authorization", headers)
        page = self.c.get("/account/")
        self.assertContains(page, "paper account is connected")
        self.assertContains(page, "$250.75")
        stored = bytes(StoredToken.objects.get(name="alpaca").ciphertext)
        for text in (self.KEY, self.SECRET_KEY):
            self.assertNotContains(page, text)
            self.assertNotIn(text.encode(), stored)
            self.assertNotIn(text, json.dumps(dict(self.c.session)))
            self.assertFalse(AuditEvent.objects.filter(detail__contains=text).exists())
        self.assertTrue(all(c[1].startswith("https://paper-api.alpaca.markets/") for c in self.fake.calls))

    def test_a_live_server_refuses_keys_and_hides_the_form(self):
        with override_settings(ALPACA_ENV="live"):
            self.assertNotContains(self.c.get("/account/"), "paper-keys")
            self.send()
        self.assertIsNone(tokens.get("alpaca"))
        self.assertEqual(self.fake.calls, [])

    def test_stored_keys_marked_live_are_not_a_connection(self):
        tokens.put("alpaca", json.dumps({"key_id": self.KEY, "secret_key": self.SECRET_KEY, "env": "live"}))
        self.assertIsNone(alpaca.stored())

    def test_a_paper_connection_stays_paper_when_the_server_switches_to_live(self):
        self.send()
        with override_settings(ALPACA_ENV="live"):
            page = self.c.get("/account/")
        self.assertContains(page, '<p class="stat-value">Paper</p>')
        self.assertTrue(all(c[1].startswith("https://paper-api.alpaca.markets/") for c in self.fake.calls))

    def test_a_failed_attempt_keeps_the_existing_connection(self):
        self.send()
        before = tokens.get("alpaca")
        self.fake.account_reply = (401, {})
        self.send(key_id="PKANOTHERKEY1234")
        self.send(key_id="bad key")
        self.assertEqual(tokens.get("alpaca"), before)

    def test_a_record_with_both_a_token_and_keys_sends_nothing(self):
        tokens.put("alpaca", json.dumps({"token": TOKEN, "key_id": self.KEY, "secret_key": self.SECRET_KEY, "env": "live"}))
        self.assertEqual(self.c.get("/account/").status_code, 200)
        self.assertEqual(self.fake.calls, [])

    def test_bad_input_and_refused_keys_store_nothing(self):
        for changes in ({"key_id": ""}, {"secret_key": ""}, {"key_id": "has space in"}, {"secret_key": "a\r\nX-Evil: 1234"},
                        {"key_id": "A" * 129}):
            with self.subTest(changes=changes):
                self.assertEqual(self.send(**changes).status_code, 302)
                self.assertIsNone(tokens.get("alpaca"))
        self.assertEqual(self.fake.calls, [])
        for reply, says in (((401, {"message": "unauthorized"}), "did not accept those keys"),
                            ((200, ["odd"]), "could not be checked"), (NetworkError("down"), "could not be checked")):
            with self.subTest(says=says):
                self.fake.account_reply = reply
                self.assertContains(self.c.get(self.send()["Location"]), says)
                self.assertIsNone(tokens.get("alpaca"))

    def test_needs_post_sign_in_and_a_csrf_token(self):
        self.assertEqual(self.c.get("/connect/alpaca/paper-keys").status_code, 405)
        data = {"key_id": self.KEY, "secret_key": self.SECRET_KEY}
        self.assertTrue(Client().post("/connect/alpaca/paper-keys", data)["Location"].startswith("/signin/"))
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.user)
        self.assertEqual(strict.post("/connect/alpaca/paper-keys", data).status_code, 403)
        self.assertIsNone(tokens.get("alpaca"))

    def test_refused_later_and_disconnect_both_remove_the_keys(self):
        self.send()
        self.fake.account_reply = (401, {})
        self.assertContains(self.c.get("/account/"), "no longer accepts")
        self.assertIsNone(tokens.get("alpaca"))
        self.fake.account_reply = (200, {"status": "ACTIVE", "cash": "1.00"})
        self.send()
        self.assertContains(self.c.get(self.c.post("/connect/alpaca/disconnect")["Location"]), "delete the API keys")
        self.assertIsNone(tokens.get("alpaca"))


class NotConfigured(TestCase):
    def test_connect_says_not_set_up(self):
        user = get_user_model().objects.create_user("owner", password="a long passphrase 123")
        c = Client()
        c.force_login(user)
        with override_settings(ALPACA_CLIENT_ID="", ALPACA_CLIENT_SECRET=""):
            self.assertContains(c.get("/account/"), "Not set up on this server yet")
            r = c.post("/connect/alpaca/")
            self.assertEqual(r["Location"], "/account/")
