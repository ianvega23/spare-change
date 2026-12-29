"""The only door to spare-change: run the exporter as a subprocess and cache the result.

Fixed argv, shell=False, scrubbed environment, timeout, output caps, whole-process-tree kill.
Raw stderr is never passed on; only a known error code is read from it and mapped to a fixed message.

Trust note: spare_path (and SPARE_REPO) names a folder whose code we run. Treat it as code execution.
"""
from __future__ import annotations

import atexit
import datetime as dt
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import contract
from .config import Config, ConfigError, check_state_ref

TIMEOUT_S = 30
MAX_STDOUT = 1_000_000
MAX_STDERR = 4_096
CACHE_TTL_S = 60
FAILURE_TTL_S = 5
MIN_FORCE_INTERVAL_S = 10
MAX_WAITERS = 4
MAX_SAFE_INT = 2**53

# exporter exit code -> (our code, fixed message)
EXIT_MESSAGES = {
    2: ("usage", "The exporter was called wrongly. Check expected_remote in site.toml, run doctor and check the versions."),
    3: ("state_unreadable", "The state could not be read. Check the state branch and your git setup."),
    4: ("remote_mismatch", "The repository's origin is not the expected one. Check expected_remote."),
    5: ("export_invalid", "The exporter's own check of its output failed. Update spare-change."),
    6: ("git_unavailable", "git was not found. Install git and make sure it is on your PATH."),
}
OTHER_MESSAGES = {
    "timeout": "The exporter took longer than 30 seconds.",
    "output_too_large": "The exporter produced more output than the site accepts.",
    "spawn_failed": "The exporter could not be started. Check python and spare_path in site.toml.",
    "bridge_error": "The exporter failed for an unknown reason.",
    "schema_invalid": "The snapshot is not valid JSON, or is missing required fields or has the wrong types.",
    "incompatible_version": "This site and spare-change use incompatible snapshot versions.",
    "busy": "A refresh is already running. Try again shortly.",
}
# The only error codes accepted from the exporter's stderr, as exactly {"error": code}.
EXPORTER_CODES = {"state_empty", "state_unreadable", "remote_mismatch", "export_invalid",
                  "git_unavailable", "usage", "fetch_failed", "state_ref_missing"}
# Copied through when present. Windows needs these for git and Python to start.
ENV_KEEP = ("PATH", "SYSTEMROOT", "SYSTEMDRIVE", "APPDATA", "LOCALAPPDATA", "PATHEXT",
            "USERPROFILE", "HOME", "HOMEDRIVE", "HOMEPATH")
# Always set. Never PYTHONPATH.
ENV_FIXED = {"PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1",
             "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never",
             "NoDefaultCurrentDirectoryInExePath": "1"}
FILE_ATTRIBUTE_REPARSE_POINT = 0x400


class BridgeError(Exception):
    def __init__(self, code: str, exit_code: int | None = None, detail_code: str | None = None):
        super().__init__(code)
        self.code = code
        self.exit_code = exit_code
        self.detail_code = detail_code

    @property
    def message(self) -> str:
        if self.exit_code in EXIT_MESSAGES and EXIT_MESSAGES[self.exit_code][0] == self.code:
            return EXIT_MESSAGES[self.exit_code][1]
        return OTHER_MESSAGES.get(self.code, OTHER_MESSAGES["bridge_error"])


# ---------------------------------------------------------------- startup validation

def _inside(path: Path, parent: Path) -> bool:
    try:
        return Path(os.path.realpath(path)).is_relative_to(Path(os.path.realpath(parent)))
    except (OSError, ValueError):
        return True


def validate_spare_path(path: Path) -> Path:
    raw = str(path)
    if raw.startswith("-"):
        raise ConfigError("spare_path must not start with '-'")
    real = Path(os.path.realpath(path))
    if str(real).startswith("-"):
        raise ConfigError("spare_path must not start with '-'")
    if not (real / "spare" / "__init__.py").is_file():
        raise ConfigError(f"spare_path {real} has no spare/__init__.py: is it a spare-change copy?")
    if not (real / ".git").exists():
        raise ConfigError(f"spare_path {real} has no .git: the exporter reads the state branch from git")
    return real


def _resolve_tool(name: str, label: str, forbidden: list[Path]) -> str:
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"  # Windows: no current-directory lookup
    found = shutil.which(name)
    if not found:
        raise ConfigError(f"{label} not found: {name!r}")
    found = os.path.realpath(found)
    if not os.path.isabs(found):
        raise ConfigError(f"{label} did not resolve to an absolute path")
    for bad in forbidden:
        if _inside(Path(found), bad):
            raise ConfigError(f"{label} {found} is inside {bad}; refusing to run a binary from a folder it controls")
    return found


@dataclass
class Runtime:
    cfg: Config
    spare_path: Path
    python: str
    git: str
    tmp_dir: Path

    def close(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def env(self, environ=None) -> dict:
        environ = os.environ if environ is None else environ
        env = {k: environ[k] for k in ENV_KEEP if k in environ and k != "PATH"}
        if "USERPROFILE" in env:
            env["HOME"] = env["USERPROFILE"]  # git on Windows looks in HOME for its config and credentials
        keep = []
        for entry in environ.get("PATH", "").split(os.pathsep):
            if entry and os.path.isabs(entry) and not any(
                    _inside(Path(entry), b) for b in (self.spare_path, self.cfg.site_root)):
                keep.append(entry)
        env["PATH"] = os.pathsep.join([str(Path(self.git).parent), *keep])
        env["TEMP"] = env["TMP"] = env["TMPDIR"] = str(self.tmp_dir)
        env.update(ENV_FIXED)
        return env


def scrubbed_env(environ=None) -> dict:
    """Test helper: the environment a child would get for `environ`."""
    rt = Runtime(cfg=Config(Path("."), "", "", None, 0, site_root=Path("-")), spare_path=Path("-"),
                 python="", git=shutil.which("git") or "git", tmp_dir=Path(tempfile.gettempdir()))
    return rt.env(environ)


def prepare(cfg: Config) -> Runtime:
    """Validate everything the bridge will execute. Raises ConfigError with a plain message."""
    check_state_ref(cfg.state_ref)
    spare = validate_spare_path(cfg.spare_path)
    forbidden = [spare, Path(os.path.realpath(cfg.site_root))]
    python = _resolve_tool(cfg.python, "python", forbidden)
    git = _resolve_tool("git", "git", forbidden)
    tmp = Path(tempfile.mkdtemp(prefix="spare-site-"))
    if any(_inside(tmp, b) for b in forbidden):
        shutil.rmtree(tmp, ignore_errors=True)
        raise ConfigError("the system temp folder is inside spare_path or the site folder")
    rt = Runtime(cfg, spare, python, git, tmp)
    atexit.register(rt.close)
    return rt


def build_argv(rt: Runtime, today: str) -> list[str]:
    argv = [rt.python, "-m", "spare", "snapshot", f"--repo={rt.spare_path}",
            "--state-ref", rt.cfg.state_ref, "--as-of", today, "--fetch"]
    if rt.cfg.expected_remote:  # the exporter refuses a git read without it (the environment is scrubbed)
        argv.append(f"--expected-remote={rt.cfg.expected_remote}")
    return argv


# ---------------------------------------------------------------- running the exporter

def _no_constant(name):
    raise ValueError(f"non-finite number {name}")


def _strict_object(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate key")
    return dict(pairs)


def _check_numbers(value) -> None:
    """Browsers parse numbers as doubles: refuse integers outside the safe range and any float."""
    stack = [value]
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            stack.extend(v.values())
        elif isinstance(v, list):
            stack.extend(v)
        elif isinstance(v, float) or (isinstance(v, int) and not isinstance(v, bool) and abs(v) > MAX_SAFE_INT):
            raise ValueError("number out of range")


def parse_strict(raw: bytes):
    data = json.loads(raw.decode("utf-8"), parse_constant=_no_constant, object_pairs_hook=_strict_object)
    _check_numbers(data)
    return data


def kill_tree(proc: subprocess.Popen) -> None:
    """Kill the exporter and anything it started."""
    try:
        if os.name == "nt":
            root = os.environ.get("SYSTEMROOT", r"C:\Windows")
            subprocess.run([os.path.join(root, "System32", "taskkill.exe"), "/T", "/F", "/PID", str(proc.pid)],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           env={"SYSTEMROOT": root}, timeout=10, shell=False,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError, ProcessLookupError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def _drain(stream, limit: int, out: list, over: threading.Event, on_over) -> None:
    """Read incrementally. Past `limit`: stop storing; call on_over (kill) if given, else keep discarding."""
    total = 0
    try:
        while chunk := stream.read(8192):
            total += len(chunk)
            if total > limit:
                over.set()
                if on_over:
                    on_over()
                    return
                continue
            out.append(chunk)
    except (OSError, ValueError):
        pass


def _stderr_code(raw: bytes) -> str:
    """Only exactly {"error": <known code>} is accepted; anything else is the generic code."""
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return "bridge_error"
    if isinstance(data, dict) and list(data) == ["error"] and data["error"] in EXPORTER_CODES:
        return data["error"]
    return "bridge_error"


def _run_child(rt: Runtime, argv: list[str], stdin: bytes | None, timeout: float, max_stdout: int):
    """Run one spare-change command. Returns (exit code, stdout bytes, stderr bytes) or raises BridgeError
    for spawn failure, timeout and output over the cap. stdin, when given, is written then closed."""
    popen_kw: dict = {}
    if os.name == "nt":
        popen_kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        popen_kw["start_new_session"] = True
    try:
        proc = subprocess.Popen(argv, cwd=rt.spare_path, env=rt.env(), shell=False,
                                stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **popen_kw)
    except (OSError, ValueError):
        raise BridgeError("spawn_failed") from None
    if stdin is not None:
        try:
            proc.stdin.write(stdin)
        except OSError:
            pass  # the child exited early; its exit code says why
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass
    out: list[bytes] = []
    err: list[bytes] = []
    over = threading.Event()
    threads = [
        threading.Thread(target=_drain, args=(proc.stdout, max_stdout, out, over, lambda: kill_tree(proc)), daemon=True),
        threading.Thread(target=_drain, args=(proc.stderr, MAX_STDERR, err, threading.Event(), None), daemon=True),
    ]
    for t in threads:
        t.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(proc)
        proc.wait()
        raise BridgeError("timeout") from None
    finally:
        for t in threads:
            t.join(timeout=5)
        proc.stdout.close()
        proc.stderr.close()
    if over.is_set():
        raise BridgeError("output_too_large")
    return proc.returncode, b"".join(out), b"".join(err)


def run_exporter(rt: Runtime, today: str, timeout: float = TIMEOUT_S, max_stdout: int = MAX_STDOUT) -> dict:
    """One exporter call. Returns a contract-checked snapshot or raises BridgeError."""
    returncode, out, err = _run_child(rt, build_argv(rt, today), None, timeout, max_stdout)
    if returncode != 0:  # a snapshot on stdout with a non-zero exit is still an error
        code = returncode
        if code in EXIT_MESSAGES:
            raise BridgeError(EXIT_MESSAGES[code][0], code, _stderr_code(err))
        raise BridgeError("bridge_error", code, _stderr_code(err))
    try:
        data = parse_strict(out)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise BridgeError("schema_invalid") from None
    try:
        return contract.check(data)
    except contract.ContractError as e:
        raise BridgeError(e.code) from None


class Bridge:
    """Single-flight cache of the last good snapshot, in memory only.

    One exporter process at a time; later callers wait (bounded) and reuse its result. Forced refreshes
    are limited to one per MIN_FORCE_INTERVAL_S. Failures keep serving the last good snapshot, marked
    stale. The alias keys the cache but is never sent to the browser. A new snapshot with a different alias or mode replaces the old one and sets identity_changed.
    """

    def __init__(self, cfg: Config, *, timeout: float = TIMEOUT_S, max_stdout: int = MAX_STDOUT,
                 clock=time.time, today=lambda: dt.date.today().isoformat(), runtime: Runtime | None = None):
        self.cfg, self.timeout, self.max_stdout = cfg, timeout, max_stdout
        self.rt = runtime or prepare(cfg)
        self._clock, self._today = clock, today
        self._flight = threading.Lock()
        self._state = threading.Lock()
        self._waiters = 0
        self._good: dict | None = None
        self._good_at = 0.0
        self._identity: tuple | None = None
        self._changed = False
        self._error: BridgeError | None = None
        self._error_at = 0.0
        self._attempt_at: float | None = None
        self.targets = TargetsChecker(self.rt)

    def close(self) -> None:
        self.rt.close()

    @staticmethod
    def _iso(t: float) -> str:
        return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def get(self, force: bool = False) -> dict:
        with self._state:
            if self._waiters >= MAX_WAITERS:
                return self._envelope(self._clock(), throttled=True, busy=True)
            self._waiters += 1
        try:
            with self._flight:
                now = self._clock()
                throttled = force and self._attempt_at is not None and now - self._attempt_at < MIN_FORCE_INTERVAL_S
                if throttled:
                    force = False
                fresh = self._good is not None and self._error is None and now - self._good_at < CACHE_TTL_S
                recent_fail = self._error is not None and now - self._error_at < FAILURE_TTL_S
                if force or not (fresh or recent_fail):
                    self._attempt_at = now
                    try:
                        snap = run_exporter(self.rt, self._today(), self.timeout, self.max_stdout)
                        identity = (str(self.rt.spare_path), self.cfg.state_ref,
                                    snap.get("account_alias"), snap.get("mode"))
                        self._changed = self._identity is not None and identity != self._identity
                        self._good, self._identity, self._good_at, self._error = snap, identity, now, None
                    except BridgeError as e:
                        self._error, self._error_at = e, now
                        if e.code == "incompatible_version":
                            self._good = self._identity = None  # show only the incompatible screen
                return self._envelope(now, throttled=bool(throttled))
        finally:
            with self._state:
                self._waiters -= 1

    def _envelope(self, now: float, throttled: bool = False, busy: bool = False) -> dict:
        err = self._error
        if busy and self._good is None and err is None:
            err = BridgeError("busy")
        return {
            "ok": err is None and self._good is not None,
            "stale": err is not None and self._good is not None,
            "snapshot": None if self._good is None else {k: v for k, v in self._good.items() if k != "account_alias"},
            "fetched_at": self._iso(self._good_at) if self._good is not None else None,
            "age_seconds": int(now - self._good_at) if self._good is not None else None,
            "identity_changed": self._changed,
            "throttled": throttled,
            "error": None if err is None else {"code": err.code, "message": err.message,
                                               "exit_code": err.exit_code, "detail_code": err.detail_code},
        }


# ---------------------------------------------------------------- targets check (docs/adr/0008)
# Read-only: `python -m spare targets check` answers yes or no for weights the browser supplied. It reads the
# already-fetched state ref (no fetch, no credentials). The answer carries no state; `targets set` trusts none
# of it.

CHECK_TIMEOUT_S = 10
CHECK_MAX_STDOUT = 4_096
CHECK_MAX_BODY = 2_048  # stdin is written before the timeout starts; keep this well under a pipe buffer (4 KB+)
CHECK_MIN_INTERVAL_S = 0.5  # at most 2 calls a second
CHECK_MAX_ENTRIES = 50
CHECK_MAX_ERRORS = 10
CHECK_ERROR_CODES = ("over_etf_cap", "too_few_holdings", "not_allowed", "not_whole_percent", "sum_not_100",
                     "stocks_disabled", "over_stock_cap", "stocks_total_over_cap", "weight_not_positive", "other")
CHECK_MESSAGES = {
    "bad_input": "The targets were not in the expected shape.",
    "busy": "A check is already running. Try again in a moment.",
    "throttled": "Checks are limited to two a second. Try again in a moment.",
    "config_invalid": "config.toml in your state is not valid, so the limits are unknown. Fix it in your copy.",
    "state_unreadable": "The state could not be read. Refresh, then check again.",
    "remote_mismatch": "The repository's origin is not the expected one. Check expected_remote.",
    "git_unavailable": "git was not found. Install git and make sure it is on your PATH.",
    "usage": "The check was called wrongly. Check expected_remote in site.toml and update spare-change.",
    "timeout": "The check took longer than 10 seconds.",
    "output_too_large": "The check produced more output than the site accepts.",
    "spawn_failed": "The check could not be started. Check python and spare_path in site.toml.",
    "bad_answer": "The check gave an answer the site does not understand. Update spare-change.",
    "check_failed": "The check failed for an unknown reason.",
}
CHECK_STDERR_CODES = {"usage", "bad_input", "config_invalid", "state_unreadable", "state_empty",
                      "remote_mismatch", "git_unavailable", "fetch_failed", "self_validation_failed"}
_CHECK_SYMBOL = re.compile(r"[A-Z][A-Z0-9.]{0,9}")


def check_argv(rt: Runtime) -> list[str]:
    argv = [rt.python, "-m", "spare", "targets", "check", f"--repo={rt.spare_path}", "--state-ref", rt.cfg.state_ref]
    if rt.cfg.expected_remote:
        argv.append(f"--expected-remote={rt.cfg.expected_remote}")
    return argv


def parse_weights(raw: bytes) -> bytes:
    """The request body, checked and re-encoded canonically (this, not the browser's bytes, goes to stdin)."""
    if len(raw) > CHECK_MAX_BODY:
        raise BridgeError("bad_input")
    try:
        data = parse_strict(raw)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise BridgeError("bad_input") from None
    weights = data.get("weights_bps") if isinstance(data, dict) and list(data) == ["weights_bps"] else None
    if not isinstance(weights, dict) or not 1 <= len(weights) <= CHECK_MAX_ENTRIES:
        raise BridgeError("bad_input")
    for symbol, bps in weights.items():
        if not _CHECK_SYMBOL.fullmatch(symbol) or type(bps) is not int or not 0 <= bps <= 10_000:
            raise BridgeError("bad_input")
    return json.dumps({"weights_bps": dict(sorted(weights.items()))}, separators=(",", ":")).encode()


def parse_answer(raw: bytes, symbols: set[str]) -> dict:
    """{"ok": bool, "errors": [{"code", "symbol"}]}, exactly, or BridgeError("bad_answer")."""
    try:
        data = parse_strict(raw)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise BridgeError("bad_answer") from None
    if not isinstance(data, dict) or set(data) != {"ok", "errors"} or type(data["ok"]) is not bool:
        raise BridgeError("bad_answer")
    errors = data["errors"]
    if not isinstance(errors, list) or len(errors) > CHECK_MAX_ERRORS or data["ok"] != (not errors):
        raise BridgeError("bad_answer")
    out = []
    for e in errors:
        if (not isinstance(e, dict) or set(e) != {"code", "symbol"} or e["code"] not in CHECK_ERROR_CODES
                or not (e["symbol"] is None or (isinstance(e["symbol"], str) and e["symbol"] in symbols))):
            raise BridgeError("bad_answer")
        out.append({"code": e["code"], "symbol": e["symbol"]})
    return {"ok": data["ok"], "errors": out}


def _check_error(code: str) -> dict:
    return {"answer": None, "error": {"code": code, "message": CHECK_MESSAGES.get(code, CHECK_MESSAGES["check_failed"])}}


class TargetsChecker:
    """Single flight (a second caller is told busy, never queued) and at most one start per half second."""

    def __init__(self, rt: Runtime, *, clock=time.monotonic, timeout: float = CHECK_TIMEOUT_S):
        self.rt, self._clock, self.timeout = rt, clock, timeout
        self._flight = threading.Lock()
        self._state = threading.Lock()
        self._last_start: float | None = None

    def check(self, body: bytes) -> dict:
        try:
            stdin = parse_weights(body)
        except BridgeError as e:
            return _check_error(e.code)
        if not self._flight.acquire(blocking=False):
            return _check_error("busy")
        try:
            with self._state:
                now = self._clock()
                if self._last_start is not None and now - self._last_start < CHECK_MIN_INTERVAL_S:
                    return _check_error("throttled")
                self._last_start = now
            try:
                code, out, err = _run_child(self.rt, check_argv(self.rt), stdin, self.timeout, CHECK_MAX_STDOUT)
            except BridgeError as e:
                return _check_error(e.code if e.code in CHECK_MESSAGES else "check_failed")
            if code != 0:
                reported = _stderr_check_code(err)
                return _check_error(reported if reported in CHECK_MESSAGES else "check_failed")
            try:
                answer = parse_answer(out, set(json.loads(stdin)["weights_bps"]))
            except BridgeError as e:
                return _check_error(e.code)
            return {"answer": answer, "error": None}
        finally:
            self._flight.release()


def _stderr_check_code(raw: bytes) -> str:
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return "check_failed"
    if isinstance(data, dict) and list(data) == ["error"] and data["error"] in CHECK_STDERR_CODES:
        return "state_unreadable" if data["error"] in ("state_empty", "fetch_failed", "self_validation_failed") else data["error"]
    return "check_failed"
