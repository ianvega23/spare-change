"""`python -m spare targets check`: is a starting allocation allowed? (docs/adr/0008)

Read-only. It reads weights in basis points as JSON on stdin, loads the limits from config.toml in the
state (a folder or an already-fetched git ref; never a fetch, never a credential) and asks the same
`guard.validate_targets` the money path uses. It never writes anything and makes no network call.

stdout is `{"ok": bool, "errors": [{"code": <enum>, "symbol": <symbol or null>}]}`. Any other failure is
`{"error": "<code>"}` on stderr with a fixed exit code; no traceback, path or input value is ever printed.
Guard's messages are mapped onto a closed list of codes here; free text never leaves this module.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tomllib

from .core import config as config_mod
from .core import guard
from .export import reader
from .export.errors import ExportError

MAX_INPUT_BYTES = 2048
MAX_ENTRIES = 50
MAX_ERRORS = 10

ERROR_CODES = ("over_etf_cap", "too_few_holdings", "not_allowed", "not_whole_percent", "sum_not_100",
               "stocks_disabled", "over_stock_cap", "stocks_total_over_cap", "weight_not_positive", "other")
EXIT_CODES = {"usage": 2, "bad_input": 2, "config_invalid": 3, "state_unreadable": 3, "state_empty": 3,
              "remote_mismatch": 4, "self_validation_failed": 5, "git_unavailable": 6, "fetch_failed": 6}

_SYMBOL = re.compile(r"[A-Z][A-Z0-9.]{0,9}")
# guard.validate_targets message -> code. Order matters: the first match wins.
_RULES = (
    (re.compile(r"weight must be above 0"), "weight_not_positive"),
    (re.compile(r"is not a whole percent"), "not_whole_percent"),
    (re.compile(r"over the \d+% ETF cap"), "over_etf_cap"),
    (re.compile(r"individual stocks are not enabled"), "stocks_disabled"),
    (re.compile(r"over the \d+% stock cap"), "over_stock_cap"),
    (re.compile(r"^stocks total .* cap$"), "stocks_total_over_cap"),
    (re.compile(r"not in the allowlist"), "not_allowed"),
    (re.compile(r"^needs at least \d+ holdings"), "too_few_holdings"),
    (re.compile(r"^weights sum to .*, not 100%$"), "sum_not_100"),
)


class CheckError(Exception):
    def __init__(self, code: str):
        assert code in EXIT_CODES, code
        super().__init__(code)
        self.code = code


def parse_input(data: bytes) -> dict[str, int]:
    """{symbol: bps} from stdin, or CheckError("bad_input"). Only the shape is checked here; guard
    decides what is allowed."""
    if len(data) > MAX_INPUT_BYTES:
        raise CheckError("bad_input")
    try:
        raw = json.loads(data.decode("utf-8"), object_pairs_hook=_no_duplicates,
                         parse_constant=_reject, parse_float=_reject)
    except (ValueError, UnicodeDecodeError, RecursionError) as e:
        raise CheckError("bad_input") from e
    if not isinstance(raw, dict) or set(raw) != {"weights_bps"}:
        raise CheckError("bad_input")
    weights = raw["weights_bps"]
    if not isinstance(weights, dict) or not 1 <= len(weights) <= MAX_ENTRIES:
        raise CheckError("bad_input")
    for symbol, bps in weights.items():
        if not _SYMBOL.fullmatch(symbol) or type(bps) is not int or not 0 <= bps <= 10_000:
            raise CheckError("bad_input")
    return dict(weights)


def _no_duplicates(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def _reject(_):
    raise ValueError("not allowed")


def code_for(message: str) -> str:
    for rx, code in _RULES:
        if rx.search(message):
            return code
    return "other"


def check(weights_bps: dict[str, int], universe: guard.Universe, limits: guard.Limits) -> dict:
    """The answer for already-parsed weights. Sums are checked in exact integers as well as by guard."""
    weights = {symbol: bps / 10_000 for symbol, bps in weights_bps.items()}
    errors = []
    for message in guard.validate_targets(weights, universe, limits):
        symbol, _, rest = message.partition(": ")
        symbol = symbol if rest and symbol in weights_bps else None
        errors.append({"code": code_for(message), "symbol": symbol})
    if sum(weights_bps.values()) != 10_000 and not any(e["code"] == "sum_not_100" for e in errors):
        errors.append({"code": "sum_not_100", "symbol": None})
    for symbol, bps in weights_bps.items():  # guard allows tiny float error; the wire format does not
        if bps % 100 and not any(e == {"code": "not_whole_percent", "symbol": symbol} for e in errors):
            errors.append({"code": "not_whole_percent", "symbol": symbol})
    return {"ok": not errors, "errors": errors[:MAX_ERRORS]}


def load_limits(files: reader.StateFiles) -> guard.Limits:
    raw = files.files.get("config.toml")
    try:
        cfg = config_mod.from_dict({} if raw is None else tomllib.loads(raw.decode("utf-8")))
    except Exception as e:  # any reason the money path's loader refuses it
        raise CheckError("config_invalid") from e
    return cfg.limits


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise CheckError("usage")

    def exit(self, status=0, message=None):
        raise CheckError("usage")


def _parser() -> argparse.ArgumentParser:
    p = _Parser(prog="spare targets", add_help=False)
    p.add_argument("action", choices=("check",))
    p.add_argument("--state-dir")
    p.add_argument("--state-ref")
    p.add_argument("--repo")
    p.add_argument("--expected-remote")
    return p


def _read_state(args, environ) -> reader.StateFiles:
    if bool(args.state_dir) == bool(args.state_ref):
        raise CheckError("usage")
    if args.state_dir:
        if args.repo or args.expected_remote:
            raise CheckError("usage")
        return reader.read_directory(args.state_dir)
    remote = args.expected_remote or environ.get("SPARE_EXPECTED_REMOTE")
    if not args.repo or not remote:
        raise CheckError("usage")
    return reader.read_git(args.repo, args.state_ref, remote, fetch=False)


def _emit(stream, text: str) -> None:
    buffer = getattr(stream, "buffer", None)
    if buffer is not None:
        buffer.write(text.encode("utf-8"))
        buffer.flush()
    else:
        stream.write(text)
        stream.flush()


def _stdin_bytes(stdin) -> bytes:
    source = getattr(stdin, "buffer", stdin)
    data = source.read(MAX_INPUT_BYTES + 1)
    return data.encode("utf-8") if isinstance(data, str) else data


def main(argv: list[str] | None = None, stdin=None, stdout=None, stderr=None, environ=None,
         universe: guard.Universe | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    stderr = sys.stderr if stderr is None else stderr
    environ = os.environ if environ is None else environ
    try:
        args = _parser().parse_args(argv)
        weights = parse_input(_stdin_bytes(stdin))
        limits = load_limits(_read_state(args, environ))
        result = check(weights, universe or config_mod.load_universe(), limits)
        text = json.dumps(result, sort_keys=True) + "\n"
    except (CheckError, ExportError) as e:
        code = e.code if e.code in EXIT_CODES else "state_unreadable"
    except Exception:  # never a traceback
        code = "state_unreadable"
    else:
        try:
            _emit(stdout, text)
        except (OSError, ValueError):  # a closed pipe: no traceback
            return 1
        return 0
    try:
        _emit(stderr, json.dumps({"error": code}) + "\n")
    except (OSError, ValueError):
        pass
    return EXIT_CODES[code]
