"""Minimal check of snapshot.json. Shape only: no business logic, no recomputation."""
from __future__ import annotations

SUPPORTED_MAJORS = [1]


class ContractError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code = code
        self.detail = detail


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


MODES = ("demo", "dry_run", "paper", "live")

# key -> predicate. Required keys only; extra keys are ignored (same major, newer minor).
REQUIRED = {
    "schema_version": _is_int,
    "schema_minor": _is_int,
    "generated_at": lambda v: isinstance(v, str),
    "as_of": lambda v: isinstance(v, str),
    "producer": lambda v: isinstance(v, dict),
    "mode": lambda v: isinstance(v, str) and v in MODES,
    "reasons": lambda v: isinstance(v, dict),
    "config": lambda v: isinstance(v, dict),
    "freshness": lambda v: isinstance(v, dict),
}


def _has_key(value, name: str) -> bool:
    stack = [value]
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            if name in v:
                return True
            stack.extend(v.values())
        elif isinstance(v, list):
            stack.extend(v)
    return False


def check(snapshot) -> dict:
    """Return the snapshot if usable. Raise ContractError('incompatible_version' | 'schema_invalid')."""
    if not isinstance(snapshot, dict):
        raise ContractError("schema_invalid", "top level is not an object")
    major = snapshot.get("schema_version")
    if not _is_int(major):
        raise ContractError("schema_invalid", "schema_version missing or not an integer")
    if major not in SUPPORTED_MAJORS:
        raise ContractError("incompatible_version", f"snapshot major {major}")
    for key, ok in REQUIRED.items():
        if key not in snapshot or not ok(snapshot[key]):
            raise ContractError("schema_invalid", f"{key} missing or wrong type")
    if _has_key(snapshot, "expected_remote"):
        raise ContractError("schema_invalid", "expected_remote must never appear in a snapshot")
    return snapshot
