#!/usr/bin/env bash
# First-time install of Spare Change on an Ubuntu 24.04 server (Oracle Cloud Always Free, Ampere A1).
# Run as root from the repository checkout at /srv/spare/app:  sudo bash /srv/spare/app/deploy/install.sh
# Safe to run again: it never overwrites /etc/spare/spare.env or any data.
set -euo pipefail

APP=/srv/spare/app
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
[ -f "$APP/server/manage.py" ] || { echo "put the repository at $APP first (see deploy/README.md)"; exit 1; }

echo "== system updates and automatic security updates"
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get -y upgrade
DEBIAN_FRONTEND=noninteractive apt-get -y install python3-venv git sqlite3 unattended-upgrades
dpkg-reconfigure -f noninteractive unattended-upgrades
# Firewall: Oracle's Ubuntu image ships its own iptables rules (only SSH in); Oracle advises against ufw there.
# Inbound access is the subnet security list's job: SSH from your own IP only (deploy/README.md, step 2).

echo "== SSH: keys only, no root login"
cat > /etc/ssh/sshd_config.d/60-spare.conf <<'SSHD'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
SSHD
sshd -t && systemctl reload ssh

echo "== small servers (Oracle's free E2.1.Micro has 1 GB): swap, and one web worker"
MEM_KB=$(awk '/MemTotal/ {print $2}' /proc/meminfo)
if [ "$MEM_KB" -lt 2000000 ]; then
  if ! swapon --show | grep -q /swapfile; then
    fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
    grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  fi
  install -d /etc/systemd/system/spare-web.service.d
  cat > /etc/systemd/system/spare-web.service.d/small-server.conf <<'UNIT'
[Service]
ExecStart=
ExecStart=/srv/spare/venv/bin/gunicorn spareapp.wsgi:application --bind 127.0.0.1:8000 --workers 1 --threads 2 --timeout 60 --access-logfile - --access-logformat '%%(t)s "%%(m)s %%(U)s" %%(s)s'
UNIT
fi

echo "== service user and folders"
id spare >/dev/null 2>&1 || useradd --system --home-dir /srv/spare --shell /usr/sbin/nologin spare
install -d -o spare -g spare -m 700 /srv/spare/state /srv/spare/db /srv/spare/backups /srv/spare/restore
install -d -o root -g spare -m 750 /etc/spare
if [ ! -f /etc/spare/spare.env ]; then
  install -o root -g spare -m 640 "$APP/deploy/env.example" /etc/spare/spare.env
  echo "!! Fill in /etc/spare/spare.env, then run this script again."
  exit 0
fi
chown -R root:root "$APP"   # the service user can read the code but never change it
chmod -R go-w "$APP"

echo "== Python environment (exact versions, checked hashes)"
python3 -m venv /srv/spare/venv
/srv/spare/venv/bin/pip install --disable-pip-version-check --require-hashes --only-binary :all: \
  -r "$APP/server/requirements.txt" -r "$APP/server/requirements-deploy.txt"
/srv/spare/venv/bin/python -m compileall -q "$APP" >/dev/null   # bytecode once, as root (the code is read-only)

echo "== database"
bash "$APP/deploy/manage.sh" migrate --noinput
bash "$APP/deploy/manage.sh" check --deploy --fail-level ERROR

echo "== services and timers"
install -m 644 "$APP"/deploy/systemd/spare-*.service "$APP"/deploy/systemd/spare-*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now spare-web.service spare-sync.timer spare-buy.timer spare-backup.timer
systemctl restart spare-web.service   # an update must not keep serving the old code

echo "== done. Next: create your owner account (deploy/README.md, step 7)."
