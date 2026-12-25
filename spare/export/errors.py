"""The fixed error codes of the exporter. stderr is exactly {"error": "<code>"} and nothing else:
no traceback, path, URL or offending value ever reaches it."""
from __future__ import annotations

EXIT_CODES = {
    "usage": 2,
    "state_empty": 3,
    "state_unreadable": 3,
    "remote_mismatch": 4,
    "self_validation_failed": 5,
    "git_unavailable": 6,
    "fetch_failed": 6,  # a distinct code string so the site can say "could not reach GitHub"
}


class ExportError(Exception):
    """Raised anywhere in the exporter. `code` is one of EXIT_CODES; the message is for tests only."""

    def __init__(self, code: str, detail: str = ""):
        assert code in EXIT_CODES, code
        super().__init__(code)
        self.code = code
        self.detail = detail
