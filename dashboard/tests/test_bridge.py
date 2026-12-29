import json
import os
import re
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import helpers
from spare_site import bridge, config, contract


class ContractTests(unittest.TestCase):
    def golden(self):
        return json.loads(helpers.GOLDEN.read_text(encoding="utf-8"))

    def test_golden_ok_and_extra_keys_ignored(self):
        g = self.golden()
        g["future_key"] = 1
        self.assertIs(contract.check(g), g)

    def test_mode_must_be_a_known_value(self):
        for ok in ("demo", "dry_run", "paper", "live"):
            g = self.golden()
            g["mode"] = ok
            self.assertIs(contract.check(g), g)
        for bad in ("constructor", "__proto__", "toString", "", "LIVE", "unknown", None, 1):
            g = self.golden()
            g["mode"] = bad
            with self.subTest(mode=bad), self.assertRaises(contract.ContractError) as c:
                contract.check(g)
            self.assertEqual(c.exception.code, "schema_invalid")

    def test_incompatible_major(self):
        g = self.golden()
        g["schema_version"] = 2
        with self.assertRaises(contract.ContractError) as c:
            contract.check(g)
        self.assertEqual(c.exception.code, "incompatible_version")

    def test_bad_shapes(self):
        for mutate in (lambda g: g.pop("producer"), lambda g: g.update(schema_version="1"),
                       lambda g: g.update(schema_version=True), lambda g: g.update(reasons=[]),
                       lambda g: g["config"].update(expected_remote="a/b")):
            g = self.golden()
            mutate(g)
            with self.assertRaises(contract.ContractError) as c:
                contract.check(g)
            self.assertEqual(c.exception.code, "schema_invalid")
        with self.assertRaises(contract.ContractError):
            contract.check([])


class StrictParseTests(unittest.TestCase):
    def test_rejects_hostile_json(self):
        for raw in (b'{"a": NaN}', b'{"a": Infinity}', b'{"a": -Infinity}', b'{"a": 1, "a": 2}',
                    b'{"a": 9007199254740993}', b'{"a": 1.5}', b'\xff'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                bridge.parse_strict(raw)

    def test_accepts_safe_ints(self):
        self.assertEqual(bridge.parse_strict(b'{"a": 9007199254740992, "b": [true]}')["b"], [True])


class ValidationTests(unittest.TestCase):
    def test_state_ref_rules(self):
        for ok in ("origin/state", "a.b_c-d/e"):
            self.assertEqual(config.check_state_ref(ok), ok)
        for bad in ("-x", "--upload-pack=evil", "a..b", "a b", "a;b", "", "x" * 101, "a$b", "a\nb"):
            with self.subTest(ref=bad), self.assertRaises(config.ConfigError):
                config.check_state_ref(bad)

    def test_spare_path_must_look_like_spare_change(self):
        cfg = helpers.fake_repo(self)
        self.assertEqual(bridge.validate_spare_path(cfg.spare_path), Path(os.path.realpath(cfg.spare_path)))
        empty = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, empty, ignore_errors=True)
        with self.assertRaises(config.ConfigError):
            bridge.validate_spare_path(empty)  # no spare/__init__.py
        (empty / "spare").mkdir()
        (empty / "spare" / "__init__.py").write_text("")
        with self.assertRaises(config.ConfigError):
            bridge.validate_spare_path(empty)  # no .git
        with self.assertRaises(config.ConfigError):
            bridge.validate_spare_path(Path("-evil"))

    def test_python_must_resolve_and_live_outside_checkout(self):
        cfg = helpers.fake_repo(self)
        for python in ("definitely-not-a-python-binary",):
            with self.assertRaises(config.ConfigError):
                bridge.prepare(type(cfg)(**{**cfg.__dict__, "python": python}))
        # a "python" that lives inside spare_path is refused
        fake = cfg.spare_path / ("evilpython.exe" if os.name == "nt" else "evilpython")
        fake.write_text("")
        fake.chmod(0o755)
        with self.assertRaises(config.ConfigError):
            bridge.prepare(type(cfg)(**{**cfg.__dict__, "python": str(fake)}))

    def test_tools_resolve_to_absolute_paths(self):
        rt = helpers.runtime(self, helpers.fake_repo(self))
        self.assertTrue(os.path.isabs(rt.python) and os.path.isabs(rt.git))

    def test_repo_is_one_argv_token_and_fixed_shape(self):
        rt = helpers.runtime(self, helpers.fake_repo(self))
        argv = bridge.build_argv(rt, "2026-12-24")
        self.assertEqual(argv[1:], ["-m", "spare", "snapshot", f"--repo={rt.spare_path}",
                                    "--state-ref", "origin/state", "--as-of", "2026-12-24", "--fetch"])

    def test_expected_remote_is_passed_as_one_token(self):
        cfg = helpers.fake_repo(self)
        cfg = type(cfg)(**{**cfg.__dict__, "expected_remote": "me/private-repo"})
        argv = bridge.build_argv(helpers.runtime(self, cfg), "2026-12-24")
        self.assertEqual(argv[-1], "--expected-remote=me/private-repo")
        self.assertEqual(argv.count("--expected-remote=me/private-repo"), 1)


class EnvTests(unittest.TestCase):
    def test_env_contents(self):
        rt = helpers.runtime(self, helpers.fake_repo(self))
        host = {"PATH": os.pathsep.join([os.path.dirname(rt.git), str(rt.spare_path), "relative"]),
                "SYSTEMROOT": "C:\\Windows", "USERPROFILE": "C:\\Users\\x", "APPDATA": "a", "LOCALAPPDATA": "l",
                "PATHEXT": ".EXE", "SYSTEMDRIVE": "C:", "PYTHONPATH": "/evil", "PLAID_SECRET": "s",
                "APCA_API_KEY_ID": "k", "ANTHROPIC_API_KEY": "k", "GITHUB_TOKEN": "t", "TEMP": "/checkout"}
        env = rt.env(host)
        for banned in ("PYTHONPATH", "PLAID_SECRET", "APCA_API_KEY_ID", "ANTHROPIC_API_KEY", "GITHUB_TOKEN"):
            self.assertNotIn(banned, env)
        self.assertEqual(env["HOME"], "C:\\Users\\x")
        self.assertEqual(env["TEMP"], str(rt.tmp_dir))
        self.assertEqual(env["TMP"], str(rt.tmp_dir))
        self.assertNotIn(str(rt.spare_path), env["PATH"].split(os.pathsep))
        self.assertNotIn("relative", env["PATH"].split(os.pathsep))
        self.assertEqual(env["PATH"].split(os.pathsep)[0], os.path.dirname(rt.git))
        for k, v in {"PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1",
                     "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never",
                     "NoDefaultCurrentDirectoryInExePath": "1"}.items():
            self.assertEqual(env[k], v)

    def test_private_tmp_outside_checkout(self):
        cfg = helpers.fake_repo(self)
        rt = helpers.runtime(self, cfg)
        self.assertFalse(Path(rt.tmp_dir).is_relative_to(cfg.spare_path))
        self.assertFalse(Path(rt.tmp_dir).is_relative_to(cfg.site_root))


class RunExporterTests(unittest.TestCase):
    def run_mode(self, mode, **kw):
        timeout = kw.pop("timeout", 30)
        cfg = helpers.fake_repo(self, mode, **kw)
        rt = helpers.runtime(self, cfg)
        return cfg, bridge.run_exporter(rt, "2026-12-24", timeout=timeout)

    def expect(self, mode, err_code, exit_code=None, detail=None, **kw):
        with self.assertRaises(bridge.BridgeError) as c:
            self.run_mode(mode, **kw)
        self.assertEqual(c.exception.code, err_code)
        self.assertEqual(c.exception.exit_code, exit_code)
        self.assertEqual(c.exception.detail_code, detail)
        return c.exception

    def test_ok_and_argv_seen_by_child(self):
        cfg, snap = self.run_mode("ok")
        self.assertEqual(snap["schema_version"], 1)
        argv = json.loads((cfg.spare_path / "argv.json").read_text())
        self.assertEqual(argv[1:], ["snapshot", f"--repo={cfg.spare_path}", "--state-ref", "origin/state",
                                    "--as-of", "2026-12-24", "--fetch"])

    def test_each_exit_code_maps_to_fixed_message(self):
        for exit_code, (code, message) in bridge.EXIT_MESSAGES.items():
            with self.subTest(exit_code=exit_code):
                err = self.expect("exit", code, exit_code, "bridge_error", code=exit_code)
                self.assertEqual(err.message, message)
                self.assertNotIn("Traceback", err.message)

    def test_unknown_exit_code(self):
        self.expect("exit", "bridge_error", 1, "bridge_error", code=1)
        self.expect("exit", "bridge_error", 7, "bridge_error", code=7)

    def test_only_exact_error_object_accepted_from_stderr(self):
        self.expect("stderr_code", "state_unreadable", 3, "fetch_failed", code=3, error="fetch_failed")
        self.expect("stderr_code", "state_unreadable", 3, "bridge_error", code=3, error="<script>alert(1)</script>")

    def test_nonzero_exit_with_snapshot_on_stdout_is_an_error(self):
        self.expect("exit_with_snapshot", "state_unreadable", 3, "bridge_error", code=3)

    def test_timeout_kills_whole_process_tree(self):
        cfg = helpers.fake_repo(self, "spawn_child")
        rt = helpers.runtime(self, cfg)
        with self.assertRaises(bridge.BridgeError) as c:
            bridge.run_exporter(rt, "2026-12-24", timeout=2.5)
        self.assertEqual(c.exception.code, "timeout")
        beat = cfg.spare_path / "heartbeat.txt"
        self.assertTrue(beat.exists(), "grandchild never started; test is not proving anything")
        time.sleep(0.8)
        before = beat.read_text()
        time.sleep(0.8)
        self.assertEqual(beat.read_text(), before, "grandchild still running after timeout")

    def test_timeout_plain(self):
        self.expect("sleep", "timeout", timeout=1.5)

    def test_oversize(self):
        self.expect("big", "output_too_large")

    def test_exit_zero_with_invalid_json_is_schema_invalid(self):
        self.expect("bad_json", "schema_invalid")

    def test_contract_failures(self):
        self.expect("wrong_major", "incompatible_version")
        self.expect("bad_shape", "schema_invalid")
        self.expect("remote_key", "schema_invalid")

    def test_spawn_failure(self):
        cfg = helpers.fake_repo(self)
        rt = helpers.runtime(self, cfg)
        rt.python = str(cfg.spare_path / "nope.exe")
        with self.assertRaises(bridge.BridgeError) as c:
            bridge.run_exporter(rt, "2026-12-24")
        self.assertEqual(c.exception.code, "spawn_failed")

    def test_child_environment_scrubbed(self):
        secrets = {"PLAID_SECRET": "x", "APCA_API_KEY_ID": "x", "ANTHROPIC_API_KEY": "x", "GITHUB_TOKEN": "x",
                   "PYTHONPATH": "/evil"}
        with mock.patch.dict(os.environ, secrets):
            cfg, _ = self.run_mode("ok")
        keys = {k.upper() for k in json.loads((cfg.spare_path / "env_keys.json").read_text())}
        self.assertFalse(keys & {k.upper() for k in secrets}, keys)
        allowed = {k.upper() for k in (*bridge.ENV_KEEP, *bridge.ENV_FIXED, "TEMP", "TMP", "TMPDIR")}
        for k in keys - allowed:  # Python or Windows may add a few of their own
            self.assertTrue(k.startswith(("LC_", "__", "PYTHON")) or k in {"LANG", "COMSPEC", "WINDIR"}, k)


class BridgeCacheTests(unittest.TestCase):
    def setUp(self):
        self.cfg = helpers.fake_repo(self, "ok")
        self.now = 1_000_000.0
        self.b = bridge.Bridge(self.cfg, timeout=10, clock=lambda: self.now, today=lambda: "2026-12-24")
        self.addCleanup(self.b.close)

    def test_success_cached_60s(self):
        first = self.b.get()
        self.assertTrue(first["ok"])
        self.assertFalse(first["stale"])
        self.assertEqual(first["fetched_at"], "1970-01-12T13:46:40Z")
        helpers.set_mode(self.cfg.spare_path, "exit", code=3)
        self.now += 30
        self.assertTrue(self.b.get()["ok"])  # still cached, exporter not called
        self.now += 31
        again = self.b.get()
        self.assertFalse(again["ok"])
        self.assertTrue(again["stale"])

    def test_last_good_kept_stale_with_age_and_fixed_error(self):
        self.b.get()
        helpers.set_mode(self.cfg.spare_path, "exit", code=3)
        self.now += 100
        env = self.b.get()
        self.assertTrue(env["stale"])
        self.assertEqual(env["snapshot"]["schema_version"], 1)
        self.assertEqual(env["age_seconds"], 100)
        self.assertEqual(env["error"]["code"], "state_unreadable")
        self.assertEqual(env["error"]["message"], bridge.EXIT_MESSAGES[3][1])
        self.assertNotIn("Traceback", json.dumps(env))

    def test_failure_with_no_snapshot(self):
        helpers.set_mode(self.cfg.spare_path, "bad_json")
        env = self.b.get()
        self.assertFalse(env["ok"])
        self.assertFalse(env["stale"])
        self.assertIsNone(env["snapshot"])
        self.assertEqual(env["error"]["code"], "schema_invalid")

    def test_forced_refresh_throttled_to_10s(self):
        helpers.set_mode(self.cfg.spare_path, "bad_json")
        self.assertFalse(self.b.get()["ok"])
        helpers.set_mode(self.cfg.spare_path, "ok")
        self.now += 6  # a forced refresh 6 s after the last attempt is too soon
        env = self.b.get(force=True)
        self.assertTrue(env["throttled"])
        self.now += 11
        env = self.b.get(force=True)
        self.assertFalse(env["throttled"])
        self.assertTrue(env["ok"])

    def test_incompatible_drops_last_good(self):
        self.b.get()
        helpers.set_mode(self.cfg.spare_path, "wrong_major")
        self.now += 11
        env = self.b.get(force=True)
        self.assertIsNone(env["snapshot"])
        self.assertEqual(env["error"]["code"], "incompatible_version")

    def test_identity_change_replaces_snapshot_and_is_flagged(self):
        self.assertFalse(self.b.get()["identity_changed"])
        golden = json.loads(helpers.GOLDEN.read_text(encoding="utf-8"))
        golden["mode"] = "live"
        other = self.cfg.spare_path / "other.json"
        other.write_text(json.dumps(golden), encoding="utf-8")
        helpers.set_mode(self.cfg.spare_path, "ok", golden=str(other))
        self.now += 11
        env = self.b.get(force=True)
        self.assertEqual(env["snapshot"]["mode"], "live")  # the old demo snapshot is gone
        self.assertTrue(env["identity_changed"])
        helpers.set_mode(self.cfg.spare_path, "exit", code=3)
        self.now += 11
        env = self.b.get(force=True)
        self.assertEqual(env["snapshot"]["mode"], "live")  # never falls back to the discarded one

    def test_transactions_pass_through_untouched_and_are_optional(self):
        contracts = helpers.ROOT / "contract"
        self.assertNotIn("transactions", self.b.get()["snapshot"])  # the minimal stub has none: optional
        want = json.loads((contracts / "transactions.json").read_text(encoding="utf-8"))
        self.assertEqual(want["schema_minor"], 1)
        helpers.set_mode(self.cfg.spare_path, "ok", golden=str(contracts / "transactions.json"))
        self.now += 11
        env = self.b.get(force=True)
        self.assertTrue(env["ok"])
        self.assertEqual(env["snapshot"]["transactions"], want["transactions"])

    def test_envelope_never_carries_account_alias(self):
        golden = json.loads(helpers.GOLDEN.read_text(encoding="utf-8"))
        golden["account_alias"] = "abcdef0123456789abcdef"
        other = self.cfg.spare_path / "aliased.json"
        other.write_text(json.dumps(golden), encoding="utf-8")
        helpers.set_mode(self.cfg.spare_path, "ok", golden=str(other))
        env = self.b.get(force=True)
        self.assertTrue(env["ok"])
        self.assertNotIn("account_alias", env["snapshot"])
        self.assertNotIn("abcdef0123456789", json.dumps(env))
        # the alias still keys the cache: a different one is an identity change
        golden["account_alias"] = "zzzzzzzzzzzzzzzzzzzzzz"
        other.write_text(json.dumps(golden), encoding="utf-8")
        self.now += 11
        env = self.b.get(force=True)
        self.assertTrue(env["identity_changed"])
        self.assertNotIn("zzzzzzzz", json.dumps(env))

    def test_envelope_never_carries_expected_remote(self):
        cfg = type(self.cfg)(**{**self.cfg.__dict__, "expected_remote": "me/private-repo"})
        b = bridge.Bridge(cfg, timeout=10)
        self.addCleanup(b.close)
        self.assertNotIn("private-repo", json.dumps(b.get()))
        self.assertNotIn("expected_remote", json.dumps(b.get()))

    def test_single_flight_and_bounded_waiters(self):
        import threading
        calls = []
        real = bridge.run_exporter

        def slow(*a, **k):
            calls.append(1)
            time.sleep(0.5)
            return real(*a, **k)

        results = []
        with mock.patch.object(bridge, "run_exporter", slow):
            threads = [threading.Thread(target=lambda: results.append(self.b.get())) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(len(calls), 1)  # one subprocess, everyone else reused it or was turned away
        self.assertEqual(len(results), 8)
        self.assertTrue(any(r.get("throttled") for r in results))  # more than MAX_WAITERS were refused


if __name__ == "__main__":
    unittest.main()
