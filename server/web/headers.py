"""Response headers for every page: a strict CSP (as the local dashboard) and no caching.

form-action also governs where a form's redirect may go, so Alpaca's authorize page is the one other origin
allowed: the Connect button is a POST that redirects there (docs/adr/0012)."""
from __future__ import annotations

CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
       "connect-src 'self'; base-uri 'none'; form-action 'self' https://app.alpaca.markets; frame-ancestors 'none'; object-src 'none'")


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault("Content-Security-Policy", CSP)
        response.setdefault("Cache-Control", "no-store")
        response.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
        response.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        return response

# The bank page only: Plaid Link must load Plaid's own script from Plaid's CDN and open Plaid's window (an iframe).
PLAID_LINK_JS = "https://cdn.plaid.com/link/v2/stable/link-initialize.js"
PLAID_CSP = CSP.replace("script-src 'self'", f"script-src 'self' {PLAID_LINK_JS}") + "; frame-src https://cdn.plaid.com"
