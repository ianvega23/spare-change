"""D2: the fixtures generator writes real state directories in the formats core reads."""
import io
import json
import os
import pathlib
import tempfile
import unittest

from spare import cli
from spare.core.ledger import Ledger
from spare.core.state import State
from spare.export import fixtures

NAMES = ("healthy", "empty", "stale", "paused", "dry_run", "relink", "transactions")


class Fixtures(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def make(self, name):
        out = os.path.join(self.root, name)
        fixtures.write(out, name)
        return out

    def test_scenario_list(self):
        self.assertEqual(tuple(fixtures.SCENARIOS), NAMES)
        self.assertEqual(set(fixtures.AS_OF), set(NAMES))

    def test_every_scenario_is_readable_by_the_real_core_classes(self):
        for name in NAMES:
            with self.subTest(name):
                out = self.make(name)
                ledger = State(out).ledger()  # raises on a malformed line
                self.assertGreaterEqual(len(ledger.events), 0)
                State(out).targets()
                State(out).paused()

    def test_healthy_shape(self):
        out = self.make("healthy")
        ledger = Ledger(os.path.join(out, "ledger.jsonl"))
        self.assertEqual(len(ledger.events), 30)
        self.assertEqual(ledger.pot_cents(), 1275)
        self.assertEqual(sum(ledger.holdings_cents().values()), 12000)
        self.assertEqual(State(out).targets()["VTI"], 0.35)
        for name in ("config.toml", "flags.json", "last_run.json", "valuation.json", "shadow.jsonl"):
            self.assertTrue(os.path.exists(os.path.join(out, name)), name)

    def test_empty_has_an_empty_ledger_and_no_other_state(self):
        out = self.make("empty")
        self.assertEqual(os.listdir(out), ["ledger.jsonl"])
        self.assertEqual(os.path.getsize(os.path.join(out, "ledger.jsonl")), 0)

    def test_no_real_looking_secrets_or_ids(self):
        for name in NAMES:
            out = self.make(name)
            for dirpath, _, files in os.walk(out):
                for f in files:
                    text = pathlib.Path(dirpath, f).read_text(encoding="utf-8").lower()
                    for bad in ("token", "secret", "access-", "@"):
                        self.assertNotIn(bad, text, f"{name}/{f}")

    def test_deterministic(self):
        a, b = os.path.join(self.root, "a"), os.path.join(self.root, "b")
        fixtures.write(a, "healthy")
        fixtures.write(b, "healthy")
        for f in os.listdir(a):
            if f == "proposals":
                continue
            self.assertEqual(pathlib.Path(a, f).read_bytes(), pathlib.Path(b, f).read_bytes(), f)

    def test_refuses_a_non_empty_directory_and_unknown_scenario(self):
        out = self.make("healthy")
        with self.assertRaises(fixtures.FixtureError):
            fixtures.write(out, "healthy")
        with self.assertRaises(fixtures.FixtureError):
            fixtures.write(os.path.join(self.root, "x"), "nope")

    def test_cli(self):
        out = os.path.join(self.root, "cli")
        self.assertEqual(cli.main(["fixtures", "--out", out, "--scenario", "paused"]), 0)
        self.assertEqual(json.loads(pathlib.Path(out, "flags.json").read_text()), {"paused": True})
        self.assertEqual(cli.main(["fixtures", "--out", out, "--scenario", "paused"]), 2)  # not empty


if __name__ == "__main__":
    unittest.main()
