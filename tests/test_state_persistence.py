"""The workflows must never lose, or quietly skip, the state branch.

Each job checks out `state`, does its work and pushes the result. Two failures used to be silent:
- three failed pushes ended with a successful step (the loop's last command was a `git pull`), so a
  placed order could be missing from the published ledger while the run looked green;
- any failure of `git ls-remote` was read as "no state branch yet", so a network or auth blip could
  start a brand-new ledger.

These run the workflows' own bash steps against a throwaway local remote.
"""
import os
import pathlib
import re
import shutil
import stat
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"

# workflow file, checkout step, commit step, a file that job's commit step publishes
JOBS = (
    ("invest.yml", "Check out the state branch", "Commit the ledger to the state branch", "ledger.jsonl"),
    ("bot.yml", "Check out the state branch", "Commit decisions to the state branch", "flags.json"),
    ("brain.yml", "Check out the state branch", "Commit the result to the state branch", "brain.json"),
)


def step(workflow: str, name: str) -> str:
    text = (WORKFLOWS / workflow).read_text()
    m = re.search(r"- name: " + re.escape(name) + r"\n(?:.*\n)*?\s+run: \|\n((?:\s{10}.*\n|\n)+)", text)
    assert m, f"{workflow}: no step named {name!r}"
    return "\n".join(line[10:] for line in m.group(1).splitlines())


@unittest.skipUnless(shutil.which("git"), "needs git")
@unittest.skipIf(os.name == "nt", "these are the workflows' bash steps, which run on Linux runners")
class StatePersistenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name.replace("\\", "/")  # bash eats backslashes in Windows paths
        self.remote = self.dir + "/remote.git"
        self.work = self.dir + "/work"
        self.env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": os.devnull}
        self.sh(f"git init -q --bare {self.remote} && git init -q -b main {self.work}", self.dir)
        self.sh(f"echo code > app.py && git add . && git commit -qm init && git remote add origin {self.remote} "
                "&& git push -q origin main", self.work)

    def run_script(self, script, cwd):
        # GitHub's default shell for `run:` is `bash -eo pipefail`.
        return subprocess.run(["bash", "-eo", "pipefail", "-c", script], cwd=cwd, env=self.env,
                              capture_output=True, text=True)

    def sh(self, script, cwd):
        r = self.run_script(script, cwd)
        if r.returncode:
            self.fail(f"{script!r} failed: {r.stderr}")
        return r

    def start_state(self):
        """Publish an initial state branch the way the invest job's first run does."""
        self.sh(step("invest.yml", "Check out the state branch"), self.work)
        self.sh("echo '{}' > state/seed.json && git -C state add seed.json && git -C state commit -qm seed "
                "&& git -C state push -q origin state", self.work)
        self.sh("git worktree remove --force state && git branch -D state", self.work)

    def reject_pushes(self, first_only=False):
        """A remote that refuses pushes to `state` (always, or just the first time)."""
        counter = os.path.join(self.dir, "rejected-once")
        body = (f'[ -e "{counter}" ] && exit 0; touch "{counter}"; ' if first_only else "")
        hook = os.path.join(self.remote, "hooks", "pre-receive")
        pathlib.Path(hook).write_text(
            "#!/bin/sh\nwhile read old new ref; do\n"
            f'  if [ "$ref" = refs/heads/state ]; then {body}echo "push refused" >&2; exit 1; fi\n'
            "done\nexit 0\n")
        os.chmod(hook, os.stat(hook).st_mode | stat.S_IEXEC)

    def test_a_push_that_keeps_failing_fails_the_step(self):
        for workflow, checkout, commit, filename in JOBS:
            with self.subTest(workflow):
                self.start_state() if not self.remote_has_state() else None
                self.sh(step(workflow, checkout), self.work)
                pathlib.Path(self.work, "state", filename).write_text('{"n": 1}\n')
                try:
                    self.reject_pushes()
                    r = self.run_script(step(workflow, commit), self.work)
                    self.assertNotEqual(r.returncode, 0, "a lost push must not look like success")
                    self.assertIn("::error::", r.stdout + r.stderr)
                finally:
                    self.clean_up()

    def test_a_push_that_fails_once_is_retried(self):
        for workflow, checkout, commit, filename in JOBS:
            with self.subTest(workflow):
                self.start_state() if not self.remote_has_state() else None
                self.sh(step(workflow, checkout), self.work)
                pathlib.Path(self.work, "state", filename).write_text('{"n": 1}\n')
                try:
                    self.reject_pushes(first_only=True)
                    self.sh(step(workflow, commit), self.work)
                    files = self.sh("git ls-tree -r --name-only state", self.remote).stdout.split()
                    self.assertIn(filename, files)
                finally:
                    self.clean_up()

    def test_an_unreachable_remote_is_not_mistaken_for_a_missing_state_branch(self):
        for workflow, checkout, _commit, _filename in JOBS:
            with self.subTest(workflow):
                self.sh(f"git remote set-url origin {self.dir}/does-not-exist.git", self.work)
                r = self.run_script(step(workflow, checkout), self.work)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("::error::", r.stdout + r.stderr)
                self.assertFalse(os.path.exists(os.path.join(self.work, "state")),
                                 "must not start a new ledger when it could not look")
                self.sh(f"git remote set-url origin {self.remote}", self.work)

    def test_a_genuinely_missing_state_branch_is_still_fine(self):
        r = self.run_script(step("invest.yml", "Check out the state branch"), self.work)
        self.assertEqual(r.returncode, 0, r.stderr)  # invest creates the branch on its first run
        self.assertTrue(os.path.isdir(os.path.join(self.work, "state")))
        self.sh("git worktree remove --force state", self.work)  # an empty orphan has no branch ref yet
        for workflow in ("bot.yml", "brain.yml"):
            with self.subTest(workflow):
                r = self.run_script(step(workflow, "Check out the state branch"), self.work)
                self.assertEqual(r.returncode, 0, r.stderr)  # nothing to do yet, and no state dir made
                self.assertFalse(os.path.exists(os.path.join(self.work, "state")))

    # ---- helpers -----------------------------------------------------------------------------

    def remote_has_state(self) -> bool:
        return self.run_script("git rev-parse --verify -q refs/heads/state", self.remote).returncode == 0

    def clean_up(self):
        """Leave the remote without the hook and the work repo without a state worktree."""
        hook = os.path.join(self.remote, "hooks", "pre-receive")
        if os.path.exists(hook):
            os.remove(hook)
        counter = os.path.join(self.dir, "rejected-once")
        if os.path.exists(counter):
            os.remove(counter)
        self.run_script("git worktree remove --force state; git branch -D state", self.work)


if __name__ == "__main__":
    unittest.main()
