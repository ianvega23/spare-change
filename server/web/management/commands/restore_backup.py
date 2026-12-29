"""`python manage.py restore_backup <file> <new-folder>`: decrypt a backup into a new folder, for a rebuild."""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from web import backup


class Command(BaseCommand):
    help = "Decrypt and unpack a backup into a new, empty folder. It never touches the live data."

    def add_arguments(self, parser):
        parser.add_argument("file")
        parser.add_argument("into")

    def handle(self, *args, file, into, **options):
        try:
            names = backup.restore(Path(file), Path(into))
        except (backup.BackupError, OSError) as e:
            raise CommandError(str(e)) from e
        except Exception as e:  # a wrong key fails authentication
            raise CommandError("could not decrypt: wrong SPARE_BACKUP_KEY or a damaged file") from e
        self.stdout.write(f"restored {len(names)} files into {into}")
