import dataclasses
import sys
import unittest

import helpers
from spare_site import bridge, config, devfixture, __main__ as entry


def cfg_for(testcase, fixture, fail=None, after_first=False):
    base = config.Config(spare_path=helpers.ROOT, python=sys.executable, state_ref="origin/state",
                         expected_remote=None, port=8765, site_root=helpers.ROOT)
    cfg = devfixture.fixture_config(base, fixture, fail, after_first)
    return cfg


class FixturePreviewTests(unittest.TestCase):
    def test_each_fixture_goes_through_the_real_bridge(self):
        for name in devfixture.FIXTURES:
            with self.subTest(name):
                b = bridge.Bridge(cfg_for(self, name))
                self.addCleanup(b.close)
                env = b.get()
                if name == "incompatible":
                    self.assertEqual(env["error"]["code"], "incompatible_version")
                    self.assertIsNone(env["snapshot"])
                else:
                    self.assertTrue(env["ok"], env["error"])
                    self.assertEqual(env["snapshot"]["state_source"], "fixture")

    def test_simulated_failures_map_to_codes(self):
        for sim, code, detail in (("state_empty", "state_unreadable", "state_empty"),
                                  ("fetch_failed", "state_unreadable", "fetch_failed"),
                                  ("remote_mismatch", "remote_mismatch", "remote_mismatch"),
                                  ("git_unavailable", "git_unavailable", "git_unavailable"),
                                  ("crash", "bridge_error", "bridge_error")):
            with self.subTest(sim):
                b = bridge.Bridge(cfg_for(self, "healthy", sim))
                self.addCleanup(b.close)
                err = b.get()["error"]
                self.assertEqual((err["code"], err["detail_code"]), (code, detail))

    def test_after_first_keeps_the_last_good_snapshot_stale(self):
        now = [1000.0]
        b = bridge.Bridge(cfg_for(self, "healthy", "fetch_failed", after_first=True), clock=lambda: now[0])
        self.addCleanup(b.close)
        self.assertTrue(b.get()["ok"])
        now[0] += 100  # past the forced-refresh throttle
        env = b.get(force=True)
        self.assertTrue(env["stale"])
        self.assertIsNotNone(env["snapshot"])
        self.assertEqual(env["error"]["detail_code"], "fetch_failed")

    def test_unknown_names_rejected(self):
        with self.assertRaises(ValueError):
            devfixture.build(helpers.ROOT, "../secret")
        with self.assertRaises(SystemExit):
            entry.parse(["--simulate-error", "crash"])
        with self.assertRaises(SystemExit):
            entry.parse(["--fixture", "nope"])
        self.assertEqual(entry.parse(["--fixture", "healthy"]).fixture, "healthy")


if __name__ == "__main__":
    unittest.main()
