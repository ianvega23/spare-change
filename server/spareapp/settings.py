"""Settings for the hosted single-user app (docs/adr/0012).

Everything secret or deployment-specific comes from the environment (on the VM: one root-owned file read by
systemd). Nothing here has a usable default for production: without SPARE_SECRET_KEY and SPARE_TOKEN_KEY the
app refuses to start unless SPARE_DEV=1, which is for this PC only.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
DEV = os.environ.get("SPARE_DEV") == "1"
_LOOPBACK = {"127.0.0.1", "localhost", "::1", "testserver"}
if DEV:
    # Tripwire: dev mode turns off Cloudflare Access and uses throwaway keys, so it must never run on a server.
    hosts = {h for h in os.environ.get("SPARE_ALLOWED_HOSTS", "").split(",") if h}
    if hosts - _LOOPBACK:
        raise ImproperlyConfigured("SPARE_DEV=1 with a public host in SPARE_ALLOWED_HOSTS: refusing to start")
    if sys.platform.startswith("linux") and os.environ.get("GITHUB_ACTIONS") != "true":
        raise ImproperlyConfigured("SPARE_DEV=1 on Linux outside CI: refusing to start (this is for the owner's PC)")


def _env(name: str, dev_default: str | None = None) -> str:
    value = os.environ.get(name)
    if value:
        return value
    if DEV and dev_default is not None:
        return dev_default
    raise ImproperlyConfigured(f"{name} is not set")


SECRET_KEY = _env("SPARE_SECRET_KEY", "dev-only-not-secret-" + "x" * 40)
DEBUG = DEV and os.environ.get("SPARE_DEBUG") == "1"
ALLOWED_HOSTS = [h for h in os.environ.get("SPARE_ALLOWED_HOSTS", "127.0.0.1,localhost" if DEV else "").split(",") if h]
CSRF_TRUSTED_ORIGINS = [f"https://{h}" for h in ALLOWED_HOSTS if h not in ("127.0.0.1", "localhost")]

# Bank and broker tokens are encrypted with this key (32 bytes, urlsafe base64). See web/crypto.py.
TOKEN_KEY = _env("SPARE_TOKEN_KEY", "ZGV2LW9ubHktdG9rZW4ta2V5LTMyLWJ5dGVzISEhISE=")

# Cloudflare Access (ADR 0012; it is the sign-in, ADR 0013). Required unless SPARE_DEV=1.
ACCESS_REQUIRED = not DEV or os.environ.get("SPARE_ACCESS_REQUIRED") == "1"
ACCESS_TEAM_DOMAIN = os.environ.get("SPARE_ACCESS_TEAM_DOMAIN", "")  # e.g. yourteam.cloudflareaccess.com
ACCESS_AUD = os.environ.get("SPARE_ACCESS_AUD", "")
ACCESS_EMAIL = os.environ.get("SPARE_ACCESS_EMAIL", "").lower()
if ACCESS_REQUIRED and not (ACCESS_TEAM_DOMAIN and ACCESS_AUD and ACCESS_EMAIL):
    raise ImproperlyConfigured("Cloudflare Access settings are missing (SPARE_ACCESS_TEAM_DOMAIN, _AUD, _EMAIL)")

# Alpaca Connect (OAuth), docs/adr/0012. Empty client id means "not set up yet": the Connect page says so.
ALPACA_CLIENT_ID = os.environ.get("SPARE_ALPACA_CLIENT_ID", "")
ALPACA_CLIENT_SECRET = os.environ.get("SPARE_ALPACA_CLIENT_SECRET", "")
ALPACA_REDIRECT_URI = os.environ.get("SPARE_ALPACA_REDIRECT_URI", "http://127.0.0.1:8000/connect/alpaca/callback" if DEV else "")
ALPACA_ENV = os.environ.get("SPARE_ALPACA_ENV", "paper" if DEV else "live")
if ALPACA_ENV not in ("paper", "live"):
    raise ImproperlyConfigured("SPARE_ALPACA_ENV must be paper or live")
if ALPACA_CLIENT_ID and not DEV and not ALPACA_REDIRECT_URI.startswith("https://"):
    raise ImproperlyConfigured("SPARE_ALPACA_REDIRECT_URI must be an https:// address")

# Plaid (Trial plan = production), docs/adr/0012. Empty client id means "not set up yet".
PLAID_CLIENT_ID = os.environ.get("SPARE_PLAID_CLIENT_ID", "")
PLAID_SECRET = os.environ.get("SPARE_PLAID_SECRET", "")
PLAID_ENV = os.environ.get("SPARE_PLAID_ENV", "sandbox" if DEV else "production")
if PLAID_ENV not in ("sandbox", "production"):
    raise ImproperlyConfigured("SPARE_PLAID_ENV must be sandbox or production")

# The money records: a folder in the same format spare/core reads and writes (ledger.jsonl, targets.json,
# config.toml, ...), so the existing round-up, buy and snapshot code runs on it unchanged.
STATE_DIR = _env("SPARE_STATE_DIR", str(BASE_DIR / "dev-state"))

# Optional email after every buy run and on failures. Without SPARE_SMTP_HOST nothing is sent.
SMTP_HOST = os.environ.get("SPARE_SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("SPARE_SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SPARE_SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("SPARE_SMTP_PASSWORD", "")
SMTP_FROM = os.environ.get("SPARE_SMTP_FROM", "")
SMTP_TO = os.environ.get("SPARE_SMTP_TO", "")
MIN_DRY_RUNS_BEFORE_LIVE = 2

# Nightly encrypted backups (phase 7). The backup key is separate from the token key; keep a copy off the server.
BACKUP_DIR = os.environ.get("SPARE_BACKUP_DIR", "")
BACKUP_KEY = os.environ.get("SPARE_BACKUP_KEY", "")
BACKUP_KEEP = 30

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "web",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "web.access.CloudflareAccessMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "web.access.AccessLoginMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "web.headers.SecurityHeadersMiddleware",
]

ROOT_URLCONF = "spareapp.urls"
WSGI_APPLICATION = "spareapp.wsgi.application"

TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
}]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": _env("SPARE_DB_PATH", str(BASE_DIR / "dev.sqlite3")),
        "OPTIONS": {"transaction_mode": "IMMEDIATE", "timeout": 20,
                    "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON;"},
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 14}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "/signin/"

# Sessions: 12 hours, ended when the browser closes, cookies only over HTTPS outside dev.
SESSION_COOKIE_AGE = 12 * 3600
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = not DEV
SESSION_COOKIE_NAME = "__Host-spare-session" if not DEV else "spare-session"
CSRF_COOKIE_NAME = "__Host-spare-csrf" if not DEV else "spare-csrf"

# Behind cloudflared the app sees plain HTTP from localhost; Cloudflare sets X-Forwarded-Proto.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https") if not DEV else None
SECURE_SSL_REDIRECT = False  # TLS ends at Cloudflare; the tunnel is the only way in
SECURE_HSTS_SECONDS = 0 if DEV else 31536000
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"  # "no-referrer" makes browsers send Origin: null on form posts, which CSRF refuses
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True
STATIC_URL = "/static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Sign-in lockout: this many failures in a row locks sign-in for LOCKOUT_SECONDS.
SIGNIN_MAX_FAILURES = 5
SIGNIN_LOCKOUT_SECONDS = 15 * 60

LOGGING = {  # no request bodies, no tokens; warnings and errors only
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
}
