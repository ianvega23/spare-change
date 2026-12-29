"""`python manage.py sync_bank`: record new posted purchases as round-ups (the daily timer, ADR 0012)."""
from django.core.management.base import BaseCommand

from web import plaid


class Command(BaseCommand):
    help = "Read new posted purchases from Plaid and record their round-ups. Safe to run repeatedly."

    def handle(self, *args, **options):
        result = plaid.sync()
        if result["ok"]:
            self.stdout.write(f"{result['added']} new round-up(s)")
            return
        self.stderr.write(f"sync did not run: {result['reason']}")
        raise SystemExit(1)
