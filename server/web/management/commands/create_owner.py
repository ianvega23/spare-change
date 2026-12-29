"""`python manage.py create_owner`: make the one owner account and its authenticator secret, once."""
from __future__ import annotations

import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from web import crypto, totp
from web.models import AuditEvent, OwnerSecurity


class Command(BaseCommand):
    help = "Create the single owner account with a password and an authenticator (TOTP) code."

    def add_arguments(self, parser):
        parser.add_argument("username")

    def handle(self, *args, username, **options):
        User = get_user_model()
        if User.objects.exists():
            raise CommandError("An owner already exists. This app has exactly one account.")
        password = getpass.getpass("Password (14+ characters): ")
        if len(password) > 200:
            raise CommandError("Use 200 characters or fewer (sign-in reads at most 200).")
        if password != getpass.getpass("Again: "):
            raise CommandError("The passwords do not match.")
        try:
            validate_password(password, User(username=username))
        except ValidationError as e:
            raise CommandError(" ".join(e.messages)) from e
        secret = totp.new_secret()
        self.stdout.write("\nAdd this to your authenticator app (enter the key, or make a QR code from the link):")
        self.stdout.write(f"  Key:  {secret}")
        self.stdout.write(f"  Link: {totp.provisioning_uri(secret, username)}\n")
        step = totp.verify(secret, input("Code your app shows now: "), last_step=None)
        if step is None:
            raise CommandError("That code did not match. Nothing was saved; run this again.")
        with transaction.atomic():
            user = User.objects.create_user(username=username, password=password)
            OwnerSecurity.objects.create(user=user, totp_secret=crypto.encrypt("totp", secret), last_totp_step=step)
            AuditEvent.objects.create(kind="owner_created")
        self.stdout.write(self.style.SUCCESS("Owner created. Sign in at /signin/."))
