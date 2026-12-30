"""deploy/ (ADR 0012 phase 7): the server files say what the ADR says. Offline, stdlib only."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"


class Deploy(unittest.TestCase):
    def test_env_example_lists_every_setting_and_no_dev_switch(self):
        settings = (ROOT / "server" / "spareapp" / "settings.py").read_text(encoding="utf-8")
        used = set(re.findall(r"SPARE_[A-Z_]+", settings)) - {"SPARE_DEV", "SPARE_DEBUG", "SPARE_ACCESS_REQUIRED"}
        env = (DEPLOY / "env.example").read_text(encoding="utf-8")
        listed = set(re.findall(r"^(SPARE_[A-Z_]+)=", env, flags=re.M))
        self.assertEqual(sorted(used - listed), [])
        for name in ("SPARE_DEV", "SPARE_DEBUG", "SPARE_ACCESS_REQUIRED"):
            self.assertNotIn(f"{name}=", env)  # the dev switches never go on the server
        for secret in ("SPARE_SECRET_KEY", "SPARE_TOKEN_KEY", "SPARE_BACKUP_KEY", "SPARE_ALPACA_CLIENT_SECRET",
                       "SPARE_PLAID_SECRET", "SPARE_SMTP_PASSWORD"):
            self.assertRegex(env, rf"(?m)^{secret}=$")  # empty in the example

    def test_services_are_sandboxed_and_listen_on_loopback_only(self):
        units = sorted((DEPLOY / "systemd").glob("spare-*.service"))
        self.assertEqual([u.name for u in units], ["spare-backup.service", "spare-buy.service", "spare-sync.service", "spare-web.service"])
        for unit in units:
            text = unit.read_text(encoding="utf-8")
            with self.subTest(unit.name):
                for line in ("User=spare", "EnvironmentFile=/etc/spare/spare.env", "NoNewPrivileges=yes",
                             "ProtectSystem=strict", "ProtectHome=yes", "CapabilityBoundingSet=",
                             "SystemCallFilter=@system-service", "ProtectProc=invisible"):
                    self.assertIn(line, text)
                backups = "/srv/spare/backups" in text
                self.assertEqual(backups, unit.name == "spare-backup.service")  # only the backup job can touch backups
                self.assertNotIn("User=root", text)
        web = (DEPLOY / "systemd" / "spare-web.service").read_text(encoding="utf-8")
        self.assertIn("--bind 127.0.0.1:8000", web)
        self.assertNotRegex(web, r"0\.0\.0\.0|--bind [^1]")

    def test_timers_for_sync_buy_and_backup(self):
        timers = {t.stem: t.read_text(encoding="utf-8") for t in (DEPLOY / "systemd").glob("*.timer")}
        self.assertEqual(sorted(timers), ["spare-backup", "spare-buy", "spare-sync"])
        self.assertIn("OnCalendar=Mon..Fri *-*-* 15:30:00 UTC", timers["spare-buy"])
        self.assertIn("Persistent=false", timers["spare-buy"])  # never a late catch-up buy outside market hours
        for name, cmd in (("sync", "sync_bank"), ("buy", "run_buy"), ("backup", "backup")):
            self.assertIn(f"manage.py {cmd}", (DEPLOY / "systemd" / f"spare-{name}.service").read_text(encoding="utf-8"))

    def test_install_checks_hashes_and_opens_no_ports(self):
        text = (DEPLOY / "install.sh").read_text(encoding="utf-8")
        self.assertIn("--require-hashes --only-binary :all:", text)
        self.assertNotRegex(text, r"(?m)^\s*ufw\b")  # Oracle's image keeps its own iptables rules
        self.assertIn("PasswordAuthentication no", text)
        self.assertIn("PermitRootLogin no", text)
        self.assertIn("systemctl restart spare-web.service", text)
        self.assertIn("never overwrites /etc/spare/spare.env", text)
        self.assertRegex(text, r"if \[ ! -f /etc/spare/spare.env \]")

    def test_small_servers_get_swap_and_one_loopback_worker(self):
        text = (DEPLOY / "install.sh").read_text(encoding="utf-8")
        self.assertIn("fallocate -l 2G /swapfile", text)
        override = text[text.index("small-server.conf"):]
        self.assertIn("--bind 127.0.0.1:8000 --workers 1", override)
        self.assertNotRegex(override.split("UNIT")[1], r"0\.0\.0\.0")

    def test_manage_sh_reads_the_env_file_like_systemd(self):
        text = (DEPLOY / "manage.sh").read_text(encoding="utf-8")
        self.assertIn("-p EnvironmentFile=/etc/spare/spare.env", text)
        self.assertNotRegex(text, r"(?m)^[^#]*\. /etc/spare")  # never sourced by a shell

    def test_deploy_requirements_are_hashed(self):
        for name in ("requirements.txt", "requirements-deploy.txt"):
            text = (ROOT / "server" / name).read_text(encoding="utf-8")
            pins = re.findall(r"^([A-Za-z0-9_.-]+)==", text, flags=re.M)
            self.assertTrue(pins, name)
            self.assertEqual(text.count("--hash=sha256:") >= len(pins), True, name)
            for block in re.split(r"(?m)^(?=[A-Za-z])", text):
                if "==" in block:
                    self.assertIn("--hash=sha256:", block, (name, block[:40]))


if __name__ == "__main__":
    unittest.main()
