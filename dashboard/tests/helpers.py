import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from spare_site.config import Config  # noqa: E402

GOLDEN = ROOT / "contract" / "healthy.minimal.json"
STUB = ROOT / "tests" / "stub_exporter.py"


def fake_repo(testcase, mode="ok", **extra) -> Config:
    """A temp dir holding a fake `spare` package; `python -m spare` there runs the stub."""
    tmp = Path(tempfile.mkdtemp())
    testcase.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
    shutil.copytree(ROOT / "tests" / "fake_spare" / "spare", tmp / "spare")
    (tmp / ".git").mkdir()
    set_mode(tmp, mode, **extra)
    web = tmp / "site_root" / "web"
    web.mkdir(parents=True)
    return Config(spare_path=tmp.resolve(), python=sys.executable, state_ref="origin/state",
                  expected_remote=None, port=8765, site_root=tmp / "site_root")


def set_mode(spare_path: Path, mode: str, **extra) -> None:
    (spare_path / "stub_mode.json").write_text(
        json.dumps({"mode": mode, "golden": str(GOLDEN), "stub": str(STUB), **extra}), encoding="utf-8")


def runtime(testcase, cfg):
    from spare_site import bridge
    rt = bridge.prepare(cfg)
    testcase.addCleanup(rt.close)
    return rt
