#!/usr/bin/env bash
# Run a manage.py command on the server as the service user, with /etc/spare/spare.env read by systemd itself
# (exactly as the services read it) and the same sandbox. Use absolute paths for file arguments.
#   sudo bash /srv/spare/app/deploy/manage.sh create_owner <username>
set -euo pipefail
io=--pipe
[ -t 0 ] && io=--pty   # interactive commands (create_owner) need a terminal
exec systemd-run --quiet --wait --collect "$io" \
  -p User=spare -p Group=spare -p EnvironmentFile=/etc/spare/spare.env -p UMask=0077 \
  -p WorkingDirectory=/srv/spare/app/server -p NoNewPrivileges=yes -p ProtectSystem=strict -p ProtectHome=yes \
  -p PrivateTmp=yes -p "ReadWritePaths=/srv/spare/state /srv/spare/db /srv/spare/backups /srv/spare/restore" \
  /srv/spare/venv/bin/python manage.py "$@"
