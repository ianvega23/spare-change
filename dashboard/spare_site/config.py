"""Load site.toml. Settings come from this file and SPARE_REPO only, never from an HTTP request."""
from __future__ import annotations

import os
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

SITE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PORT = 8765
STATE_REF_RE = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")
KNOWN_KEYS = {"spare_path", "python", "state_ref", "expected_remote", "port"}


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    spare_path: Path
    python: str
    state_ref: str
    expected_remote: str | None
    port: int
    spare_path_from_env: bool = False
    site_root: Path = SITE_ROOT

    @property
    def web_dir(self) -> Path:
        return self.site_root / "web"


def _str(data: dict, key: str, default: str | None) -> str | None:
    value = data.get(key, default)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ConfigError(f"{key} must be a non-empty string")
    return value


_EXPECTED_REMOTE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,99}/[A-Za-z0-9_][A-Za-z0-9._-]{0,99}")


def check_expected_remote(value: str | None) -> str | None:
    """owner/repo, the same shape the exporter accepts. Not secret, but never sent to the browser."""
    if value is not None and not _EXPECTED_REMOTE.fullmatch(value):
        raise ConfigError("expected_remote must look like owner/repo")
    return value


def check_state_ref(ref: str) -> str:
    if not STATE_REF_RE.match(ref) or ref.startswith("-") or ".." in ref:
        raise ConfigError("state_ref must be 1-100 characters of A-Z a-z 0-9 . _ / -, no leading '-', no '..'")
    return ref


def load(path: Path | None = None, env: dict | None = None) -> Config:
    """Read `site.toml` (optional) from the site root. `path` and `env` exist for tests."""
    env = os.environ if env is None else env
    toml_path = Path(path) if path else SITE_ROOT / "site.toml"
    data: dict = {}
    if toml_path.is_file():
        try:
            data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
            raise ConfigError(f"site.toml is not valid TOML: {e}") from None
    unknown = sorted(set(data) - KNOWN_KEYS)
    if unknown:
        raise ConfigError(f"unknown setting(s) in site.toml: {', '.join(unknown)}")

    base = toml_path.resolve().parent if toml_path.is_file() else SITE_ROOT
    from_env = bool(env.get("SPARE_REPO"))
    raw_path = env.get("SPARE_REPO") or _str(data, "spare_path", "..")
    spare_path = Path(raw_path)
    if not spare_path.is_absolute():
        spare_path = base / spare_path
    port = data.get("port", DEFAULT_PORT)
    if isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535:
        raise ConfigError("port must be an integer from 1024 to 65535")
    return Config(
        spare_path=spare_path.resolve(),
        python=_str(data, "python", sys.executable),
        state_ref=check_state_ref(_str(data, "state_ref", "origin/state")),
        expected_remote=check_expected_remote(_str(data, "expected_remote", None)),
        port=port,
        spare_path_from_env=from_env,
    )
