"""`python -m spare targets set VTI=3500 ...`: save the starting targets, once (docs/adr/0008).

The only writer behind the dashboard's Targets page, and the site never calls it. It runs in the owner's
terminal with the owner's own git login. It trusts nothing from `targets check`: it clones the state
branch fresh, refuses if targets already exist (even invalid or empty) or any proposal is pending, checks
the weights with `guard.validate_targets` against the cloned config, shows the table, and needs the typed
word SAVE. Then it makes one ordinary commit (no force, no trailers) and pushes it. On a rejected push it
clones again, checks everything again and retries, at most 3 times.

Exit codes: 0 saved, 2 usage, 3 invalid, 4 targets_exist, 5 proposal_pending, 6 state_unavailable,
7 push_failed, 8 cancelled.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from .core import config as config_mod
from .core import guard
from .core.proposals import log_decision
from .core.state import State
from .export import reader
from .targets_cli import ERROR_CODES, check

EXIT = {"ok": 0, "usage": 2, "invalid": 3, "targets_exist": 4, "proposal_pending": 5, "state_unavailable": 6,
        "push_failed": 7, "cancelled": 8}
MAX_ATTEMPTS = 3
GIT_TIMEOUT_S = 120
_TOKEN = re.compile(r"([A-Z][A-Z0-9.]{0,9})=(\d{1,5})")
_BRANCH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._/-]{0,80}")
MESSAGES = {
    "over_etf_cap": "{sym} is over the {cap}% limit for one fund.",
    "too_few_holdings": "Choose at least {min} funds.",
    "not_allowed": "{sym} is not on the allowed list.",
    "not_whole_percent": "{sym} must be a whole percent (a multiple of 100 basis points).",
    "sum_not_100": "The weights must add up to exactly 10000 basis points (100%).",
    "stocks_disabled": "{sym} is an individual stock, and stocks are turned off.",
    "over_stock_cap": "{sym} is over the limit for one stock.",
    "stocks_total_over_cap": "Stocks together are over their limit.",
    "weight_not_positive": "{sym} must be above 0.",
    "other": "A guardrail refused these targets.",
}
COMMIT_MESSAGE = "Save starting targets (spare targets set)"


class Stop(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def parse_tokens(tokens: list[str]) -> dict[str, int]:
    if not 1 <= len(tokens) <= 50:
        raise Stop("usage", "Give the weights as SYMBOL=BASIS_POINTS, for example VTI=3500 (35%).")
    weights: dict[str, int] = {}
    for t in tokens:
        m = _TOKEN.fullmatch(t)
        if not m or m.group(1) in weights or not 0 <= int(m.group(2)) <= 10_000:
            raise Stop("usage", "Each weight must look like VTI=3500, once per symbol, 0 to 10000.")
        weights[m.group(1)] = int(m.group(2))
    return weights


class GitTimeout(Exception):
    pass


def _git(args: list[str], cwd: str | None, environ, timeout: int = GIT_TIMEOUT_S) -> subprocess.CompletedProcess:
    """git with a list argv, no shell, English messages (the retry check reads them), symlinks checked out
    as plain files, and a timeout that kills git's own children too (a stuck login prompt)."""
    env = {**dict(environ), "LC_ALL": "C", "LANGUAGE": "C"}
    cmd = ["git", "-c", "core.symlinks=false", *(["-C", cwd] if cwd else []), *args]
    try:
        return reader._run(cmd, env=env, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise GitTimeout() from e
    except (OSError, subprocess.SubprocessError) as e:
        raise Stop("state_unavailable", "git could not be run. Install git and try again.") from e


def origin_url(repo: str, expected: str, environ) -> str:
    """The origin URL of the local copy, only if it is exactly github.com/<expected>."""
    want = reader._EXPECTED.fullmatch(expected or "")
    if not want:
        raise Stop("usage", "Pass --expected-remote owner/repo (or set SPARE_EXPECTED_REMOTE).")
    if not os.path.isdir(repo):
        raise Stop("usage", "--repo must be the folder of your spare-change copy.")
    try:
        r = _git(["config", "--get-all", "remote.origin.url"], repo, environ, timeout=30)  # as configured
    except GitTimeout as e:
        raise Stop("state_unavailable", "git did not answer.") from e
    urls = r.stdout.decode("utf-8", "replace").splitlines() if r.returncode == 0 else []
    if not urls:
        raise Stop("state_unavailable", "This folder has no origin remote.")
    for url in urls:
        parsed = reader.parse_remote(url)
        if not parsed or (parsed[0].lower(), parsed[1].lower()) != (want.group(1).lower(), want.group(2).lower()):
            raise Stop("state_unavailable", "origin is not the expected repository. Check --expected-remote.")
    return urls[0]


WRITTEN = ("targets.json", "targets.json.tmp", "decisions.jsonl")
READ = ("config.toml",)


def plain_files(root: Path, environ) -> None:
    """Refuse a clone whose files this command reads or writes are links, submodules or folders, as the
    read-only exporter does: a state-branch job must never be able to make this write outside the clone."""
    try:
        r = _git(["ls-tree", "-z", "HEAD", "--", *WRITTEN, *READ, "proposals"], str(root), environ, timeout=30)
    except GitTimeout as e:
        raise Stop("state_unavailable", "git did not answer.") from e
    if r.returncode != 0:
        raise Stop("state_unavailable", "The state branch could not be listed.")
    for entry in r.stdout.split(b"\0"):
        if not entry:
            continue
        meta, _, name = entry.partition(b"\t")
        mode = meta.split(b" ")[0]
        want = b"040000" if name == b"proposals" else b"100644"
        if mode not in (want, b"100755") or (name == b"proposals" and mode != want):
            raise Stop("state_unavailable", "The state branch has a link or an unexpected entry where a plain "
                                            "file belongs. Nothing was saved.")
    for name in (*WRITTEN, *READ, "proposals"):
        path = root / name
        if path.is_symlink() or (os.path.lexists(path) and name != "proposals" and not path.is_file()):
            raise Stop("state_unavailable", "The state branch has a link where a plain file belongs. Nothing was saved.")


def refusals(root: Path) -> None:
    """Targets must not exist in any form, and no proposal may be pending (unreadable counts as pending)."""
    if os.path.lexists(root / "targets.json"):
        raise Stop("targets_exist", "Targets already exist on the state branch. Changes go through proposals "
                                    "and Approve, so this command will not overwrite them.")
    folder = root / "proposals"
    if folder.is_dir():
        for path in sorted(folder.glob("*.json")):
            try:
                status = json.loads(path.read_text(encoding="utf-8")).get("status")
            except Exception:
                status = "pending"
            if status == "pending":
                raise Stop("proposal_pending", "A proposal is waiting for Approve or Skip. Answer it first.")


def limits_from(root: Path) -> tuple[guard.Universe, guard.Limits]:
    path = root / "config.toml"
    try:
        cfg = config_mod.from_dict(tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {})
    except Exception as e:
        raise Stop("invalid", "config.toml on the state branch is not valid, so the limits are unknown.") from e
    return config_mod.load_universe(), cfg.limits


def validate(weights: dict[str, int], universe, limits) -> list[str]:
    answer = check(weights, universe, limits)
    cap = int(Decimal(repr(limits.max_etf_weight)) * 100)
    out = []
    for e in answer["errors"]:
        code = e["code"] if e["code"] in ERROR_CODES else "other"
        out.append(MESSAGES[code].format(sym=e["symbol"] or "One fund", cap=cap, min=limits.min_holdings))
    return out


def table(weights: dict[str, int]) -> str:
    lines = ["", "  Fund     Weight", "  -------  ------"]
    for sym in sorted(weights):
        bps = weights[sym]
        lines.append(f"  {sym:<7}  {bps // 100:>5}%")
    lines += ["  -------  ------", f"  Total    {sum(weights.values()) // 100:>5}%", ""]
    return "\n".join(lines)


def write_files(root: Path, weights: dict[str, int], now: datetime) -> None:
    state = State(root)
    state._write_json("targets.json", {"targets": {s: weights[s] / 10_000 for s in sorted(weights)},
                                       "source": "owner_cli", "approved_at": now.isoformat(timespec="seconds")})
    log_decision(state, "seed_targets", now, by="owner_cli")


def attempt(url: str, branch: str, weights: dict[str, int], environ, now: datetime, confirm) -> bool:
    """One clone, check, commit and push. True when pushed, False when the push was rejected."""
    with tempfile.TemporaryDirectory(prefix="spare-targets-") as tmp:
        clone = os.path.join(tmp, "state")
        try:
            r = _git(["clone", "--quiet", "--no-tags", "--single-branch", "--branch", branch, "--", url, clone],
                     None, environ)
        except GitTimeout as e:
            raise Stop("state_unavailable", "Cloning the state branch timed out. Check your git login.") from e
        if r.returncode != 0:
            raise Stop("state_unavailable", f"Could not clone the {branch} branch. Check your git login and "
                                            "that the branch exists.")
        root = Path(clone)
        plain_files(root, environ)
        refusals(root)
        universe, limits = limits_from(root)
        problems = validate(weights, universe, limits)
        if problems:
            raise Stop("invalid", "Not saved. " + " ".join(problems))
        if confirm is not None and not confirm():
            raise Stop("cancelled", "Cancelled. Nothing was saved.")
        write_files(root, weights, now)
        try:
            r = _git(["add", "--", "targets.json", "decisions.jsonl"], clone, environ)
            if r.returncode == 0:
                r = _git(["commit", "--quiet", "--no-verify", "-m", COMMIT_MESSAGE], clone, environ)
        except GitTimeout as e:
            raise Stop("push_failed", "git timed out before pushing. Nothing was saved.") from e
        if r.returncode != 0:
            raise Stop("push_failed", "git could not commit. Set your name and email with git config, then try "
                                      "again. Nothing was pushed.")
        try:
            r = _git(["push", "--quiet", "origin", f"HEAD:refs/heads/{branch}"], clone, environ)
        except GitTimeout as e:
            raise Stop("push_failed", "The push timed out. It may still have landed: look at the state branch "
                                      "on GitHub before running this again.") from e
        if r.returncode == 0:
            return True
        text = r.stderr.decode("utf-8", "replace")
        if "non-fast-forward" in text or "fetch first" in text or "[rejected]" in text:
            return False
        raise Stop("push_failed", "The push failed. Check your git login. Nothing was saved.")


def run(argv: list[str], *, stdin, stdout, environ, now=None, isatty=None) -> int:
    def say(text: str) -> None:
        stdout.write(text + "\n")
        stdout.flush()
    try:
        repo, expected, branch, tokens = ".", environ.get("SPARE_EXPECTED_REMOTE"), "state", []
        it = iter(argv)
        for a in it:
            if a in ("--repo", "--expected-remote", "--branch"):
                v = next(it, None)
                if v is None or v.startswith("-"):
                    raise Stop("usage", f"{a} needs a value.")
                repo, expected, branch = (v, expected, branch) if a == "--repo" else \
                    (repo, v, branch) if a == "--expected-remote" else (repo, expected, v)
            elif a.startswith("-"):
                raise Stop("usage", "Usage: spare targets set VTI=3500 ... [--repo .] [--expected-remote owner/repo]")
            else:
                tokens.append(a)
        if not _BRANCH.fullmatch(branch) or ".." in branch or branch in ("main", "master", "HEAD"):
            raise Stop("usage", "--branch must be your state branch (default: state), never main.")
        weights = parse_tokens(tokens)
        tty = isatty if isatty is not None else (stdin.isatty() and stdout.isatty())
        if not tty:
            raise Stop("usage", "Run this in a terminal: it asks you to type SAVE.")
        url = origin_url(repo, expected, environ)
        now = now or datetime.now(timezone.utc)
        say(table(weights))
        asked = {"done": False}

        def confirm() -> bool:
            if asked["done"]:
                return True  # a retry after a rejected push: same weights, already confirmed
            say("These become your starting targets on the state branch. New money follows them from the next buy.")
            stdout.write("Type SAVE to save them, anything else to cancel: ")
            stdout.flush()
            asked["done"] = True
            return stdin.readline().strip() == "SAVE"
        for _ in range(MAX_ATTEMPTS):
            if attempt(url, branch, weights, environ, now, confirm):
                say("Saved. The next buy follows these targets.")
                return EXIT["ok"]
            say("Someone else pushed to the state branch first. Checking again.")
        raise Stop("push_failed", "The state branch kept changing. Nothing was saved. Try again later.")
    except Stop as e:
        say(e.message)
        return EXIT[e.code]
    except KeyboardInterrupt:
        say("\nCancelled. Nothing was saved.")
        return EXIT["cancelled"]


def main(argv: list[str] | None = None) -> int:
    return run(list(sys.argv[1:] if argv is None else argv), stdin=sys.stdin, stdout=sys.stdout,
               environ=os.environ)

