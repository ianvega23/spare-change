"""The app's own records (docs/adr/0012). Money tables arrive with the Plaid and buy phases."""
from __future__ import annotations

from django.conf import settings
from django.db import models


class OwnerSecurity(models.Model):
    """The one owner's second factor. The TOTP secret is stored encrypted (web/crypto.py)."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    totp_secret = models.BinaryField()
    last_totp_step = models.BigIntegerField(null=True)


class SigninGuard(models.Model):
    """A single row: consecutive failed sign-ins and the lockout, for any username (there is one owner)."""
    failures = models.PositiveIntegerField(default=0)
    locked_until = models.DateTimeField(null=True)


class StoredToken(models.Model):
    """An encrypted secret by fixed name, e.g. "alpaca" or "plaid". Never logged or rendered."""
    NAMES = (("alpaca", "Alpaca"), ("plaid", "Plaid"))
    name = models.CharField(max_length=16, choices=NAMES, unique=True)
    ciphertext = models.BinaryField()
    updated_at = models.DateTimeField(auto_now=True)


class AuditEvent(models.Model):
    """Who did what, when: sign-ins, connects, disconnects, mode switches, orders. No secrets in detail."""
    at = models.DateTimeField(auto_now_add=True)
    kind = models.CharField(max_length=40)
    detail = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-at"]


class TradingSwitch(models.Model):
    """A single row: whether the weekly buy may place real orders. Off until the owner turns it on with a code."""
    live = models.BooleanField(default=False)
    changed_at = models.DateTimeField(null=True)
