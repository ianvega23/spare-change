"""The dashboard inside the hosted app (docs/adr/0012 phase 6).

The browser code is dashboard/web, unchanged in what it computes. This module answers its three API routes from
the app's own state folder, with the same snapshot builder and schema the local dashboard uses:

- GET /api/snapshot and POST /api/refresh: the snapshot envelope. The app's live switch, not config.toml, decides
  whether orders are real, so the config the builder sees is the stored one with `dry_run` and `alpaca_env` set
  from the switch and the Alpaca connection (and a passed go-live gate only while real orders are on).
- POST /api/targets/check: spare.targets_cli.check with the state folder's limits.
- Targets are saved by the server-rendered /targets/ page, never by the browser code.
"""
from __future__ import annotations

import json
import tomllib
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings

from spare import targets_cli
from spare.core import config as config_mod
from spare.core.proposals import log_decision
from spare.core.state import State
from spare.export import build, reader, schema
from spare.export.errors import ExportError

from . import alpaca, buy
from .locks import state_lock
from .models import AuditEvent

PERCENT_MAX = 100
FUND_NAMES = {  # static text, copied from allowlist/etfs.toml (as dashboard/web/copy.js). Not advice.
    "VTI": "US total stock market", "VOO": "S&P 500", "VUG": "US large-cap growth", "VTV": "US large-cap value",
    "VB": "US small-cap", "SCHD": "US dividend stocks", "VEA": "International developed markets",
    "VXUS": "Total international stock market", "VWO": "Emerging markets", "VNQ": "US real estate investment trusts",
    "BND": "US total bond market", "BNDX": "International bonds, dollar-hedged",
    "VTIP": "Short-term inflation-protected Treasuries (TIPS)", "SGOV": "0-3 month US Treasury bills", "GLDM": "Physical gold",
}


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v)  # a TOML basic string for the plain values config.toml holds
    raise ValueError("unsupported config value")


def toml_dump(data: dict) -> str:
    lines, tables = [], []
    for k, v in data.items():
        (tables if isinstance(v, dict) else lines).append((k, v))
    key = json.dumps  # always a quoted key: "a.b" stays one key
    out = [f"{key(k)} = {_toml_value(v)}" for k, v in lines]
    for name, table in tables:
        if any(isinstance(v, dict) for v in table.values()):
            raise ValueError("nested tables are not supported")
        out.append(f"\n[{key(name)}]")
        out += [f"{key(k)} = {_toml_value(v)}" for k, v in table.items()]
    return "\n".join(out) + "\n"


def _practice_view(real: bytes) -> bytes:
    """With a paper connection: the practice ledger plus round-ups synced since the last run (nothing is written).
    If either ledger is damaged, that one goes through as it is, for the snapshot builder to refuse."""
    path = Path(settings.STATE_DIR) / buy.PRACTICE_LEDGER
    try:
        practice = path.read_bytes() if path.exists() else b""
    except OSError:
        return b"unreadable"
    try:
        real_events = [json.loads(line) for line in real.splitlines() if line.strip()]
    except ValueError:
        return real
    try:
        extra = buy.missing_roundups(real_events, [json.loads(line) for line in practice.splitlines() if line.strip()])
    except (ValueError, KeyError, TypeError, AttributeError):
        return practice or real
    if practice and not practice.endswith(b"\n"):
        return practice
    return practice + b"".join(json.dumps(e, sort_keys=True).encode() + b"\n" for e in extra)


def _effective_files(files: reader.StateFiles) -> reader.StateFiles:
    """The stored config with the app's real decision about orders written in (in memory only)."""
    conn = alpaca.stored()
    mode = buy.order_mode(conn)
    if mode == "paper":
        files.files["ledger.jsonl"] = _practice_view(files.files.get("ledger.jsonl", b""))
    raw = files.files.get("config.toml")
    files.files.pop("go_live.json", None)  # only the app's switch can make the mode live
    try:
        cfg = tomllib.loads(raw.decode("utf-8")) if raw else {}
        cfg["dry_run"] = mode is None
        if conn:
            cfg["alpaca_env"] = conn["env"]
        files.files["config.toml"] = toml_dump(cfg).encode("utf-8")
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, ValueError):
        # Never show the stored dry_run or env when the app cannot state its own decision: report the config as
        # unreadable instead, so the mode shows Unknown rather than possibly the wrong one.
        files.files["config.toml"] = b"[unreadable"
        return files
    if mode == "live":
        files.files["go_live.json"] = b'{"passed": true, "by": "hosted live switch"}'
    return files


def _envelope(snapshot=None, error: str | None = None, message: str = "") -> dict:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"ok": error is None, "stale": False,
            "snapshot": None if snapshot is None else {k: v for k, v in snapshot.items() if k != "account_alias"},
            "fetched_at": now if snapshot is not None else None, "age_seconds": 0 if snapshot is not None else None,
            "identity_changed": False, "throttled": False,
            "error": None if error is None else {"code": error, "message": message, "exit_code": None, "detail_code": None}}


def snapshot_envelope() -> dict:
    State(settings.STATE_DIR).ensure()
    try:
        files = reader.read_directory(settings.STATE_DIR)
        files.files.setdefault("ledger.jsonl", b"")  # no ledger yet is "nothing yet", not an error (nothing written)
        files = _effective_files(files)
        now = datetime.now(timezone.utc)
        snap = build.build_snapshot(files, as_of=now.date(), now=now, source="directory")
    except ExportError as e:
        return _envelope(error=e.code, message="The app's records could not be read.")
    if schema.validate(json.loads(json.dumps(snap))):
        return _envelope(error="export_invalid", message="The app's records did not pass the snapshot check.")
    return _envelope(snap)


def _limits():
    st = State(settings.STATE_DIR).ensure()
    path = st.config_path
    cfg = config_mod.load(path) if path.exists() else config_mod.from_dict({})
    return cfg.limits


def check_body(body) -> dict:
    """The /api/targets/check answer, in the bridge's envelope shape."""
    try:
        weights = targets_cli.parse_input(json.dumps(body).encode() if not isinstance(body, bytes) else body)
    except targets_cli.CheckError:
        return {"answer": None, "error": {"code": "bad_input", "message": "The targets were not in the expected shape."}}
    try:
        answer = targets_cli.check(weights, config_mod.load_universe(), _limits())
    except (config_mod.ConfigError, ValueError):
        return {"answer": None, "error": {"code": "config_invalid", "message": "The settings file is not valid."}}
    return {"answer": answer, "error": None}


def allowed_funds() -> list[str]:
    return sorted(config_mod.load_universe().etfs)


def parse_percents(form) -> tuple[dict[str, int] | None, str | None]:
    """{symbol: bps} from the Targets form (whole percents), or an error sentence."""
    weights = {}
    for sym in allowed_funds():
        raw = (form.get(f"pct-{sym}") or "").strip()
        if raw == "":
            continue
        if not raw.isdigit() or len(raw) > 3 or int(raw) > PERCENT_MAX:
            return None, "Use whole numbers from 0 to 100."
        if int(raw) > 0:
            weights[sym] = int(raw) * 100
    if not weights:
        return None, "Enter a percentage for at least one fund."
    return weights, None


def guard_errors(weights_bps: dict[str, int]) -> list[dict]:
    """The guard's answer for these weights (empty = allowed). Raises ConfigError for an invalid config."""
    return targets_cli.check(weights_bps, config_mod.load_universe(), _limits())["errors"]


def save_targets(weights_bps: dict[str, int]) -> list[dict]:
    """Check with the real guard again, then write targets.json under the state lock. Errors, or [] when saved.
    Raises locks.Busy if a sync or buy holds the state for more than a few seconds."""
    errors = guard_errors(weights_bps)
    if errors:
        return errors
    st = State(settings.STATE_DIR).ensure()
    now = datetime.now(timezone.utc)
    with state_lock(settings.STATE_DIR, wait_s=10):
        st._write_json("targets.json", {"targets": {s: weights_bps[s] / 10_000 for s in sorted(weights_bps)},
                                        "source": "owner_web", "approved_at": now.isoformat(timespec="seconds")})
        log_decision(st, "set_targets", now, by="owner_web")
    AuditEvent.objects.create(kind="targets_saved", detail=" ".join(f"{s}={b // 100}%" for s, b in sorted(weights_bps.items()))[:200])
    return []


def current_targets() -> dict[str, int]:
    try:
        return {s: round(w * 100) for s, w in State(settings.STATE_DIR).ensure().targets().items()}
    except Exception:
        return {}
