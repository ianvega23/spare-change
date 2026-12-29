"""Developer preview: serve a golden snapshot (or a simulated failure) through the real bridge.

`python -m spare_site --fixture healthy` builds a throwaway folder that looks like a spare-change copy
(`spare/__main__.py`, `.git`) whose "exporter" prints contract/<name>.json. The bridge, server, headers and
browser code are exactly the real ones; only the exporter is replaced. No network, no keys, no real state.
"""
from __future__ import annotations

import atexit
import json
import shutil
import sys
import tempfile
from pathlib import Path

from .config import Config

FIXTURES = ("healthy", "empty", "stale", "paused", "dry_run", "relink", "transactions", "incompatible")
# simulated failure -> (exit code, exporter error code or None)
FAILURES = {
    "state_empty": (3, "state_empty"),
    "fetch_failed": (3, "fetch_failed"),
    "state_unreadable": (3, "state_unreadable"),
    "remote_mismatch": (4, "remote_mismatch"),
    "export_invalid": (5, "export_invalid"),
    "git_unavailable": (6, "git_unavailable"),
    "usage": (2, "usage"),
    "crash": (1, None),
}

_EXPORTER = '''\
import json, subprocess, sys
from pathlib import Path

here = Path(__file__).resolve().parent.parent
plan = json.loads((here / "plan.json").read_text(encoding="utf-8"))
if sys.argv[1:3] == ["targets", "check"]:
    # The real check, against a real fixture state folder, so answers come from the real guard.
    if not plan.get("real_repo") or not plan.get("state_dir"):
        sys.stderr.write(json.dumps({"error": "state_unreadable"}))
        sys.exit(3)
    r = subprocess.run([sys.executable, "-m", "spare", "targets", "check", "--state-dir", plan["state_dir"]],
                       cwd=plan["real_repo"], input=sys.stdin.buffer.read(), capture_output=True, timeout=9)
    sys.stdout.buffer.write(r.stdout)
    sys.stderr.buffer.write(r.stderr)
    sys.exit(r.returncode)
counter = here / "calls.txt"
calls = int(counter.read_text()) if counter.exists() else 0
counter.write_text(str(calls + 1))
if plan.get("fail") and (not plan.get("after_first") or calls >= 1):
    code, error = plan["fail"]
    if error:
        sys.stderr.write(json.dumps({"error": error}))
    sys.exit(code)
sys.stdout.write((here / "snapshot.json").read_text(encoding="utf-8"))
'''


def build(site_root: Path, fixture: str, fail: str | None = None, after_first: bool = False) -> Path:
    """Create the throwaway spare-change lookalike and return its path."""
    if fixture not in FIXTURES:
        raise ValueError(f"unknown fixture {fixture!r}; choose one of: {', '.join(FIXTURES)}")
    if fail is not None and fail not in FAILURES:
        raise ValueError(f"unknown failure {fail!r}; choose one of: {', '.join(FAILURES)}")
    source = site_root / "contract" / f"{fixture}.json"
    tmp = Path(tempfile.mkdtemp(prefix="spare-site-fixture-")).resolve()
    atexit.register(shutil.rmtree, tmp, True)
    (tmp / "spare").mkdir()
    (tmp / "spare" / "__init__.py").write_text("", encoding="utf-8")
    (tmp / "spare" / "__main__.py").write_text(_EXPORTER, encoding="utf-8")
    (tmp / ".git").mkdir()
    shutil.copyfile(source, tmp / "snapshot.json")
    real_repo, state_dir = _real_fixture_state(site_root, fixture, tmp)
    (tmp / "plan.json").write_text(
        json.dumps({"fail": list(FAILURES[fail]) if fail else None, "after_first": after_first,
                    "real_repo": real_repo, "state_dir": state_dir}), encoding="utf-8")
    return tmp


def _real_fixture_state(site_root: Path, fixture: str, tmp: Path) -> tuple[str | None, str | None]:
    """For the Targets check: the spare-change copy this dashboard sits in, and a fixture state folder
    written by its own `spare fixtures`. (None, None) when the dashboard is not inside a copy."""
    repo = site_root.resolve().parent
    if fixture == "incompatible" or not (repo / "spare" / "targets_cli.py").is_file():
        return None, None
    import subprocess
    out = tmp / "state"
    r = subprocess.run([sys.executable, "-m", "spare", "fixtures", "--out", str(out), "--scenario", fixture],
                       cwd=repo, capture_output=True, timeout=30)
    return (str(repo), str(out)) if r.returncode == 0 else (None, None)


def fixture_config(cfg: Config, fixture: str, fail: str | None, after_first: bool) -> Config:
    from dataclasses import replace
    path = build(cfg.site_root, fixture, fail, after_first)
    return replace(cfg, spare_path=path, python=sys.executable, spare_path_from_env=False)
