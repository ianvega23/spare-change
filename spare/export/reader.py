"""Read state files for the exporter, from a directory or from a git ref. Read-only, allowlisted.

The rules (docs/snapshot-v1.md, "Exporter notes"):
- Only the names in ALLOWED_FILES, plus `proposals/*.json`, are ever opened. `plaid/`, anything with
  `token` in its name, `.env`, outbox, decisions and the rest are never listed, read or hashed.
- Symlinks, submodules and trees where a file belongs are errors, not skipped. Each file has a size
  cap, checked before the content is read (`git cat-file --batch-check` for git).
- A git ref is resolved to one commit SHA first and every blob is read from that SHA with
  `git cat-file`; nothing is checked out, so no hook, filter or smudge program can run.
- The repository's `origin` must be https or ssh to exactly github.com and be the expected
  owner/repo, or nothing is read (and nothing is fetched).
- Every git call runs the absolute path of git found on PATH (refused if it sits inside the working
  directory or the repository), with `GIT_*` variables from the caller's environment dropped,
  replace refs ignored, and these settings overridden on the command line: core.fsmonitor,
  core.hooksPath, core.sshCommand, the protocol allow-list, http.sslVerify, core.alternateRefs*,
  gc.auto and maintenance.auto.
- Fetching (`--fetch`) first lists the repository's own (`--local`) config keys and refuses with
  `fetch_failed` unless every key is on a short harmless list (core layout keys, remote.origin.url
  and fetch, branch.*, user.*). So a repo-local credential helper, proxy, askpass, URL rewrite,
  include or remote helper can never run. The owner's system and global config (a credential manager)
  is left alone and still works. The fetch uses `--no-tags --no-recurse-submodules
  --no-write-fetch-head --no-auto-gc --no-auto-maintenance`, never prompts, and updates only
  `refs/remotes/origin/<branch>` in the checkout.
- A git call that times out is killed together with its child processes.

Errors are ExportError with a fixed code. Git's own output never goes into an error.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import stat
import subprocess
import urllib.parse
from dataclasses import dataclass, field

from .errors import ExportError

GIT_EXE = "git"
ALLOWED_FILES = ("ledger.jsonl", "flags.json", "config.toml", "targets.json", "valuation.json",
                 "last_run.json", "go_live.json", "shadow.jsonl")
PROPOSALS_DIR = "proposals"
MAX_PROPOSALS = 500

DEFAULT_CAP = 256 * 1024
CAPS = {"ledger.jsonl": 32 * 1024 * 1024, "shadow.jsonl": 4 * 1024 * 1024, PROPOSALS_DIR: 64 * 1024}
MAX_TREE_LISTING = 4 * 1024 * 1024  # bytes of `git ls-tree` output we will hold

_PROPOSAL_NAME = re.compile(r"[A-Za-z0-9._-]{1,100}\.json")
_DEVICE_NAMES = frozenset(["CON", "PRN", "AUX", "NUL"] + [f"COM{i}" for i in range(1, 10)]
                          + [f"LPT{i}" for i in range(1, 10)])
_REF = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._/-]{0,100}")
_ORIGIN_BRANCH = re.compile(r"origin/([A-Za-z0-9_][A-Za-z0-9._/-]{0,80})")
_EXPECTED = re.compile(r"([A-Za-z0-9._-]{1,100})/([A-Za-z0-9._-]{1,100})")
_SHA = re.compile(r"[0-9a-f]{40}")
_OWNER_REPO = r"([A-Za-z0-9._-]{1,100})/([A-Za-z0-9._-]{1,100}?)(?:\.git)?"
_SCP = re.compile(r"git@github\.com:" + _OWNER_REPO)
_PATH = re.compile(r"/" + _OWNER_REPO)

SSH_COMMAND = "ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=20"
GIT_TIMEOUT = 60
FETCH_TIMEOUT = 120


@dataclass
class StateFiles:
    """What was read. `proposals` is None when the proposals directory does not exist."""
    files: dict[str, bytes] = field(default_factory=dict)
    proposals: dict[str, bytes] | None = None
    source: str = "directory"
    commit: str | None = None


def is_proposal_name(name: str) -> bool:
    """A plain `*.json` name that is not a Windows device (CON, NUL, COM1 ... with or without extension)."""
    return bool(_PROPOSAL_NAME.fullmatch(name)) and name.split(".", 1)[0].upper() not in _DEVICE_NAMES


def _cap(caps: dict | None, name: str) -> int:
    merged = {**CAPS, **(caps or {})}
    return merged.get(name, DEFAULT_CAP)


def _unreadable(detail: str = "") -> ExportError:
    return ExportError("state_unreadable", detail)


# ---- directory -----------------------------------------------------------------------------------

def _is_link(path: str) -> bool:
    return os.path.islink(path) or bool(getattr(os.path, "isjunction", lambda p: False)(path))


def _read_regular(path: str, cap: int) -> bytes | None:
    """The file's bytes, None if absent. A symlink, junction, directory or oversized file is an error."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise _unreadable("lstat") from e
    if stat.S_ISLNK(st.st_mode) or _is_link(path) or not stat.S_ISREG(st.st_mode):
        raise _unreadable("not a regular file")
    if st.st_size > cap:
        raise _unreadable("file over its size cap")
    try:
        with open(path, "rb") as f:
            data = f.read(cap + 1)
    except OSError as e:
        raise _unreadable("read") from e
    if len(data) > cap:
        raise _unreadable("file over its size cap")
    return data


def read_directory(path: str | os.PathLike, *, caps: dict | None = None) -> StateFiles:
    root = os.fspath(path)
    if not os.path.isdir(root) or _is_link(root):
        raise _unreadable("state directory")
    out = StateFiles(source="directory")
    for name in ALLOWED_FILES:
        data = _read_regular(os.path.join(root, name), _cap(caps, name))
        if data is not None:
            out.files[name] = data
    folder = os.path.join(root, PROPOSALS_DIR)
    try:
        folder_stat = os.lstat(folder)
    except FileNotFoundError:
        return out
    if not stat.S_ISDIR(folder_stat.st_mode) or _is_link(folder):
        raise _unreadable("proposals is not a plain directory")
    out.proposals = {}
    names = sorted(n for n in os.listdir(folder) if is_proposal_name(n))
    if len(names) > MAX_PROPOSALS:
        raise _unreadable("too many proposals")
    for name in names:
        data = _read_regular(os.path.join(folder, name), _cap(caps, PROPOSALS_DIR))
        if data is not None:
            out.proposals[name] = data
    return out


# ---- remote check --------------------------------------------------------------------------------

def parse_remote(url: str) -> tuple[str, str] | None:
    """(owner, repo) when `url` is https or ssh to exactly github.com, else None. No userinfo (a token
    in a URL is a secret), no port, no query, no fragment, no look-alike hosts, no other scheme."""
    if not isinstance(url, str) or not url or len(url) > 300 or not url.isascii():
        return None
    if any(c in url for c in "\\ \t\r\n\x00") or any(ord(c) < 32 for c in url):
        return None
    m = _SCP.fullmatch(url)
    if m:
        return m.group(1), m.group(2)
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if parts.query or parts.fragment or "?" in url or "#" in url:
        return None
    netloc = parts.netloc.lower()
    if not ((parts.scheme == "https" and netloc == "github.com")
            or (parts.scheme == "ssh" and netloc == "git@github.com")):
        return None
    m = _PATH.fullmatch(parts.path)
    if not m or ".." in (m.group(1), m.group(2)) or m.group(1) == "." or m.group(2) == ".":
        return None
    return m.group(1), m.group(2)


# ---- git -----------------------------------------------------------------------------------------

def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill the process and everything it started. Best effort; the caller still bounds its wait."""
    try:
        if os.name == "nt":
            root = os.environ.get("SystemRoot", r"C:\Windows")
            subprocess.run([os.path.join(root, "System32", "taskkill.exe"), "/T", "/F", "/PID", str(proc.pid)],
                           capture_output=True, timeout=15)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def _run(cmd, input=None, capture_output=True, env=None, timeout=None):
    """subprocess.run, except a timeout kills the whole process tree so grandchildren cannot hold the
    pipes open and hang the caller."""
    kw = {"start_new_session": True} if os.name != "nt" else {}
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, **kw)
    try:
        out, err = proc.communicate(input, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            for pipe in (proc.stdout, proc.stderr, proc.stdin):
                try:
                    if pipe:
                        pipe.close()
                except OSError:
                    pass
        raise subprocess.TimeoutExpired(cmd, timeout)
    except BaseException:
        _kill_tree(proc)
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def _inside(path: str, folder: str) -> bool:
    try:
        return os.path.commonpath([os.path.realpath(path), os.path.realpath(folder)]) == os.path.realpath(folder)
    except ValueError:  # different drives
        return False


def _resolve_git(repo: str) -> str:
    """Absolute path of git from PATH. Never one inside the working directory or the repository."""
    exe = shutil.which(GIT_EXE, path=os.environ.get("PATH", os.defpath))
    if not exe:
        raise ExportError("git_unavailable")
    exe = os.path.abspath(exe)
    if _inside(exe, os.getcwd()) or _inside(exe, repo):
        raise ExportError("git_unavailable")
    return exe


# Local config keys a fetch tolerates. Anything else (credential.*, http.*, url.*, include*, proxy,
# askpass, remote helpers, extensions ...) could run a program or redirect the fetch, so it refuses.
_SAFE_LOCAL_KEYS = frozenset([
    "core.repositoryformatversion", "core.filemode", "core.bare", "core.logallrefupdates", "core.ignorecase",
    "core.precomposeunicode", "core.symlinks", "core.autocrlf", "core.safecrlf", "core.eol", "core.longpaths",
    "remote.origin.url", "remote.origin.fetch", "user.name", "user.email"])
_SAFE_LOCAL_PATTERN = re.compile(r"branch\..+\.(remote|merge|rebase|vscode-merge-base)")


class _Git:
    def __init__(self, repo: str, run):
        self.repo = repo
        self.run = run or _run
        self.exe = _resolve_git(repo)
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        self.env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_SSH_COMMAND": SSH_COMMAND,
                         "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1",
                         "NoDefaultCurrentDirectoryInExePath": "1"})

    def command(self, *args: str) -> list[str]:
        return [self.exe,
                "--no-replace-objects",
                "-c", "core.fsmonitor=false",
                "-c", f"core.hooksPath={os.devnull}",
                "-c", f"core.sshCommand={SSH_COMMAND}",
                "-c", "core.alternateRefsCommand=",
                "-c", "core.alternateRefsPrefixes=",
                "-c", "http.sslVerify=true",
                "-c", "gc.auto=0",
                "-c", "maintenance.auto=false",
                "-c", "protocol.allow=never",
                "-c", "protocol.https.allow=always",
                "-c", "protocol.ssh.allow=always",
                "-C", self.repo, *args]

    def __call__(self, *args: str, input: bytes | None = None, timeout: int | None = None,
                 fail: str = "state_unreadable") -> bytes:
        try:
            result = self.run(self.command(*args), input=input, capture_output=True, env=self.env,
                              timeout=GIT_TIMEOUT if timeout is None else timeout)
        except (FileNotFoundError, PermissionError) as e:
            raise ExportError("git_unavailable") from e
        except subprocess.TimeoutExpired as e:
            raise ExportError(fail, "git timed out") from e
        except OSError as e:
            raise ExportError("git_unavailable") from e
        if result.returncode != 0:
            raise ExportError(fail, "git failed")
        return result.stdout

    def audit_local_config(self) -> None:
        """Refuse (fetch_failed) unless the repository's own config has only harmless keys."""
        raw = self("config", "--local", "--list", "--name-only", "-z", fail="fetch_failed")
        for key in raw.decode("utf-8", "replace").split("\0"):
            key = key.strip().lower()
            if key and key not in _SAFE_LOCAL_KEYS and not _SAFE_LOCAL_PATTERN.fullmatch(key):
                raise ExportError("fetch_failed", "repository config has a setting a fetch will not trust")


def _parse_tree(raw: bytes) -> dict[str, tuple[str, str, str]]:
    """`git ls-tree -z` output as {name: (mode, type, oid)}."""
    if len(raw) > MAX_TREE_LISTING:
        raise _unreadable("tree listing too large")
    out = {}
    for record in raw.split(b"\0"):
        if not record:
            continue
        try:
            meta, name = record.split(b"\t", 1)
            mode, kind, oid = meta.decode("ascii").split(" ")
            out[name.decode("utf-8")] = (mode, kind, oid)
        except ValueError as e:  # includes UnicodeDecodeError
            raise _unreadable("tree entry") from e
    return out


def _require_blob(entry: tuple[str, str, str]) -> str:
    mode, kind, oid = entry
    if kind != "blob" or mode not in ("100644", "100755") or not _SHA.fullmatch(oid):
        raise _unreadable("symlink, submodule or tree where a file belongs")
    return oid


def _blob_sizes(git: _Git, oids: list[str]) -> dict[str, int]:
    """Sizes straight from the object database (`git cat-file --batch-check`), before any content."""
    if not oids:
        return {}
    raw = git("cat-file", "--batch-check", input=("\n".join(oids) + "\n").encode("ascii"))
    sizes = {}
    for line in raw.decode("ascii", "replace").splitlines():
        parts = line.split(" ")
        if len(parts) != 3 or parts[1] != "blob" or not parts[2].isdigit():
            raise _unreadable("object is not a blob")
        sizes[parts[0]] = int(parts[2])
    if set(sizes) != set(oids):
        raise _unreadable("missing object")
    return sizes


def _read_blobs(git: _Git, oids: list[str]) -> dict[str, bytes]:
    """Content of already size-checked blobs with one `git cat-file --batch`."""
    if not oids:
        return {}
    raw = git("cat-file", "--batch", input=("\n".join(oids) + "\n").encode("ascii"))
    out, pos = {}, 0
    for oid in oids:
        end = raw.find(b"\n", pos)
        if end < 0:
            raise _unreadable("short git output")
        header = raw[pos:end].decode("ascii", "replace").split(" ")
        if len(header) != 3 or header[0] != oid or header[1] != "blob" or not header[2].isdigit():
            raise _unreadable("unexpected git output")
        size = int(header[2])
        start = end + 1
        if start + size > len(raw):
            raise _unreadable("short git output")
        out[oid] = raw[start:start + size]
        pos = start + size + 1
    return out


def read_git(repo: str | os.PathLike, ref: str, expected_remote: str, *, fetch: bool = False,
             caps: dict | None = None, run=None) -> StateFiles:
    """Read the allowlist from `ref` in the repository at `repo`. `expected_remote` is "owner/repo"."""
    expected = _EXPECTED.fullmatch(expected_remote or "")
    if not expected:
        raise ExportError("usage", "expected remote must be owner/repo")
    if (not isinstance(ref, str) or not _REF.fullmatch(ref) or ".." in ref or "//" in ref
            or ref.endswith(("/", ".lock", "."))):
        raise ExportError("usage", "ref")
    repo = os.fspath(repo)
    if not os.path.isdir(repo):
        raise _unreadable("repository path")
    branch = None
    if fetch:
        m = _ORIGIN_BRANCH.fullmatch(ref)
        if not m or ".." in m.group(1) or m.group(1).endswith(("/", ".lock", ".")):
            raise ExportError("usage", "--fetch needs a ref like origin/state")
        branch = m.group(1)

    git = _Git(repo, run)
    git("--version", fail="git_unavailable")

    try:
        urls = git("remote", "get-url", "--all", "origin", fail="remote_mismatch").decode("utf-8", "replace")
    except ExportError as e:
        if e.code in ("remote_mismatch", "state_unreadable"):
            raise ExportError("remote_mismatch") from e
        raise
    lines = urls.splitlines()
    if not lines:
        raise ExportError("remote_mismatch")
    for line in lines:
        parsed = parse_remote(line)
        if not parsed or (parsed[0].lower(), parsed[1].lower()) != (expected.group(1).lower(),
                                                                    expected.group(2).lower()):
            raise ExportError("remote_mismatch")

    if fetch:
        git.audit_local_config()
        git("fetch", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head", "--no-auto-gc",
            "--no-auto-maintenance", "origin",
            f"+refs/heads/{branch}:refs/remotes/origin/{branch}", timeout=FETCH_TIMEOUT, fail="fetch_failed")

    sha = git("rev-parse", "--verify", "--quiet", "--end-of-options", ref + "^{commit}").decode("ascii", "replace").strip()
    if not _SHA.fullmatch(sha):
        raise _unreadable("ref did not resolve to a commit")

    root = _parse_tree(git("ls-tree", "-z", sha, "--", *ALLOWED_FILES, PROPOSALS_DIR))
    wanted: dict[str, str] = {}
    for name in ALLOWED_FILES:
        if name in root:
            wanted[name] = _require_blob(root[name])
    proposals: dict[str, str] | None = None
    if PROPOSALS_DIR in root:
        mode, kind, oid = root[PROPOSALS_DIR]
        if kind != "tree" or mode != "040000" or not _SHA.fullmatch(oid):
            raise _unreadable("proposals is not a plain directory")
        size = git("cat-file", "-s", oid).decode("ascii", "replace").strip()
        if not size.isdigit() or int(size) > MAX_TREE_LISTING // 4:
            raise _unreadable("proposals tree too large")
        listing = _parse_tree(git("ls-tree", "-z", oid))
        names = sorted(n for n in listing if is_proposal_name(n))
        if len(names) > MAX_PROPOSALS:
            raise _unreadable("too many proposals")
        proposals = {n: _require_blob(listing[n]) for n in names}

    sizes = _blob_sizes(git, sorted(set(wanted.values()) | set((proposals or {}).values())))
    for name, oid in wanted.items():
        if sizes[oid] > _cap(caps, name):
            raise _unreadable("file over its size cap")
    for oid in (proposals or {}).values():
        if sizes[oid] > _cap(caps, PROPOSALS_DIR):
            raise _unreadable("file over its size cap")

    contents = _read_blobs(git, sorted(sizes))
    out = StateFiles(source="git", commit=sha)
    out.files = {name: contents[oid] for name, oid in wanted.items()}
    if proposals is not None:
        out.proposals = {name: contents[oid] for name, oid in proposals.items()}
    return out
