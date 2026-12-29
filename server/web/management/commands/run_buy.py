"""`python manage.py run_buy`: one run of the buy job (the weekday timer, ADR 0012). The engine decides whether
today is a buy day; in dry run it only shows what it would buy."""
from django.core.management.base import BaseCommand

from web import buy


class Command(BaseCommand):
    help = "Run the buy job once: collect round-ups, and on the buy day buy (or dry-run) by your targets."

    def handle(self, *args, **options):
        result = buy.run()
        self.stdout.write(f"status: {result['status']}")
        if result["status"] in ("error", "alpaca_refused", "invalid"):
            raise SystemExit(1)
