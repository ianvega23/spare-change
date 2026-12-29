"""Lock 2 of 3 (docs/adr/0012): every request must carry a valid Cloudflare Access token for the owner.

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
                verify(request.META.get(HEADER, ""), self.keys, team_domain=settings.ACCESS_TEAM_DOMAIN,
                       aud=settings.ACCESS_AUD, email=settings.ACCESS_EMAIL, now=time.time())
            except AccessError:
                return HttpResponseForbidden("forbidden", content_type="text/plain")
        return self.get_response(request)
