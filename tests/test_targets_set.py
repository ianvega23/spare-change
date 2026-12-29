"""`spare targets set` (docs/adr/0008): the refusal matrix, the SAVE prompt, one commit, concurrent pushes.

Offline: "GitHub" is a bare repository in a temp folder. git's url.<base>.insteadOf (passed through the
environment) sends https://github.com/owner/repo.git there, so the real remote check runs unchanged."""
import io
import json
import os
import pathlib
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

from spare import targets_set
from spare.export import fixtures

GOOD = ["VTI=3500", "VXUS=2000", "BND=2000", "SGOV=1500", "VNQ=1000"]
URL = "https://github.com/owner/repo.git"
NOW = datetime(2026, 12, 29, 15, 0, tzinfo=timezone.utc)


def git(*args, cwd=None, env=None):
    r = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True)
    if r.returncode:
        raise RuntimeError(r.stderr.decode(errors="replace"))
    return r.stdout.decode().strip()


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self._tmp.name)
        self.bare = root / "github.git"
        git("init", "-q", "--bare", "-b", "state", str(self.bare))
        self.env = {**os.environ, "GIT_CONFIG_COUNT": "1",
                    "GIT_CONFIG_KEY_0": f"url.{self.bare.as_uri()}.insteadOf", "GIT_CONFIG_VALUE_0": URL,
                    "GIT_AUTHOR_NAME": "Owner", "GIT_AUTHOR_EMAIL": "owner@example.invalid",
                    "GIT_COMMITTER_NAME": "Owner", "GIT_COMMITTER_EMAIL": "owner@example.invalid",
                    "GIT_TERMINAL_PROMPT": "0"}
        self.env.pop("SPARE_EXPECTED_REMOTE", None)
        # The state branch, seeded from the "empty" fixture (no targets) minus nothing else.
        self.seed = root / "seed"
        fixtures.write(str(self.seed), "empty")
        (self.seed / "targets.json").unlink(missing_ok=True)
        git("init", "-q", "-b", "state", cwd=self.seed, env=self.env)
        git("add", "-A", cwd=self.seed, env=self.env)
        git("commit", "-q", "-m", "seed", cwd=self.seed, env=self.env)
        git("push", "-q", str(self.bare), "state", cwd=self.seed, env=self.env)
        # The owner's local copy: only its origin URL matters.
        self.copy = root / "copy"
        self.copy.mkdir()
        git("init", "-q", cwd=self.copy, env=self.env)
        git("remote", "add", "origin", URL, cwd=self.copy, env=self.env)

    def tearDown(self):
        self._tmp.cleanup()

    def run_set(self, tokens=GOOD, answer="SAVE\n", extra=(), tty=True):
        out = io.StringIO()
        code = targets_set.run([*tokens, "--repo", str(self.copy), "--expected-remote", "owner/repo", *extra],
                               stdin=io.StringIO(answer), stdout=out, environ=self.env, now=NOW, isatty=tty)
        return code, out.getvalue()

    def remote_file(self, name):
        try:
            return git("show", f"state:{name}", cwd=self.bare, env=self.env)
        except RuntimeError:
            return None

    def remote_log(self):
        return git("log", "--format=%an <%ae>|%s|%b", "state", cwd=self.bare, env=self.env).splitlines()

    def push_seed_change(self, name, data):
        (self.seed / name).parent.mkdir(parents=True, exist_ok=True)
        (self.seed / name).write_text(data, encoding="utf-8")
        git("add", "-A", cwd=self.seed, env=self.env)
        git("commit", "-q", "-m", f"add {name}", cwd=self.seed, env=self.env)
        git("push", "-q", str(self.bare), "state", cwd=self.seed, env=self.env)


class Saves(Base):
    def test_saves_once_with_one_plain_commit(self):
        code, out = self.run_set()
        self.assertEqual(code, 0, out)
        self.assertIn("Saved.", out)
        self.assertIn("Type SAVE", out)
        data = json.loads(self.remote_file("targets.json"))
        self.assertEqual(data, {"targets": {"BND": 0.2, "SGOV": 0.15, "VNQ": 0.1, "VTI": 0.35, "VXUS": 0.2},
                                "source": "owner_cli", "approved_at": "2026-12-29T15:00:00+00:00"})
        last = self.remote_file("decisions.jsonl").splitlines()[-1]
        self.assertEqual(json.loads(last), {"type": "seed_targets", "at": "2026-12-29T15:00:00+00:00", "by": "owner_cli"})
        log = self.remote_log()
        self.assertEqual(len(log), 2)
        self.assertEqual(log[0], "Owner <owner@example.invalid>|Save starting targets (spare targets set)|")
        changed = git("show", "--name-only", "--format=", "state", cwd=self.bare, env=self.env).splitlines()
        self.assertEqual(sorted(changed), ["decisions.jsonl", "targets.json"])

    def test_the_state_reader_accepts_what_it_wrote(self):
        from spare.core.state import State
        from spare.core import config as config_mod, guard
        self.run_set()
        with tempfile.TemporaryDirectory() as tmp:
            git("clone", "-q", "--branch", "state", str(self.bare), tmp, env=self.env)
            targets = State(tmp).targets()
            self.assertEqual(guard.validate_targets(targets, config_mod.load_universe()), [])
            self.assertEqual(guard.classify({}, targets), "big")  # the first allocation still counts as big later

    def test_rejected_push_is_retried_after_checking_again(self):
        real = targets_set._git
        calls = {"n": 0}

        def racing(args, cwd, environ, timeout=targets_set.GIT_TIMEOUT_S):
            if args[:1] == ["push"] and calls["n"] == 0:
                calls["n"] += 1
                self.push_seed_change("outbox/x.json", "{}")  # someone else lands first
            return real(args, cwd, environ, timeout)
        with mock.patch.object(targets_set, "_git", racing):
            code, out = self.run_set()
        self.assertEqual(code, 0, out)
        self.assertIn("Checking again", out)
        self.assertEqual(out.count("Type SAVE"), 1)
        self.assertIsNotNone(self.remote_file("outbox/x.json"))
        self.assertIsNotNone(self.remote_file("targets.json"))

    def test_a_concurrent_seed_is_refused_on_the_retry(self):
        real = targets_set._git
        done = {"n": 0}

        def racing(args, cwd, environ, timeout=targets_set.GIT_TIMEOUT_S):
            if args[:1] == ["push"] and done["n"] == 0:
                done["n"] += 1
                self.push_seed_change("targets.json", '{"targets": {"VTI": 1.0}}')
            return real(args, cwd, environ, timeout)
        with mock.patch.object(targets_set, "_git", racing):
            code, out = self.run_set()
        self.assertEqual(code, 4, out)
        self.assertEqual(json.loads(self.remote_file("targets.json")), {"targets": {"VTI": 1.0}})

    def test_gives_up_after_three_rejections(self):
        real = targets_set._git
        n = {"i": 0}

        def racing(args, cwd, environ, timeout=targets_set.GIT_TIMEOUT_S):
            if args[:1] == ["push"]:
                n["i"] += 1
                self.push_seed_change(f"outbox/{n['i']}.json", "{}")
            return real(args, cwd, environ, timeout)
        with mock.patch.object(targets_set, "_git", racing):
            code, out = self.run_set()
        self.assertEqual((code, n["i"]), (7, 3))
        self.assertIsNone(self.remote_file("targets.json"))


class Refuses(Base):
    def assertNothingSaved(self):
        self.assertIsNone(self.remote_file("targets.json"))
        self.assertFalse(any(targets_set.COMMIT_MESSAGE in line for line in self.remote_log()))

    def test_existing_targets_in_any_form(self):
        for data in ('{"targets": {"VTI": 1.0}}', "not json", "{}", ""):
            with self.subTest(data=data):
                self.setUp()
                self.push_seed_change("targets.json", data)
                code, out = self.run_set()
                self.assertEqual(code, 4, out)
                self.assertNotIn("Type SAVE", out)
                self.tearDown()

    def test_pending_or_unreadable_proposal(self):
        for data in ('{"id": "p1", "status": "pending", "expires_at": "2020-01-01T00:00:00+00:00"}', "garbage"):
            with self.subTest(data=data):
                self.setUp()
                self.push_seed_change("proposals/p1.json", data)
                code, out = self.run_set()
                self.assertEqual(code, 5, out)
                self.assertNothingSaved()
                self.tearDown()

    def test_decided_proposals_do_not_block(self):
        self.push_seed_change("proposals/p1.json", '{"id": "p1", "status": "skipped"}')
        self.assertEqual(self.run_set()[0], 0)

    def test_guard_refusals(self):
        for tokens in (["VTI=3600", "VXUS=1900", "BND=2000", "SGOV=1500", "VNQ=1000"],
                       ["VTI=3500", "VXUS=3500", "BND=2000", "SGOV=1000"],
                       ["VTI=3500", "VXUS=2000", "BND=2000", "SGOV=1500", "ZZZZ=1000"],
                       ["VTI=3450", "VXUS=2050", "BND=2000", "SGOV=1500", "VNQ=1000"],
                       ["VTI=3500", "VXUS=2000", "BND=2000", "SGOV=1500", "VNQ=900"],
                       ["VTI=3500", "VXUS=2000", "BND=2000", "SGOV=1500", "VNQ=1000", "VOO=0"]):
            with self.subTest(tokens=tokens):
                code, out = self.run_set(tokens)
                self.assertEqual(code, 3, out)
                self.assertNotIn("Type SAVE", out)
        self.assertNothingSaved()

    def test_limits_come_from_the_cloned_config(self):
        self.push_seed_change("config.toml", "[limits]\nmin_holdings = 6\n")
        code, out = self.run_set()
        self.assertEqual(code, 3, out)
        self.assertIn("at least 6", out)

    def test_invalid_config(self):
        self.push_seed_change("config.toml", "surprise = 1\n")
        self.assertEqual(self.run_set()[0], 3)
        self.assertNothingSaved()

    def test_anything_but_save_cancels(self):
        for answer in ("save\n", "SAVE it\n", "\n", "", "yes\n"):
            with self.subTest(answer=answer):
                code, out = self.run_set(answer=answer)
                self.assertEqual(code, 8, out)
        self.assertNothingSaved()

    def test_needs_a_terminal(self):
        code, out = self.run_set(tty=False)
        self.assertEqual(code, 2)
        self.assertNothingSaved()

    def test_usage(self):
        for tokens in ([], ["VTI"], ["vti=3500"], ["VTI=3500", "VTI=100"], ["VTI=10001"], ["VTI=35.5"],
                       ["VTI=3500;rm"], ["--force"], [f"Z{i}=100" for i in range(51)]):
            with self.subTest(tokens=tokens):
                self.assertEqual(self.run_set(tokens)[0], 2)
        self.assertEqual(self.run_set(extra=("--branch", "../x"))[0], 2)
        self.assertNothingSaved()

    def test_wrong_or_missing_remote(self):
        out = io.StringIO()
        code = targets_set.run([*GOOD, "--repo", str(self.copy), "--expected-remote", "someone/else"],
                               stdin=io.StringIO("SAVE\n"), stdout=out, environ=self.env, now=NOW, isatty=True)
        self.assertEqual(code, 6)
        code = targets_set.run([*GOOD, "--repo", str(self.copy)], stdin=io.StringIO("SAVE\n"), stdout=io.StringIO(),
                               environ=self.env, now=NOW, isatty=True)
        self.assertEqual(code, 2)
        git("remote", "set-url", "origin", "https://x-token:secret@github.com/owner/repo.git", cwd=self.copy, env=self.env)
        out = io.StringIO()
        code = targets_set.run([*GOOD, "--repo", str(self.copy), "--expected-remote", "owner/repo"],
                               stdin=io.StringIO("SAVE\n"), stdout=out, environ=self.env, now=NOW, isatty=True)
        self.assertEqual(code, 6)
        self.assertNotIn("secret", out.getvalue())
        self.assertNothingSaved()

    def push_link(self, name, target):
        r = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.seed, env=self.env,
                           input=target.encode(), capture_output=True)
        oid = r.stdout.decode().strip()
        git("update-index", "--add", "--cacheinfo", f"120000,{oid},{name}", cwd=self.seed, env=self.env)
        git("commit", "-q", "-m", f"link {name}", cwd=self.seed, env=self.env)
        git("push", "-q", str(self.bare), "state", cwd=self.seed, env=self.env)

    def test_links_on_the_state_branch_are_refused(self):
        outside = pathlib.Path(self._tmp.name) / "owner-file.txt"
        for name in ("targets.json.tmp", "decisions.jsonl", "targets.json", "config.toml"):
            with self.subTest(name=name):
                self.setUp()
                outside = pathlib.Path(self._tmp.name) / "owner-file.txt"
                outside.write_text("keep me", encoding="utf-8")
                self.push_link(name, str(outside))
                code, out = self.run_set()
                self.assertIn(code, (4, 6) if name == "targets.json" else (6,), out)
                self.assertEqual(outside.read_text(encoding="utf-8"), "keep me")
                self.assertFalse(any(targets_set.COMMIT_MESSAGE in line for line in self.remote_log()))
                self.tearDown()

    def test_main_is_never_the_target_branch(self):
        for branch in ("main", "master", "HEAD"):
            self.assertEqual(self.run_set(extra=("--branch", branch))[0], 2)
        self.assertNothingSaved()

    def test_push_timeout_says_it_may_have_landed(self):
        real = targets_set._git

        def slow(args, cwd, environ, timeout=targets_set.GIT_TIMEOUT_S):
            if args[:1] == ["push"]:
                raise targets_set.GitTimeout()
            return real(args, cwd, environ, timeout)
        with mock.patch.object(targets_set, "_git", slow):
            code, out = self.run_set()
        self.assertEqual(code, 7)
        self.assertIn("may still have landed", out)

    def test_ctrl_c_at_the_prompt_cancels_cleanly(self):
        class Interrupt(io.StringIO):
            def readline(self, *a):
                raise KeyboardInterrupt
        out = io.StringIO()
        code = targets_set.run([*GOOD, "--repo", str(self.copy), "--expected-remote", "owner/repo"],
                               stdin=Interrupt(), stdout=out, environ=self.env, now=NOW, isatty=True)
        self.assertEqual(code, 8)
        self.assertNothingSaved()

    def test_missing_branch(self):
        self.assertEqual(self.run_set(extra=("--branch", "nope"))[0], 6)


class Wiring(unittest.TestCase):
    def test_cli_routes_set_and_keeps_check(self):
        from spare import cli
        with mock.patch.object(targets_set, "main", return_value=8) as m:
            self.assertEqual(cli.main(["targets", "set", "VTI=10000"]), 8)
        m.assert_called_once_with(["VTI=10000"])

    def test_never_imported_by_the_site_or_the_check(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        for path in [root / "spare" / "targets_cli.py", *(root / "dashboard").rglob("*.py"), *(root / "dashboard" / "web").glob("*.js")]:
            self.assertNotIn("targets_set", path.read_text(encoding="utf-8"), path)


if __name__ == "__main__":
    unittest.main()
