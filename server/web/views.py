"""Pages for phase 2: sign in, sign out, home, health, and the design assets from dashboard/web."""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import crypto, totp
from .models import AuditEvent, OwnerSecurity, SigninGuard

WEB = Path(settings.BASE_DIR).parent / "dashboard" / "web"
ASSETS = {  # the only files served from dashboard/web, read once
    "tokens.css": "text/css; charset=utf-8", "styles.css": "text/css; charset=utf-8",
    "fonts/InterVariable.woff2": "font/woff2", "icons/logo.svg": "image/svg+xml",
    "icons/overview.svg": "image/svg+xml", "icons/holdings.svg": "image/svg+xml",
    "icons/ledger.svg": "image/svg+xml", "icons/setup.svg": "image/svg+xml", "icons/refresh.svg": "image/svg+xml",
}
_CACHE = {name: (WEB / name).read_bytes() for name in ASSETS if (WEB / name).is_file()}


@require_GET
def asset(request, name):
    if name not in _CACHE:
        raise Http404()
    response = HttpResponse(_CACHE[name], content_type=ASSETS[name])
    response["Cache-Control"] = "no-cache"  # revalidate, so a deploy shows up at once
    return response


@require_GET
def health(request):
    return HttpResponse("ok", content_type="text/plain")


_DUMMY_TOTP = crypto.encrypt("totp", totp.new_secret())


def _guard() -> SigninGuard:
    guard, _ = SigninGuard.objects.select_for_update().get_or_create(pk=1)
    return guard


@require_http_methods(["GET", "POST"])
def signin(request):
    if request.user.is_authenticated:
        return redirect("home")
    error = None
    if request.method == "POST":
        with transaction.atomic():
            guard = _guard()
            now = timezone.now()
            if guard.locked_until and guard.locked_until > now:
                error = "Too many tries. Wait 15 minutes, then try again."
            else:
                user = authenticate(request, username=request.POST.get("username", "")[:150],
                                    password=request.POST.get("password", "")[:200])
                sec = OwnerSecurity.objects.select_for_update().filter(user=user).first() if user else None
                # Same work whether or not the password was right, so timing does not tell them apart.
                blob = sec.totp_secret if sec is not None else _DUMMY_TOTP
                secret = crypto.decrypt("totp", blob)
                step = totp.verify(secret, request.POST.get("code", "")[:12],
                                   last_step=sec.last_totp_step if sec is not None else None)
                if sec is None:
                    step = None
                if step is None:
                    guard.failures += 1
                    if guard.failures >= settings.SIGNIN_MAX_FAILURES:
                        guard.locked_until = now + timedelta(seconds=settings.SIGNIN_LOCKOUT_SECONDS)
                        guard.failures = 0
                    guard.save()
                    AuditEvent.objects.create(kind="signin_failed")
                    error = "That did not work. Check the username, password and code."
                else:
                    sec.last_totp_step = step
                    sec.save(update_fields=["last_totp_step"])
                    guard.failures, guard.locked_until = 0, None
                    guard.save()
                    login(request, user)  # rotates the session key
                    AuditEvent.objects.create(kind="signin")
                    return redirect("home")
    return render(request, "web/signin.html", {"error": error}, status=200 if error is None else 400)


@require_POST
def signout(request):
    if request.user.is_authenticated:
        AuditEvent.objects.create(kind="signout")
    logout(request)
    return redirect("signin")


@login_required
@require_GET
def home(request):
    events = AuditEvent.objects.all()[:10]
    return render(request, "web/home.html", {"events": events})


# ---------------------------------------------------------------- Alpaca Connect (phase 3)

from . import alpaca  # noqa: E402
from . import tokens as token_store  # noqa: E402


def _dollars(cents: int) -> str:
    return f"${cents // 100:,}.{cents % 100:02d}" if isinstance(cents, int) and cents >= 0 else "Unknown"


@login_required
@require_GET
def account(request):
    info = alpaca.summary()
    if info.get("cash_cents") is not None:
        info["cash"] = _dollars(info["cash_cents"])
        info["position_rows"] = [(sym, _dollars(c)) for sym, c in info.get("positions", [])]
    message = request.session.pop("flash", None)
    return render(request, "web/account.html", {"info": info, "configured": alpaca.configured(),
                                                "env": settings.ALPACA_ENV, "message": message})


@login_required
@require_POST
def alpaca_connect(request):
    if not alpaca.configured():
        request.session["flash"] = "Alpaca Connect is not set up on this server yet."
        return redirect("account")
    return redirect(alpaca.authorize_url(request.session))


@login_required
@require_GET
def alpaca_callback(request):
    if request.GET.get("error"):
        request.session.pop(alpaca.SESSION_KEY, None)
        request.session["flash"] = "Alpaca Connect was cancelled. Nothing changed."
        return redirect("account")
    try:
        alpaca.finish(request.session, request.GET.get("state", ""), request.GET.get("code", ""))
        request.session["flash"] = "Alpaca is connected."
    except alpaca.ConnectError as e:
        AuditEvent.objects.create(kind="alpaca_connect_failed")
        request.session["flash"] = str(e)
    return redirect("account")


@login_required
@require_POST
def alpaca_disconnect(request):
    removed = token_store.delete("alpaca")
    request.session["flash"] = ("Alpaca is disconnected here. To cut it off completely, also remove Spare Change "
                                "under Connected apps in your Alpaca dashboard." if removed else "Alpaca was not connected.")
    return redirect("account")
