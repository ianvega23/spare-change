#!/usr/bin/env python
"""Django's command-line entry point for the hosted app (docs/adr/0012)."""
import os
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # the repo root, for spare/
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "spareapp.settings")
    from django.core.management import execute_from_command_line
    execute_from_command_line(sys.argv)
