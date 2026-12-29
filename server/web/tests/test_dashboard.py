"""Phase 6 of ADR 0012: the dashboard in the app, its API routes, and the Targets page. Offline."""
from __future__ import annotations

import json
import shutil
import tempfile
import time

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings

from spare.core.state import State
from spare.export import schema
from web import buy, crypto, dashboard, tokens, totp
from web.models import AuditEvent, OwnerSecurity, TradingSwitch

SECRET = totp.new_secret()
GOOD = {"VTI": "35", "VXUS": "20", "BND": "20", "SGOV": "15", "VNQ": "10"}


@override_settings(PLAID_ENV="production")
class Dashboard(TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        o = override_settings(STATE_DIR=self.dir)
        o.enable()
        self.addCleanup(o.disable)
        self.user = get_user_model().objects.create_user("owner", password="a long passphrase 123")
        OwnerSecurity.objects.create(user=self.user, totp_secret=crypto.encrypt("totp", SECRET))
        self.c = Client()
        self.c.force_login(self.user)

    def code(self):
        return totp._code(SECRET, int(time.time()) // 30)

    def api_post(self, path, body=b"{}", origin="http://testserver", marker=None):
        marker = marker or {"/api/refresh": "refresh", "/api/targets/check": "targets-check"}[path]
        return self.c.post(path, body, content_type="application/json", HTTP_ORIGIN=origin, HTTP_X_SPARE_SITE=marker)

    def test_root_serves_the_dashboard_in_hosted_mode(self):
        r = self.c.get("/")
        self.assertContains(r, '<meta name="spare-hosted" content="1">')
        self.assertContains(r, 'src="/app.js"')
        self.assertIn("default-src 'none'", r["Content-Security-Policy"])
        for js in ("/app.js", "/render.js", "/copy.js", "/dom.js", "/format.js"):
            self.assertEqual(self.c.get(js)["Content-Type"], "text/javascript; charset=utf-8", js)
        self.assertEqual(Client().get("/").status_code, 302)  # sign-in first

    def test_snapshot_from_an_empty_state_is_valid_and_not_an_error(self):
        env = self.c.get("/api/snapshot").json()
        self.assertTrue(env["ok"])
        self.assertEqual(schema.validate({**env["snapshot"], "account_alias": None}), [])  # the alias is stripped for the browser
        self.assertEqual(env["snapshot"]["ledger_events"], 0)
        self.assertEqual(env["snapshot"]["mode"], "dry_run")
        self.assertNotIn("account_alias", env["snapshot"])

    def test_mode_follows_the_live_switch_not_config(self):
        State(self.dir).ensure().config_path.write_text("dry_run = false\nalpaca_env = \"live\"\n", encoding="utf-8")
        self.assertEqual(self.c.get("/api/snapshot").json()["snapshot"]["mode"], "dry_run")
        tokens.put("alpaca", json.dumps({"token": "t", "env": "live"}))
        tokens.put("plaid", json.dumps({"access_token": "access-production-1", "env": "production", "accounts": []}))
        from django.utils import timezone
        TradingSwitch.objects.update_or_create(pk=1, defaults={"live": True, "changed_at": timezone.now()})
        AuditEvent.objects.create(kind="live_on")  # approved after both connections
        self.assertTrue(buy.is_live())
        snap = self.c.get("/api/snapshot").json()["snapshot"]
        self.assertEqual((snap["mode"], snap["config"]["dry_run"], snap["config"]["live_unlocked"]), ("live", False, True))
        buy.set_dry_run()
        self.assertEqual(self.c.get("/api/snapshot").json()["snapshot"]["mode"], "dry_run")

    def test_refresh_and_check_refuse_other_origins_and_markers(self):
        self.assertTrue(self.api_post("/api/refresh").json()["ok"])
        for kwargs in ({"origin": "http://evil.example"}, {"origin": ""}, {"marker": "targets-check"}):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.api_post("/api/refresh", **kwargs).status_code, 403)
        r = self.c.post("/api/refresh", "x", content_type="text/plain", HTTP_ORIGIN="http://testserver", HTTP_X_SPARE_SITE="refresh")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(Client().post("/api/refresh").status_code, 302)

    def test_targets_check_uses_the_real_guard(self):
        ok = self.api_post("/api/targets/check", json.dumps({"weights_bps": {"VTI": 3500, "VXUS": 2000, "BND": 2000, "SGOV": 1500, "VNQ": 1000}}))
        self.assertEqual(ok.json(), {"answer": {"ok": True, "errors": []}, "error": None})
        bad = self.api_post("/api/targets/check", json.dumps({"weights_bps": {"VTI": 10000}})).json()
        self.assertFalse(bad["answer"]["ok"])
        self.assertEqual(self.api_post("/api/targets/check", b"[]").json()["error"]["code"], "bad_input")
        self.assertEqual(self.api_post("/api/targets/check", json.dumps({"weights_bps": {"VTI": 1}}), origin="http://evil.example").status_code, 403)

    def form(self, values=GOOD, code=None):
        data = {f"pct-{k}": v for k, v in values.items()}
        data["code"] = code if code is not None else self.code()
        return self.c.post("/targets/", data)

    def test_targets_page_saves_only_with_a_good_code_and_valid_weights(self):
        page = self.c.get("/targets/")
        self.assertContains(page, "pct-VTI")
        self.assertContains(page, 'aria-current="page"')
        self.assertEqual(self.form(code="000000").status_code, 400)
        self.assertEqual(State(self.dir).ensure().targets(), {})
        r = self.form({"VTI": "40", "BND": "60"})
        self.assertEqual(r.status_code, 400)
        self.assertContains(r, "over the limit", status_code=400)
        self.assertEqual(State(self.dir).ensure().targets(), {})
        time.sleep(0)  # each save needs a fresh code: reuse the step only after the next one
        r = self.form(code=totp._code(SECRET, int(time.time()) // 30 + 1))
        self.assertEqual(r.status_code, 302, r.content[:500])
        saved = State(self.dir).ensure().targets()
        self.assertEqual(saved, {"BND": 0.2, "SGOV": 0.15, "VNQ": 0.1, "VTI": 0.35, "VXUS": 0.2})
        self.assertTrue(AuditEvent.objects.filter(kind="targets_saved").exists())
        decisions = (State(self.dir).root / "decisions.jsonl").read_text(encoding="utf-8")
        self.assertIn('"set_targets"', decisions)
        self.assertEqual(self.c.get("/api/snapshot").json()["snapshot"]["targets"]["status"], "valid")

    def test_targets_bad_numbers_and_lockout(self):
        self.assertContains(self.form({"VTI": "3.5"}), "whole numbers", status_code=400)
        self.assertContains(self.form({}), "at least one fund", status_code=400)
        for _ in range(5):
            self.form(code="000000")
        self.assertContains(self.form(), "Too many wrong codes", status_code=400)

    def test_toml_dump_round_trips(self):
        import tomllib
        data = {"enabled": True, "dry_run": False, "multiplier": 2, "buy_day": "monday", "monthly_cap": 200,
                "alpaca_env": "live", "limits": {"min_holdings": 6, "max_etf_weight": 0.3}}
        self.assertEqual(tomllib.loads(dashboard.toml_dump(data)), data)

    def test_server_pages_share_the_sidebar(self):
        for path in ("/account/", "/bank/", "/buy/", "/targets/", "/activity/"):
            page = self.c.get(path)
            self.assertContains(page, 'class="side"', msg_prefix=path)
            self.assertContains(page, 'href="/#/holdings"', msg_prefix=path)
        self.assertNotContains(Client().get("/signin/"), 'class="side"')

    def test_a_refused_split_does_not_use_up_a_code(self):
        code = self.code()
        self.assertContains(self.form({"VTI": "40", "BND": "60"}, code=code), "over the limit", status_code=400)
        self.assertEqual(self.form(code=code).status_code, 302)  # the same code still works

    def test_a_broken_config_is_a_sentence_not_a_500(self):
        State(self.dir).ensure().config_path.write_text("surprise = 1\n", encoding="utf-8")
        self.assertContains(self.c.get("/targets/"), "not valid", status_code=400)
        self.assertContains(self.form(), "not valid", status_code=400)

    def test_config_the_app_cannot_rewrite_shows_the_mode_as_unknown(self):
        State(self.dir).ensure().config_path.write_text('dry_run = false\nweird = [1, 2]\n', encoding="utf-8")
        snap = self.c.get("/api/snapshot").json()["snapshot"]
        self.assertIsNone(snap["mode"])
        self.assertFalse(snap["config"]["valid"])

    def test_reading_the_dashboard_writes_nothing(self):
        self.c.get("/api/snapshot")
        self.assertFalse((State(self.dir).root / "ledger.jsonl").exists())
