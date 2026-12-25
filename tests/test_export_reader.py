"""D3: the state reader. Directory and git-ref sources, with the S1 rules."""
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from spare.export import fixtures, reader
from spare.export.errors import ExportError
from tests.gitrepo import GitRepo

CANARY = b"CANARY-SECRET-9931"


class Base(unittest.TestCase):
    def code_of(self, fn, *a, **k):
        with self.assertRaises(ExportError) as cm:
            fn(*a, **k)
        return cm.exception.code


class Directory(Base):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self._tmp.name, "s")
        fixtures.write(self.dir, "healthy")

    def tearDown(self):
        self._tmp.cleanup()

    def test_reads_exactly_the_allowlist(self):
        for name in ("plaid/access-token.json", ".env", "my_token.json", "decisions.jsonl", "brain.json",
                     "outbox/1.json", "categories.json"):
            full = os.path.join(self.dir, *name.split("/"))
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as f:
                f.write(CANARY)
        got = reader.read_directory(self.dir)
        self.assertEqual(set(got.files), {"ledger.jsonl", "config.toml", "flags.json", "targets.json",
                                          "valuation.json", "last_run.json", "shadow.jsonl"})
        blob = b"".join(got.files.values()) + b"".join((got.proposals or {}).values())
        self.assertNotIn(CANARY, blob)
        self.assertEqual(got.source, "directory")
        self.assertIsNone(got.commit)
        self.assertEqual(set(got.proposals), {"fixture0001.json"})

    def test_allowlist_constant_is_what_the_task_says(self):
        self.assertEqual(set(reader.ALLOWED_FILES), {
            "ledger.jsonl", "flags.json", "config.toml", "targets.json", "valuation.json",
            "last_run.json", "go_live.json", "shadow.jsonl"})
        for name in reader.ALLOWED_FILES:
            for bad in ("token", ".env", "plaid"):
                self.assertNotIn(bad, name)

    def test_missing_directory_and_missing_ledger(self):
        self.assertEqual(self.code_of(reader.read_directory, os.path.join(self._tmp.name, "nope")),
                         "state_unreadable")
        os.remove(os.path.join(self.dir, "ledger.jsonl"))
        got = reader.read_directory(self.dir)
        self.assertNotIn("ledger.jsonl", got.files)  # the builder turns this into state_empty

    def test_no_proposals_directory_means_none(self):
        empty = os.path.join(self._tmp.name, "e")
        fixtures.write(empty, "empty")
        self.assertIsNone(reader.read_directory(empty).proposals)

    def test_oversized_file_is_rejected(self):
        self.assertEqual(self.code_of(reader.read_directory, self.dir, caps={"ledger.jsonl": 100}),
                         "state_unreadable")
        self.assertEqual(self.code_of(reader.read_directory, self.dir, caps={"proposals": 10}),
                         "state_unreadable")

    def test_symlink_is_rejected(self):
        target = os.path.join(self._tmp.name, "outside.json")
        with open(target, "wb") as f:
            f.write(CANARY)
        link = os.path.join(self.dir, "flags.json")
        os.remove(link)
        try:
            os.symlink(target, link)
        except OSError:
            self.skipTest("this account cannot create symlinks")
        self.assertEqual(self.code_of(reader.read_directory, self.dir), "state_unreadable")

    def test_a_directory_named_like_a_file_is_rejected(self):
        os.remove(os.path.join(self.dir, "targets.json"))
        os.mkdir(os.path.join(self.dir, "targets.json"))
        self.assertEqual(self.code_of(reader.read_directory, self.dir), "state_unreadable")

    def test_too_many_proposals(self):
        for i in range(reader.MAX_PROPOSALS + 1):
            with open(os.path.join(self.dir, "proposals", f"p{i}.json"), "w") as f:
                f.write("{}")
        self.assertEqual(self.code_of(reader.read_directory, self.dir), "state_unreadable")


class Remote(unittest.TestCase):
    def test_accepts_github_https_and_ssh_only(self):
        good = ["https://github.com/owner/repo", "https://github.com/owner/repo.git",
                "https://GitHub.com/Owner/Repo.git", "git@github.com:owner/repo.git",
                "ssh://git@github.com/owner/repo.git"]
        for url in good:
            with self.subTest(url):
                self.assertEqual(reader.parse_remote(url)[0].lower(), "owner", url)

    def test_rejects_everything_else(self):
        bad = ["https://evil.example/owner/repo", "https://github.com.evil.example/owner/repo",
               "https://evil.example/github.com/owner/repo", "https://github.com@evil.example/owner/repo",
               "https://user:pw@github.com/owner/repo", "https://github.com:444/owner/repo",
               "http://github.com/owner/repo", "git://github.com/owner/repo", "file:///c:/x/owner/repo",
               "ext::sh -c id", "/some/local/path/owner/repo", "ssh://evil@github.com/owner/repo",
               "git@github.com.evil.example:owner/repo.git", "git@evil.example:owner/repo.git",
               "https://github.com/owner/repo/extra", "https://github.com/owner", "https://github.com/",
               "https://github.com/owner/repo?x=1", "https://github.com/owner/repo#f",
               "https://github.com\\@evil.example/owner/repo", "https://github.com/owner/repo\n",
               "https://github.com/../repo", "", "https://githu\u0431.com/owner/repo"]
        for url in bad:
            with self.subTest(url):
                self.assertIsNone(reader.parse_remote(url), url)


class Git(Base):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.src = os.path.join(self._tmp.name, "s")
        fixtures.write(self.src, "healthy")
        self.repo = GitRepo()
        self.repo.copy_dir(self.src)
        self.repo.write("plaid/access-token.json", CANARY)
        self.repo.write(".env", CANARY)
        self.repo.write("my_token.json", CANARY)
        self.sha = self.repo.commit()

    def tearDown(self):
        self.repo.close()
        self._tmp.cleanup()

    def read(self, ref="state", remote="owner/repo", **kw):
        return reader.read_git(self.repo.path, ref, remote, **kw)

    def test_reads_the_allowlist_from_one_resolved_sha(self):
        got = self.read()
        self.assertEqual(got.source, "git")
        self.assertEqual(got.commit, self.sha)
        want = reader.read_directory(self.src)
        crlf, lf = bytes([13, 10]), bytes([10])  # git may normalise line endings on Windows
        strip = lambda d: {k: v.replace(crlf, lf) for k, v in d.items()}
        self.assertEqual(strip(got.files), strip(want.files))
        self.assertEqual(strip(got.proposals), strip(want.proposals))
        blob = b"".join(got.files.values()) + b"".join(got.proposals.values())
        self.assertNotIn(CANARY, blob)

    def test_pinned_to_the_sha_even_if_the_branch_moves_afterwards(self):
        got = self.read(ref=self.sha)
        self.repo.write("flags.json", '{"paused": true}')
        self.repo.commit("later")
        self.assertEqual(got.files, self.read(ref=self.sha).files)

    def test_does_not_check_anything_out(self):
        os.remove(os.path.join(self.repo.path, "flags.json"))  # the working tree differs; the ref is what counts
        got = self.read()
        self.assertIn("flags.json", got.files)
        self.assertFalse(os.path.exists(os.path.join(self.repo.path, "flags.json")))

    def test_wrong_remote_hosts_are_refused_before_anything_is_read(self):
        for url in ("https://evil.example/owner/repo", "https://github.com.evil.example/owner/repo",
                    "git://github.com/owner/repo", "http://github.com/owner/repo"):
            with self.subTest(url):
                self.repo.git("remote", "set-url", "origin", url)
                self.assertEqual(self.code_of(self.read), "remote_mismatch")

    def test_wrong_owner_repo_and_missing_remote(self):
        self.assertEqual(self.code_of(self.read, remote="owner/other"), "remote_mismatch")
        self.assertEqual(self.code_of(self.read, remote="evil/repo"), "remote_mismatch")
        self.repo.git("remote", "remove", "origin")
        self.assertEqual(self.code_of(self.read), "remote_mismatch")

    def test_every_url_of_the_remote_must_match(self):
        self.repo.git("remote", "set-url", "--add", "origin", "https://evil.example/owner/repo")
        self.assertEqual(self.code_of(self.read), "remote_mismatch")

    def test_expected_remote_must_be_owner_slash_repo(self):
        for bad in ("", "owner", "a/b/c", "--upload-pack=x/y", "owner/repo extra"):
            with self.subTest(bad):
                self.assertEqual(self.code_of(self.read, remote=bad), "usage")

    def test_bad_refs(self):
        for ref in ("", "-x", "--output=x", "a b", "state;rm", "state..main", "no-such-branch", "x" * 300):
            with self.subTest(ref):
                self.assertIn(self.code_of(self.read, ref=ref), ("usage", "state_unreadable"))

    def test_symlink_entry_is_rejected(self):
        self.repo.git("rm", "-q", "--cached", "flags.json")
        self.repo.add_raw("120000", "flags.json", b"../../etc/passwd")
        self.repo.commit("symlink", add=False)
        self.assertEqual(self.code_of(self.read), "state_unreadable")

    def test_symlink_inside_proposals_is_rejected(self):
        self.repo.add_raw("120000", "proposals/evil.json", b"../ledger.jsonl")
        self.repo.commit("symlink", add=False)
        self.assertEqual(self.code_of(self.read), "state_unreadable")

    def test_symlink_named_proposals_is_rejected(self):
        self.repo.git("rm", "-rq", "--cached", "proposals")
        self.repo.add_raw("120000", "proposals", b"../x")
        self.repo.commit("symlink", add=False)
        self.assertEqual(self.code_of(self.read), "state_unreadable")

    def test_submodule_entry_is_rejected(self):
        self.repo.git("rm", "-q", "--cached", "targets.json")
        self.repo.add_submodule_entry("targets.json")
        self.repo.commit("submodule", add=False)
        self.assertEqual(self.code_of(self.read), "state_unreadable")

    def test_tree_where_a_file_should_be_is_rejected(self):
        self.repo.git("rm", "-q", "--cached", "last_run.json")
        self.repo.add_raw("100644", "last_run.json/x", b"{}")
        self.repo.commit("tree", add=False)
        self.assertEqual(self.code_of(self.read), "state_unreadable")

    def test_symlink_in_a_file_we_never_read_is_ignored(self):
        self.repo.add_raw("120000", "decisions.jsonl", b"../x")
        self.repo.add_submodule_entry("vendor")
        self.repo.commit("ignored", add=False)
        self.assertEqual(self.read().commit, self.repo.git("rev-parse", "HEAD"))

    def test_oversized_blob_is_rejected_by_size_not_by_reading_it(self):
        self.assertEqual(self.code_of(self.read, caps={"ledger.jsonl": 100}), "state_unreadable")
        with mock.patch.object(reader, "_read_blobs", side_effect=AssertionError("read a big blob")):
            self.assertEqual(self.code_of(self.read, caps={"ledger.jsonl": 100}), "state_unreadable")

    def test_missing_ledger_is_reported_by_the_builder_not_here(self):
        self.repo.git("rm", "-q", "ledger.jsonl")
        self.repo.commit("no ledger")
        self.assertNotIn("ledger.jsonl", self.read().files)

    def test_git_unavailable(self):
        with mock.patch.object(reader, "GIT_EXE", "git-does-not-exist-9931"):
            self.assertEqual(self.code_of(self.read), "git_unavailable")

    def test_not_a_repository_and_missing_path(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.code_of(reader.read_git, d, "state", "owner/repo"), "remote_mismatch")
        self.assertEqual(self.code_of(reader.read_git, os.path.join(self._tmp.name, "nope"), "state",
                                      "owner/repo"), "state_unreadable")


class HardenedFetch(Base):
    def setUp(self):
        self.repo = GitRepo()
        self.repo.write("ledger.jsonl", "")
        self.repo.commit()
        self.calls = []

    def tearDown(self):
        self.repo.close()

    def runner(self, fail=False):
        def run(cmd, **kw):
            self.calls.append((cmd, kw))
            if "fetch" in cmd:
                return subprocess.CompletedProcess(cmd, 128 if fail else 0, b"",
                                                   b"fatal: unable to access 'https://x'")
            return subprocess.run(cmd, **kw)
        return run

    def test_fetch_flags_env_and_overrides(self):
        self.repo.git("update-ref", "refs/remotes/origin/state", "HEAD")
        reader.read_git(self.repo.path, "origin/state", "owner/repo", fetch=True, run=self.runner())
        cmd, kw = next(c for c in self.calls if "fetch" in c[0])
        self.assertIn("--no-tags", cmd)
        self.assertIn("--no-recurse-submodules", cmd)
        self.assertIn("origin", cmd)
        self.assertIn("+refs/heads/state:refs/remotes/origin/state", cmd)
        text = " ".join(cmd)
        for want in ("core.fsmonitor=false", "core.hooksPath=", "core.sshCommand=", "protocol.allow=never"):
            self.assertIn(want, text)
        self.assertEqual(kw["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertIn("BatchMode=yes", kw["env"]["GIT_SSH_COMMAND"])
        self.assertIsNotNone(kw.get("timeout"))

    def test_every_git_call_is_hardened_and_env_is_scrubbed(self):
        with mock.patch.dict(os.environ, {"GIT_DIR": "C:/elsewhere", "GIT_SSH_COMMAND": "evil",
                                          "GIT_ASKPASS": "x"}):
            reader.read_git(self.repo.path, "state", "owner/repo", run=self.runner())
        self.assertTrue(self.calls)
        for cmd, kw in self.calls:
            self.assertIn("core.fsmonitor=false", " ".join(cmd))
            self.assertNotIn("GIT_DIR", kw["env"])
            self.assertNotIn("GIT_ASKPASS", kw["env"])
            self.assertNotEqual(kw["env"]["GIT_SSH_COMMAND"], "evil")

    def test_fetch_failure_is_its_own_code_and_does_not_leak_stderr(self):
        with self.assertRaises(ExportError) as cm:
            reader.read_git(self.repo.path, "origin/state", "owner/repo", fetch=True,
                            run=self.runner(fail=True))
        self.assertEqual(cm.exception.code, "fetch_failed")
        self.assertNotIn("unable to access", str(cm.exception))

    def test_fetch_needs_an_origin_branch_ref(self):
        self.assertEqual(self.code_of(reader.read_git, self.repo.path, "state", "owner/repo", fetch=True,
                                      run=self.runner()), "usage")
        self.assertFalse(any("fetch" in c[0] for c in self.calls))

    def test_remote_is_checked_before_fetching(self):
        self.repo.git("remote", "set-url", "origin", "https://evil.example/owner/repo")
        self.assertEqual(self.code_of(reader.read_git, self.repo.path, "origin/state", "owner/repo",
                                      fetch=True, run=self.runner()), "remote_mismatch")
        self.assertFalse(any("fetch" in c[0] for c in self.calls))


if __name__ == "__main__":
    unittest.main()
