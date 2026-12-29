"""`python manage.py backup`: write one encrypted backup (the nightly timer, ADR 0012 phase 7)."""
from django.core.management.base import BaseCommand, CommandError

from web import backup


class Command(BaseCommand):
    help = "Write an encrypted backup of the database and the state folder to SPARE_BACKUP_DIR."

    def handle(self, *args, **options):
        try:
            path = backup.make()
        except backup.BackupError as e:
            raise CommandError(str(e)) from e
        self.stdout.write(f"wrote {path.name}")
