"""Phase 2 of ADR 0012: the three locks, the encrypted token store, sign-in and headers."""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings

from web import access, crypto, tokens, totp
from web.models import AuditEvent, OwnerSecurity, StoredToken

SERVER = Path(__file__).resolve().parents[2]


class Totp(TestCase):
    RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()

    def test_rfc6238_sha1_vectors(self):
        for t, code in ((59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (2000000000, "279037")):
            self.assertEqual(totp._code(self.RFC_SECRET, t // 30), code)

    def test_window_and_no_replay(self):
        now = 1234567890
        step = totp.verify(self.RFC_SECRET, "005924", last_step=None, now=now)
        self.assertEqual(step, now // 30)
        self.assertIsNone(totp.verify(self.RFC_SECRET, "005924", last_step=step, now=now))
        self.assertIsNotNone(totp.verify(self.RFC_SECRET, totp._code(self.RFC_SECRET, now // 30 - 1), last_step=None, now=now))
        self.assertIsNone(totp.verify(self.RFC_SECRET, totp._code(self.RFC_SECRET, now // 30 - 2), last_step=None, now=now))
        for bad in ("", "12345", "1234567", "abcdef", None):
            self.assertIsNone(totp.verify(self.RFC_SECRET, bad, last_step=None, now=now))


class Crypto(TestCase):
    def test_round_trip_random_nonce_and_name_binding(self):
        a, b = crypto.encrypt("token:alpaca", "secret-value"), crypto.encrypt("token:alpaca", "secret-value")
        self.assertNotEqual(a, b)
        self.assertNotIn(b"secret-value", a)
        self.assertEqual(crypto.decrypt("token:alpaca", a), "secret-value")
        with self.assertRaises(Exception):
            crypto.decrypt("token:plaid", a)
        with self.assertRaises(Exception):
            crypto.decrypt("token:alpaca", a[:-1] + bytes([a[-1] ^ 1]))

    def test_bad_key_is_refused(self):
        with override_settings(TOKEN_KEY=base64.urlsafe_b64encode(b"short").decode()):
            with self.assertRaises(crypto.TokenKeyError):
                crypto.encrypt("x", "y")

    def test_token_store(self):
        tokens.put("alpaca", "tok-1")
        self.assertNotIn(b"tok-1", bytes(StoredToken.objects.get(name="alpaca").ciphertext))
        self.assertEqual(tokens.get("alpaca"), "tok-1")
        self.assertTrue(tokens.delete("alpaca"))
        self.assertIsNone(tokens.get("alpaca"))
        self.assertEqual([e.kind for e in AuditEvent.objects.order_by("at", "id")], ["alpaca_connected", "alpaca_disconnected"])


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class Jwt:
    TEAM = "team.cloudflareaccess.com"
    AUD = "aud-123"
    EMAIL = "owner@example.com"

    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        nums = self.key.public_key().public_numbers()
        self.jwks = {"keys": [{"kty": "RSA", "kid": "k1", "e": _b64(nums.e.to_bytes(3, "big")),
                               "n": _b64(nums.n.to_bytes(256, "big"))}]}

    def token(self, key=None, kid="k1", alg="RS256", **claims):
        now = int(time.time())
        body = {"aud": [self.AUD], "iss": f"https://{self.TEAM}", "email": self.EMAIL, "exp": now + 300, "iat": now - 5}
        body.update(claims)
        head = _b64(json.dumps({"alg": alg, "kid": kid}).encode())
        payload = _b64(json.dumps(body).encode())
        sig = (key or self.key).sign(f"{head}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256())
        return f"{head}.{payload}.{_b64(sig)}"

    def keyset(self):
        return access.KeySet(self.TEAM, fetch=lambda url: self.jwks)


class AccessCheck(TestCase):
    def setUp(self):
        self.j = Jwt()

    def check(self, token):
        return access.verify(token, self.j.keyset(), team_domain=Jwt.TEAM, aud=Jwt.AUD, email=Jwt.EMAIL, now=time.time())

    def test_good_token(self):
        self.assertEqual(self.check(self.j.token())["email"], Jwt.EMAIL)
        self.assertEqual(self.check(self.j.token(email="OWNER@example.com"))["email"], "OWNER@example.com")

    def test_every_bad_token_is_refused(self):
        other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        now = int(time.time())
        head_none = _b64(json.dumps({"alg": "none", "kid": "k1"}).encode())
        cases = {
            "empty": "", "garbage": "a.b.c", "two parts": "a.b",
            "wrong signer": self.j.token(key=other),
            "unknown kid": self.j.token(kid="k2"),
            "alg none": f"{head_none}.{self.j.token().split('.')[1]}.",
            "alg HS256": self.j.token(alg="HS256"),
            "wrong audience": self.j.token(aud=["other"]),
            "wrong issuer": self.j.token(iss="https://evil.cloudflareaccess.com"),
            "expired": self.j.token(exp=now - 3600),
            "not yet valid": self.j.token(nbf=now + 3600),
            "wrong email": self.j.token(email="someone@example.com"),
            "no email": self.j.token(email=None),
            "huge": "a" * 9000,
        }
        for name, token in cases.items():
            with self.subTest(name):
                with self.assertRaises(access.AccessError):
                    self.check(token)

    def test_tampered_payload(self):
        h, p, s = self.j.token().split(".")
        forged = _b64(json.dumps({"aud": [Jwt.AUD], "iss": f"https://{Jwt.TEAM}", "email": Jwt.EMAIL,
                                  "exp": int(time.time()) + 300}).encode())
        with self.assertRaises(access.AccessError):
            self.check(f"{h}.{forged}.{s}")

    def test_middleware_refuses_without_a_valid_token(self):
        j = self.j
        with override_settings(ACCESS_REQUIRED=True, ACCESS_TEAM_DOMAIN=Jwt.TEAM, ACCESS_AUD=Jwt.AUD, ACCESS_EMAIL=Jwt.EMAIL):
            mw = access.CloudflareAccessMiddleware(lambda request: "reached")
            mw.keys = j.keyset()

            class R:
                META = {}
            self.assertEqual(mw(R()).status_code, 403)
            R.META = {access.HEADER: j.token(email="someone@example.com")}
            self.assertEqual(mw(R()).status_code, 403)
            R.META = {access.HEADER: j.token()}
            self.assertEqual(mw(R()), "reached")


class Signin(TestCase):
    SECRET = totp.new_secret()

    def setUp(self):
        self.user = get_user_model().objects.create_user("owner", password="a long passphrase 123")
        OwnerSecurity.objects.create(user=self.user, totp_secret=crypto.encrypt("totp", self.SECRET))
        self.c = Client(enforce_csrf_checks=True)

    def post(self, password="a long passphrase 123", code=None, username="owner"):
        self.c.get("/signin/")
        token = self.c.cookies["spare-csrf"].value
        return self.c.post("/signin/", {"username": username, "password": password, "csrfmiddlewaretoken": token,
                                        "code": code if code is not None else totp._code(self.SECRET, int(time.time()) // 30)})

    def test_pages_need_sign_in(self):
        self.assertEqual(self.c.get("/").status_code, 302)
        self.assertIn("/signin/", self.c.get("/")["Location"])

    def test_password_and_code_sign_in(self):
        r = self.post()
        self.assertEqual((r.status_code, r["Location"]), (302, "/"))
        self.assertContains(self.c.get("/"), '<meta name="spare-hosted" content="1">')

    def test_wrong_password_wrong_code_and_replay(self):
        self.assertEqual(self.post(password="nope").status_code, 400)
        self.assertEqual(self.post(code="000000").status_code, 400)
        self.assertEqual(self.post().status_code, 302)
        self.c.post("/signout/", {"csrfmiddlewaretoken": self.c.cookies["spare-csrf"].value})
        self.assertEqual(self.post().status_code, 400)  # the same code again is a replay

    def test_lockout_after_five_failures_even_with_the_right_details(self):
        for _ in range(5):
            self.post(password="nope")
        r = self.post()
        self.assertEqual(r.status_code, 400)
        self.assertContains(r, "Too many tries", status_code=400)

    def test_csrf_is_enforced(self):
        r = Client(enforce_csrf_checks=True).post("/signin/", {"username": "owner", "password": "x", "code": "1"})
        self.assertEqual(r.status_code, 403)

    def test_sign_out_needs_post(self):
        self.post()
        self.assertEqual(self.c.get("/signout/").status_code, 405)


class HostedGoogleSignin(TestCase):
    """ADR 0013: behind Cloudflare Access, the verified Google identity is the sign-in. No password, no code."""

    def setUp(self):
        self.j = Jwt()
        keys = self.j.keyset()
        orig = access.KeySet
        access.KeySet = lambda *a, **k: keys
        self.addCleanup(setattr, access, "KeySet", orig)
        o = override_settings(ACCESS_REQUIRED=True, ACCESS_TEAM_DOMAIN=Jwt.TEAM, ACCESS_AUD=Jwt.AUD, ACCESS_EMAIL=Jwt.EMAIL)
        o.enable()
        self.addCleanup(o.disable)
        self.c = Client(HTTP_CF_ACCESS_JWT_ASSERTION=self.j.token())

    def test_a_valid_access_token_signs_the_owner_in(self):
        r = self.c.get("/")
        self.assertContains(r, '<meta name="spare-hosted" content="1">')
        users = list(get_user_model().objects.all())
        self.assertEqual([u.username for u in users], [Jwt.EMAIL])
        self.assertFalse(users[0].has_usable_password())
        self.c.get("/account/")
        self.assertEqual(get_user_model().objects.count(), 1)
        self.assertEqual(AuditEvent.objects.filter(kind="signin").count(), 1)  # the session carries on

    def test_without_a_valid_token_nothing_is_reached(self):
        self.assertEqual(Client().get("/").status_code, 403)
        bad = Client(HTTP_CF_ACCESS_JWT_ASSERTION=self.j.token(email="someone@example.com"))
        self.assertEqual(bad.get("/").status_code, 403)
        self.assertEqual(get_user_model().objects.count(), 0)

    def test_an_existing_owner_is_reused(self):
        owner = get_user_model().objects.create_user("owner", password="a long passphrase 123")
        self.c.get("/")
        self.assertEqual(list(get_user_model().objects.all()), [owner])

    def test_the_old_form_is_skipped_and_sign_out_ends_the_cloudflare_session(self):
        self.assertEqual(self.c.get("/signin/")["Location"], "/")
        self.c.get("/")
        r = self.c.post("/signout/")
        self.assertEqual(r["Location"], "/cdn-cgi/access/logout")
        self.assertTrue(AuditEvent.objects.filter(kind="signout").exists())
        self.assertNotIn("_auth_user_id", self.c.session)

    def test_a_deactivated_owner_is_refused(self):
        get_user_model().objects.create_user("owner", is_active=False)
        self.assertEqual(self.c.get("/").status_code, 403)
        self.assertFalse(AuditEvent.objects.filter(kind="signin").exists())

    def test_targets_and_live_switch_still_need_csrf(self):
        csrf = Client(enforce_csrf_checks=True, HTTP_CF_ACCESS_JWT_ASSERTION=self.j.token())
        csrf.get("/")
        self.assertEqual(csrf.post("/targets/", {"pct-VTI": "100"}).status_code, 403)
        self.assertEqual(csrf.post("/buy/live", {"live": "1", "confirm": "turn on real orders"}).status_code, 403)


class DevModeIgnoresAccessHeader(TestCase):
    def test_a_token_header_alone_signs_no_one_in_when_access_is_off(self):
        j = Jwt()
        with override_settings(ACCESS_REQUIRED=False):
            c = Client(HTTP_CF_ACCESS_JWT_ASSERTION=j.token())
            r = c.get("/")
            self.assertEqual(r.status_code, 302)
            self.assertIn("/signin/", r["Location"])
        self.assertEqual(get_user_model().objects.count(), 0)


class Headers(TestCase):
    def test_strict_headers_on_every_page(self):
        for path in ("/signin/", "/healthz", "/tokens.css"):
            r = Client().get(path)
            with self.subTest(path):
                self.assertIn("default-src 'none'", r["Content-Security-Policy"])
                self.assertIn("frame-ancestors 'none'", r["Content-Security-Policy"])
                self.assertEqual(r["X-Frame-Options"], "DENY")
                self.assertEqual(r["X-Content-Type-Options"], "nosniff")
                self.assertEqual(r["Referrer-Policy"], "same-origin")  # not no-referrer: that sends Origin: null and breaks sign-in

    def test_only_allowlisted_assets(self):
        c = Client()
        self.assertEqual(c.get("/fonts/InterVariable.woff2")["Content-Type"], "font/woff2")
        self.assertEqual(c.get("/icons/logo.svg")["Content-Type"], "image/svg+xml")
        for path in ("/server.js", "/icons/../tokens.css", "/fonts/x.woff2", "/index.html", "/manage.py", "/settings.py"):
            self.assertEqual(c.get(path).status_code, 404, path)


class KeyFetchBackoff(TestCase):
    def test_a_failing_key_endpoint_is_tried_at_most_once_a_minute(self):
        calls = []
        clock = [10_000.0]

        def fetch(url):
            calls.append(url)
            raise OSError("down")
        ks = access.KeySet("t.example", fetch=fetch, clock=lambda: clock[0])
        for _ in range(50):
            self.assertIsNone(ks.get("k1"))
        self.assertEqual(len(calls), 1)
        clock[0] += access.REFETCH_MIN_S + 1
        ks.get("k1")
        self.assertEqual(len(calls), 2)


class MiddlewareOrder(TestCase):
    def test_access_runs_before_sessions_csrf_and_auth(self):
        from django.conf import settings
        mw = settings.MIDDLEWARE
        i = mw.index("web.access.CloudflareAccessMiddleware")
        for later in ("django.contrib.sessions.middleware.SessionMiddleware", "django.middleware.csrf.CsrfViewMiddleware",
                      "django.contrib.auth.middleware.AuthenticationMiddleware"):
            self.assertLess(i, mw.index(later), later)

    def test_access_sign_in_runs_after_access_and_auth(self):
        from django.conf import settings
        mw = settings.MIDDLEWARE
        j = mw.index("web.access.AccessLoginMiddleware")
        self.assertLess(mw.index("web.access.CloudflareAccessMiddleware"), j)
        self.assertLess(mw.index("django.contrib.auth.middleware.AuthenticationMiddleware"), j)


class Settings(TestCase):
    def run_check(self, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith("SPARE_")}
        env.update(extra)
        return subprocess.run([sys.executable, "manage.py", "check"], cwd=SERVER, env=env, capture_output=True, text=True)

    def test_dev_mode_refuses_a_public_host(self):
        r = self.run_check(SPARE_DEV="1", SPARE_ALLOWED_HOSTS="spare.example.com")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("refusing to start", r.stderr)

    def test_production_needs_state_and_database_paths(self):
        base = dict(SPARE_SECRET_KEY="k" * 50, SPARE_TOKEN_KEY=crypto.new_key(), SPARE_ACCESS_TEAM_DOMAIN="t.x",
                    SPARE_ACCESS_AUD="a", SPARE_ACCESS_EMAIL="o@x.com")
        r = self.run_check(**base)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("SPARE_STATE_DIR is not set", r.stderr)
        r = self.run_check(**base, SPARE_STATE_DIR="/srv/spare/state")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("SPARE_DB_PATH is not set", r.stderr)

    def test_refuses_to_start_without_secrets_outside_dev(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("SPARE_")}
        r = subprocess.run([sys.executable, "manage.py", "check"], cwd=SERVER, env=env, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("SPARE_SECRET_KEY is not set", r.stderr)
        env.update(SPARE_SECRET_KEY="k" * 50, SPARE_TOKEN_KEY=crypto.new_key())
        r = subprocess.run([sys.executable, "manage.py", "check"], cwd=SERVER, env=env, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Cloudflare Access settings are missing", r.stderr)
