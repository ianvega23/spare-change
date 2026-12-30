"""Every request must carry a valid Cloudflare Access token for the owner (ADR 0012), and that is the sign-in (ADR 0013).

Cloudflare Access puts a signed JWT in the `Cf-Access-Jwt-Assertion` header of every request it lets through.
We verify it ourselves (RS256 against the team's published keys, audience, issuer, expiry, email), so a request
that reached the app some other way is refused with 403 before any view, session or database code runs.
"""
from __future__ import annotations

import base64
import json
import threading
import time
import urllib.request

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from django.conf import settings
from django.http import HttpResponseForbidden

HEADER = "HTTP_CF_ACCESS_JWT_ASSERTION"
KEYS_TTL_S = 3600
REFETCH_MIN_S = 60
LEEWAY_S = 60
MAX_TOKEN = 8192


class AccessError(Exception):
    pass


def _b64(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def _int(part: str) -> int:
    return int.from_bytes(_b64(part), "big")


class KeySet:
    """The team's RSA public keys by kid, fetched from https://<team>/cdn-cgi/access/certs and cached."""

    def __init__(self, team_domain: str, fetch=None, clock=time.time):
        self.url = f"https://{team_domain}/cdn-cgi/access/certs"
        self._fetch = fetch or self._http
        self._clock = clock
        self._keys: dict[str, rsa.RSAPublicKey] = {}
        self._at = 0.0           # when the keys were last fetched successfully
        self._tried = -1e18      # when a fetch was last attempted, successful or not
        self._lock = threading.Lock()

    @staticmethod
    def _http(url: str) -> dict:
        with urllib.request.urlopen(url, timeout=5) as resp:  # noqa: S310 (fixed https URL)
            return json.loads(resp.read(256 * 1024))

    def get(self, kid: str) -> rsa.RSAPublicKey | None:
        with self._lock:
            now = self._clock()
            stale = now - self._at > KEYS_TTL_S
            missing = kid not in self._keys
            if (stale or missing) and now - self._tried > REFETCH_MIN_S:  # at most one attempt a minute
                self._tried = now
                try:
                    data = self._fetch(self.url)
                    keys = {}
                    for jwk in data.get("keys", []):
                        if jwk.get("kty") == "RSA" and isinstance(jwk.get("kid"), str):
                            keys[jwk["kid"]] = rsa.RSAPublicNumbers(_int(jwk["e"]), _int(jwk["n"])).public_key()
                    if keys:
                        self._keys, self._at = keys, now
                except Exception:
                    pass  # keep the old keys; an unknown kid is still refused
            return self._keys.get(kid)


def verify(token: str, keys: KeySet, *, team_domain: str, aud: str, email: str, now: float) -> dict:
    if not token or len(token) > MAX_TOKEN or token.count(".") != 2:
        raise AccessError("malformed")
    head_b64, body_b64, sig_b64 = token.split(".")
    try:
        head = json.loads(_b64(head_b64))
        body = json.loads(_b64(body_b64))
        sig = _b64(sig_b64)
    except (ValueError, TypeError) as e:
        raise AccessError("malformed") from e
    if not isinstance(head, dict) or head.get("alg") != "RS256" or not isinstance(head.get("kid"), str):
        raise AccessError("algorithm")
    key = keys.get(head["kid"])
    if key is None:
        raise AccessError("unknown key")
    try:
        key.verify(sig, f"{head_b64}.{body_b64}".encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature as e:
        raise AccessError("signature") from e
    if not isinstance(body, dict):
        raise AccessError("claims")
    auds = body.get("aud")
    auds = [auds] if isinstance(auds, str) else auds
    if not isinstance(auds, list) or aud not in auds:
        raise AccessError("audience")
    if body.get("iss") != f"https://{team_domain}":
        raise AccessError("issuer")
    exp, nbf = body.get("exp"), body.get("nbf", body.get("iat"))
    if not isinstance(exp, (int, float)) or exp + LEEWAY_S < now:
        raise AccessError("expired")
    if isinstance(nbf, (int, float)) and nbf - LEEWAY_S > now:
        raise AccessError("not yet valid")
    if not isinstance(body.get("email"), str) or body["email"].lower() != email:
        raise AccessError("email")
    return body


class CloudflareAccessMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.required = settings.ACCESS_REQUIRED
        self.keys = KeySet(settings.ACCESS_TEAM_DOMAIN) if self.required else None

    def __call__(self, request):
        if self.required:
            try:
                claims = verify(request.META.get(HEADER, ""), self.keys, team_domain=settings.ACCESS_TEAM_DOMAIN,
                                aud=settings.ACCESS_AUD, email=settings.ACCESS_EMAIL, now=time.time())
            except AccessError:
                return HttpResponseForbidden("forbidden", content_type="text/plain")
            request.access_email = claims["email"].lower()
        return self.get_response(request)


def owner_for(email: str):
    """The one account. Made on first visit, with no usable password: Google through Cloudflare is the sign-in."""
    from django.contrib.auth import get_user_model
    from django.db import IntegrityError

    User = get_user_model()
    user = User.objects.order_by("pk").first()
    if user is not None:
        return user
    try:
        user = User(username=email[:150])
        user.set_unusable_password()
        user.save()
        return user
    except IntegrityError:  # two first requests at once: the other one made it
        return User.objects.order_by("pk").first()


class AccessLoginMiddleware:
    """ADR 0013: a request that passed the Access check above is the owner, so sign them in. No password, no code.
    Must sit after AuthenticationMiddleware. Does nothing where Access is off (the owner's PC in dev mode)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        email = getattr(request, "access_email", None)
        if email and not request.user.is_authenticated:
            from django.contrib.auth import login

            from .models import AuditEvent
            user = owner_for(email)
            if not user.is_active:  # a deactivated owner is a kill switch, not a sign-in on every request
                return HttpResponseForbidden("forbidden", content_type="text/plain")
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            AuditEvent.objects.create(kind="signin")
        return self.get_response(request)
