import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401
from spare_site import config


class ConfigTests(unittest.TestCase):
    def write(self, text: str) -> Path:
        d = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        p = d / "site.toml"
        p.write_text(text, encoding="utf-8")
        return p

    def test_defaults_without_file(self):
        cfg = config.load(Path(tempfile.gettempdir()) / "nope" / "site.toml", env={})
        self.assertEqual(cfg.port, 8765)
        self.assertEqual(cfg.state_ref, "origin/state")
        self.assertIsNone(cfg.expected_remote)
        self.assertEqual(cfg.spare_path, config.SITE_ROOT.parent.resolve())

    def test_reads_file_and_resolves_relative_path(self):
        p = self.write('spare_path = "sub"\nstate_ref = "origin/s"\nexpected_remote = "a/b"\nport = 9000\n')
        cfg = config.load(p, env={})
        self.assertEqual(cfg.spare_path, (p.parent / "sub").resolve())
        self.assertEqual((cfg.state_ref, cfg.expected_remote, cfg.port), ("origin/s", "a/b", 9000))

    def test_env_overrides_spare_path(self):
        p = self.write('spare_path = "sub"\n')
        other = Path(tempfile.gettempdir()).resolve()
        cfg = config.load(p, env={"SPARE_REPO": str(other)})
        self.assertEqual(cfg.spare_path, other)

    def test_rejects_bad_values(self):
        for text in ('port = "80"', "port = 80", "port = true", "bogus = 1", "state_ref = 3", 'state_ref = "-x"', 'state_ref = "a..b"', "x = [", 'expected_remote = "-x/y"', 'expected_remote = "a/b/c"', 'expected_remote = "a b/c"', 'expected_remote = "ab"'):
            with self.subTest(text=text), self.assertRaises(config.ConfigError):
                config.load(self.write(text), env={})


if __name__ == "__main__":
    unittest.main()
