"""POST /api/targets/check and bridge.TargetsChecker (docs/adr/0008). Uses the fake `spare` package."""
import json
import threading
import time
import unittest

import helpers
from spare_site import bridge

GOOD = {"weights_bps": {"VTI": 3500, "VXUS": 2000, "BND": 2000, "SGOV": 1500, "VNQ": 1000}}


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class CheckerTests(unittest.TestCase):
    def checker(self, targets_mode="ok", expected_remote="me/private-repo", timeout=10, **extra):
        cfg = helpers.fake_repo(self, "ok", targets_mode=targets_mode, **extra)
        cfg = type(cfg)(**{**cfg.__dict__, "expected_remote": expected_remote})
        self.cfg = cfg
        self.clock = Clock()
        return bridge.TargetsChecker(helpers.runtime(self, cfg), clock=self.clock, timeout=timeout)

    def body(self, payload=GOOD):
        return json.dumps(payload).encode()

    def test_ok_answer_and_fixed_argv_no_fetch(self):
        c = self.checker()
        self.assertEqual(c.check(self.body()), {"answer": {"ok": True, "errors": []}, "error": None})
        argv = json.loads((self.cfg.spare_path / "argv.json").read_text())
        self.assertEqual(argv[1:], ["targets", "check", f"--repo={self.cfg.spare_path}", "--state-ref",
                                    "origin/state", "--expected-remote=me/private-repo"])
        self.assertNotIn("--fetch", argv)

    def test_stdin_is_the_canonical_reencoding(self):
        c = self.checker()
        c.check(b'{ "weights_bps" : {"VXUS": 2000, "BND": 2000, "VTI": 3500, "SGOV": 1500, "VNQ": 1000} }')
        self.assertEqual((self.cfg.spare_path / "stdin.bin").read_bytes(),
                         b'{"weights_bps":{"BND":2000,"SGOV":1500,"VNQ":1000,"VTI":3500,"VXUS":2000}}')

    def test_environment_is_scrubbed(self):
        import os
        os.environ["PLAID_SECRET"] = "should-not-pass"
        self.addCleanup(os.environ.pop, "PLAID_SECRET", None)
        c = self.checker()
        c.check(self.body())
        keys = json.loads((self.cfg.spare_path / "env_keys.json").read_text())
        self.assertNotIn("PLAID_SECRET", keys)

    def test_refusal_is_passed_through(self):
        c = self.checker("refuse")
        self.assertEqual(c.check(self.body())["answer"],
                         {"ok": False, "errors": [{"code": "over_etf_cap", "symbol": "BND"},
                                                  {"code": "too_few_holdings", "symbol": None}]})

    def test_bad_bodies_never_start_a_process(self):
        c = self.checker()
        for raw in (b"", b"nope", b"[]", b'{"weights_bps": {}}', b'{"weights_bps": {"vti": 1}}',
                    b'{"weights_bps": {"VTI": 1.5}}', b'{"weights_bps": {"VTI": true}}',
                    b'{"weights_bps": {"VTI": 10001}}', b'{"weights_bps": {"VTI": 1}, "x": 1}',
                    b'{"weights_bps": {"VTI": 1, "VTI": 2}}', b'{"weights_bps": {"VTI": NaN}}',
                    json.dumps({"weights_bps": {f"Z{i}": 1 for i in range(51)}}).encode(),
                    b'{"weights_bps": {"VTI": 1}}' + b" " * 2048):
            with self.subTest(raw=raw[:40]):
                self.assertEqual(c.check(raw)["error"]["code"], "bad_input")
        self.assertFalse((self.cfg.spare_path / "argv.json").exists())

    def test_answers_that_do_not_fit_are_refused(self):
        for mode in ("bad_answer", "extra_symbol", "big"):
            with self.subTest(mode=mode):
                got = self.checker(mode).check(self.body())
                self.assertIsNone(got["answer"])
                self.assertIn(got["error"]["code"], ("bad_answer", "output_too_large"))
                self.assertNotIn("LEAKED", json.dumps(got))

    def test_exit_codes_map_to_fixed_messages(self):
        for error, code, want in (("config_invalid", 3, "config_invalid"), ("remote_mismatch", 4, "remote_mismatch"),
                                  ("fetch_failed", 6, "state_unreadable"), ("secret text", 3, "check_failed")):
            with self.subTest(error=error):
                got = self.checker("exit", error=error, code=code).check(self.body())
                self.assertEqual(got["error"], {"code": want, "message": bridge.CHECK_MESSAGES[want]})

    def test_timeout(self):
        got = self.checker("sleep", timeout=1).check(self.body())
        self.assertEqual(got["error"]["code"], "timeout")

    def test_rate_limit_two_a_second(self):
        c = self.checker()
        self.assertIsNone(c.check(self.body())["error"])
        self.assertEqual(c.check(self.body())["error"]["code"], "throttled")
        self.clock.t += bridge.CHECK_MIN_INTERVAL_S
        self.assertIsNone(c.check(self.body())["error"])

    def test_single_flight_says_busy(self):
        c = self.checker("sleep", timeout=3)
        results = []
        t = threading.Thread(target=lambda: results.append(c.check(self.body())))
        t.start()
        time.sleep(0.5)
        self.clock.t += 10
        self.assertEqual(c.check(self.body())["error"]["code"], "busy")
        t.join()
        self.assertEqual(results[0]["error"]["code"], "timeout")


if __name__ == "__main__":
    unittest.main()
