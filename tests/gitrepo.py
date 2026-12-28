"""A throwaway local git repository for exporter tests. Offline: nothing here touches a network."""
import os
import subprocess
import tempfile

IDENT = ["-c", "user.name=Test", "-c", "user.email=test.invalid"]


class GitRepo:
    def __init__(self, remote="https://github.com/owner/repo.git"):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = self._tmp.name
        self.git("init", "-q", "-b", "state")
        if remote:
            self.git("remote", "add", "origin", remote)

    def close(self):
        self._tmp.cleanup()

    def git(self, *args, input=None):
        r = subprocess.run(["git", *IDENT, "-C", self.path, *args], input=input, capture_output=True)
        if r.returncode:
            raise RuntimeError(r.stderr.decode(errors="replace"))
        return r.stdout.decode().strip()

    def write(self, name, data):
        full = os.path.join(self.path, *name.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode())

    def add_raw(self, mode, name, data=b"x"):
        """Stage an entry with an exact mode (120000 symlink) without needing OS symlink support."""
        oid = self.git("hash-object", "-w", "--stdin", input=data)
        self.git("update-index", "--add", "--cacheinfo", f"{mode},{oid},{name}")

    def add_submodule_entry(self, name):
        self.git("update-index", "--add", "--cacheinfo", f"160000,{'a' * 40},{name}")

    def commit(self, message="state", add=True):
        if add:
            self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def copy_dir(self, source):
        for dirpath, _, files in os.walk(source):
            for f in files:
                full = os.path.join(dirpath, f)
                rel = os.path.relpath(full, source).replace(os.sep, "/")
                with open(full, "rb") as fh:
                    self.write(rel, fh.read())
