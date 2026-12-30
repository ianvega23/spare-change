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
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import crypto, totp
from .models import AuditEvent, OwnerSecurity, SigninGuard

WEB = Path(settings.BASE_DIR).parent / "dashboard" / "web"
OWN = Path(__file__).resolve().parent / "static"
ASSETS = {  # the only files served, read once: the design from dashboard/web, plus this app's own scripts
    "tokens.css": (WEB, "text/css; charset=utf-8"), "styles.css": (WEB, "text/css; charset=utf-8"),
    "fonts/InterVariable.woff2": (WEB, "font/woff2"), "icons/logo.svg": (WEB, "image/svg+xml"),
    "icons/overview.svg": (WEB, "image/svg+xml"), "icons/holdings.svg": (WEB, "image/svg+xml"),
    "icons/ledger.svg": (WEB, "image/svg+xml"), "icons/setup.svg": (WEB, "image/svg+xml"),
    "icons/refresh.svg": (WEB, "image/svg+xml"), "bank.js": (OWN, "text/javascript; charset=utf-8"),
    **{name: (WEB, "text/javascript; charset=utf-8") for name in ("app.js", "copy.js", "dom.js", "format.js", "render.js")},
}
_CACHE = {name: (folder / name).read_bytes() for name, (folder, _) in ASSETS.items() if (folder / name).is_file()}


@require_GET
def asset(request, name):
    if name not in _CACHE:
        raise Http404()
    response = HttpResponse(_CACHE[name], content_type=ASSETS[name][1])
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
    # Hosted (ADR 0013): Google through Cloudflare Access is the sign-in, so there is no form to fill in.
    # The password-and-code form below is only for the owner's PC in dev mode, where Access is off.
    if request.user.is_authenticated or settings.ACCESS_REQUIRED:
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
    if settings.ACCESS_REQUIRED:  # end the Cloudflare session too, or the next page would sign straight back in
        return redirect("/cdn-cgi/access/logout")
    return redirect("signin")


_INDEX = (WEB / "index.html").read_text(encoding="utf-8").replace(
    '<meta charset="utf-8">', '<meta charset="utf-8">\n  <meta name="spare-hosted" content="1">', 1)


@login_required
@require_GET
def home(request):
    """The dashboard (dashboard/web) in hosted mode. Its data comes from /api/snapshot below."""
    return HttpResponse(_INDEX, content_type="text/html; charset=utf-8")


@login_required
@require_GET
def activity(request):
    events = AuditEvent.objects.all()[:50]
    return render(request, "web/home.html", {"events": events, "section": "setup"})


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
    return render(request, "web/account.html", {"info": info, "configured": alpaca.configured(), "section": "setup",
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


@sensitive_post_parameters("key_id", "secret_key")
@login_required
@require_POST
def alpaca_paper_keys(request):
    """Paper account only (docs/adr/0014). The keys are never put in the session, a message, a log or a page."""
    try:
        alpaca.connect_paper_keys(request.POST.get("key_id", ""), request.POST.get("secret_key", ""))
        request.session["flash"] = "Your Alpaca paper account is connected."
    except alpaca.ConnectError as e:
        AuditEvent.objects.create(kind="alpaca_connect_failed")
        request.session["flash"] = str(e)
    return redirect("account")


@login_required
@require_POST
def alpaca_disconnect(request):
    used_keys = "key_id" in (alpaca.stored() or {})
    removed = token_store.delete("alpaca")
    if not removed:
        message = "Alpaca was not connected."
    elif used_keys:
        message = "Alpaca is disconnected here. To cut it off completely, also delete the API keys in your Alpaca dashboard."
    else:
        message = ("Alpaca is disconnected here. To cut it off completely, also remove Spare Change "
                   "under Connected apps in your Alpaca dashboard.")
    request.session["flash"] = message
    return redirect("account")


# ---------------------------------------------------------------- Plaid (phase 4)

import json as _json  # noqa: E402

from django.http import JsonResponse  # noqa: E402
from django.middleware.csrf import get_token  # noqa: E402

from . import plaid  # noqa: E402
from .headers import PLAID_CSP  # noqa: E402

MAX_JSON = 16 * 1024


def _json_body(request):
    if request.content_type != "application/json" or len(request.body) > MAX_JSON:
        return None
    try:
        data = _json.loads(request.body)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


@login_required
@require_GET
def bank_page(request):
    conn = plaid.stored()
    last = AuditEvent.objects.filter(kind__in=("bank_sync", "bank_sync_failed", "bank_relink_needed")).first()
    response = render(request, "web/bank.html", {"section": "setup",
        "configured": plaid.configured(), "conn": conn, "env": settings.PLAID_ENV, "last": last,
        "csrf": get_token(request), "message": request.session.pop("flash", None)})
    if plaid.configured():
        response["Content-Security-Policy"] = PLAID_CSP  # Plaid's script and window, on this page only
        response["Cross-Origin-Opener-Policy"] = "same-origin-allow-popups"  # bank-site logins open a popup
    return response


@login_required
@require_POST
def bank_link_token(request):
    body = _json_body(request)
    if body is None or not plaid.configured():
        return JsonResponse({"error": "Plaid is not set up on this server yet."}, status=400)
    try:
        return JsonResponse({"link_token": plaid.link_token(relink=body.get("relink") is True)})
    except plaid.LinkError as e:
        return JsonResponse({"error": str(e)}, status=502)


@login_required
@require_POST
def bank_exchange(request):
    body = _json_body(request)
    if body is None or not plaid.configured():
        return JsonResponse({"error": "Plaid is not set up on this server yet."}, status=400)
    try:
        plaid.finish(body)
    except plaid.LinkError as e:
        return JsonResponse({"error": str(e)}, status=400)
    request.session["flash"] = "Your bank is linked. Press Sync now to read recent purchases."
    return JsonResponse({"ok": True})


@login_required
@require_POST
def bank_sync(request):
    result = plaid.sync()
    if result["ok"]:
        n = result["added"]
        request.session["flash"] = "No new purchases." if n == 0 else f"{n} new round-up{'s' if n != 1 else ''} recorded."
    else:
        request.session["flash"] = {"not_linked": "Link your bank first.",
                                    "relink": "Your bank needs you to sign in again. Press Relink.",
                                    "busy": "Another sync or buy is running. Try again in a minute.",
                                    }.get(result["reason"], "The sync failed. Try again later.")
    return redirect("bank")


@login_required
@require_POST
def bank_unlink(request):
    removed = plaid.unlink()
    request.session["flash"] = "Your bank is unlinked." if removed else "No bank was linked."
    return redirect("bank")


# ---------------------------------------------------------------- Weekly buy (phase 5)

from . import buy  # noqa: E402

BUY_KINDS = ("buy_dry_run", "buy_bought", "buy_not_buy_day", "buy_no_targets", "buy_pot_too_small", "buy_cap_reached",
             "buy_market_closed", "buy_cash_short", "buy_invalid", "buy_failed", "buy_paused", "buy_skipped",
             "buy_disabled", "live_on", "live_off", "paused", "resumed", "live_switch_refused")
RUN_MESSAGES = {
    "dry_run": "Dry run done: see what it would buy below.", "bought": "Orders placed.",
    "not_buy_day": "Not a buy day. Round-ups were collected.", "no_targets": "No targets yet, so nothing was bought.",
    "pot_too_small": "The pot is below the minimum order.", "cap_reached": "This month's cap is reached.",
    "market_closed": "The market is closed right now.", "cash_short": "Not enough cash in Alpaca. Top up first.",
    "invalid": "Blocked by the guardrails. Nothing was bought.", "paused": "Paused: nothing ran.",
    "busy": "Another sync or buy is running. Try again in a minute.", "not_connected": "Connect Alpaca and link your bank first.",
    "alpaca_refused": "Alpaca no longer accepts the connection. Connect again.", "error": "The run failed. Nothing new was bought.",
    "disabled": "Spare Change is turned off in the settings.",
}
PRACTICE_MESSAGES = {
    "bought": "Practice orders placed in your paper account. No real money was used.",
    "cash_short": "Not enough practice money in your paper account. Do not add real money: reset it in Alpaca.",
}


@login_required
@require_GET
def buy_page(request):
    return render(request, "web/buy.html", {"section": "setup",
        "live": buy.is_live(), "mode": buy.order_mode(alpaca.stored()), "paused": buy.paused(), "blockers": buy.live_blockers(),
        "events": AuditEvent.objects.filter(kind__in=BUY_KINDS)[:15], "message": request.session.pop("flash", None),
        "need": settings.MIN_DRY_RUNS_BEFORE_LIVE, "seen": buy.dry_runs_with_plan()})


@login_required
@require_POST
def buy_run(request):
    result = buy.run()
    messages = {**RUN_MESSAGES, **PRACTICE_MESSAGES} if result.get("mode") == "paper" else RUN_MESSAGES
    request.session["flash"] = messages.get(result["status"], "Done.")
    return redirect("buy")


@login_required
@require_POST
def buy_pause(request):
    buy.set_paused(request.POST.get("paused") == "1")
    request.session["flash"] = "Paused. Nothing will run until you resume." if buy.paused() else "Resumed."
    return redirect("buy")


@login_required
@require_POST
def buy_live(request):
    if request.POST.get("live") == "1":
        problem = buy.set_live(request.POST.get("confirm", "")[:60])
        request.session["flash"] = problem or "Real orders are on. The next buy day places real orders."
    else:
        buy.set_dry_run()
        request.session["flash"] = "Back to dry run. No real orders will be placed."
    return redirect("buy")


# ---------------------------------------------------------------- Dashboard API and Targets (phase 6)

from django.views.decorators.csrf import csrf_exempt  # noqa: E402

from . import dashboard  # noqa: E402

API_MARKERS = {"/api/refresh": "refresh", "/api/targets/check": "targets-check"}


def _same_origin(request) -> bool:
    """The dashboard's POSTs carry the same checks as the local dashboard (ADR 0002/0008): our exact Origin, a
    fixed X-Spare-Site marker and a JSON body. The session cookie is SameSite=Lax, so a cross-site POST has no
    session either; Cloudflare Access stands in front of all of it."""
    origin = request.headers.get("Origin", "")
    expected = f"{'https' if request.is_secure() else 'http'}://{request.get_host()}"
    marker = request.headers.get("X-Spare-Site", "")
    return (origin == expected and marker == API_MARKERS.get(request.path)
            and (request.content_type or "") == "application/json")


@login_required
@require_GET
def api_snapshot(request):
    return JsonResponse(dashboard.snapshot_envelope())


@csrf_exempt
@login_required
@require_POST
def api_refresh(request):
    if not _same_origin(request):
        return HttpResponse("forbidden", status=403, content_type="text/plain")
    return JsonResponse(dashboard.snapshot_envelope())


@csrf_exempt
@login_required
@require_POST
def api_targets_check(request):
    if not _same_origin(request) or len(request.body) > 2048:
        return HttpResponse("forbidden", status=403, content_type="text/plain")
    body = _json_body(request)
    if body is None:
        return JsonResponse({"answer": None, "error": {"code": "bad_input", "message": "The targets were not in the expected shape."}})
    return JsonResponse(dashboard.check_body(body))


TARGET_ERRORS = {
    "over_etf_cap": "{sym} is over the limit for one fund.", "too_few_holdings": "Choose more funds.",
    "not_allowed": "{sym} is not on the allowed list.", "not_whole_percent": "{sym} must be a whole percent.",
    "sum_not_100": "The percentages must add up to exactly 100.", "stocks_disabled": "{sym}: stocks are turned off.",
    "over_stock_cap": "{sym} is over the limit for one stock.", "stocks_total_over_cap": "Stocks together are over their limit.",
    "weight_not_positive": "{sym} must be above 0.", "other": "A guardrail refused these targets.",
}


@login_required
@require_http_methods(["GET", "POST"])
def targets_page(request):
    from .dashboard import FUND_NAMES
    funds = dashboard.allowed_funds()
    current = dashboard.current_targets()
    values = {sym: request.POST.get(f"pct-{sym}", "") if request.method == "POST" else (str(current[sym]) if sym in current else "")
              for sym in funds}
    errors, message = [], None
    from spare.core.config import ConfigError
    from .locks import Busy
    if request.method == "POST":
        weights, problem = dashboard.parse_percents(request.POST)
        if problem:
            errors = [problem]
        else:
            try:
                found = dashboard.save_targets(weights)  # checks with the real guard before writing
                if found:
                    errors = [TARGET_ERRORS.get(e["code"], TARGET_ERRORS["other"]).format(sym=e["symbol"] or "One fund") for e in found]
                else:
                    request.session["flash"] = "Targets saved. The next buy follows them."
                    return redirect("targets")
            except ConfigError:
                errors = ["The settings file (config.toml) is not valid, so targets cannot be checked."]
            except Busy:
                errors = ["A sync or buy is running. Try again in a minute; nothing was saved."]
    try:
        limits = dashboard._limits()
        min_holdings, cap = limits.min_holdings, int(round(limits.max_etf_weight * 100))
    except ConfigError:
        errors = errors or ["The settings file (config.toml) is not valid, so targets cannot be checked."]
        min_holdings, cap = "?", "?"
    total = sum(int(v) for v in values.values() if v.strip().isdigit())
    return render(request, "web/targets.html", {
        "rows": [(sym, FUND_NAMES.get(sym, "Allowed fund"), values[sym]) for sym in funds], "errors": errors,
        "message": message or request.session.pop("flash", None), "total": total, "has_targets": bool(current),
        "min": min_holdings, "cap": cap, "section": "setup"},
        status=400 if errors else 200)

