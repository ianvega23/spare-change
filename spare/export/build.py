"""Build a snapshot (docs/snapshot-v1.md) from state files, and the `python -m spare snapshot` command.

Read-only. Nothing here writes to the state, calls a bank or a broker, or imports spare.brain or
spare.bot. Every number comes from the same core code the money path uses (Ledger, engine, config,
guard); this module only checks the input first and maps the result onto the closed codes in
spare.export.codes. Free text (ids, messages) is never copied into the output; the one exception is
the merchant on a transaction row, which only leaves through spare.export.merchant.sanitize.

Every failure is one of the fixed codes in spare.export.errors, printed to stderr as
{"error": "<code>"}; there is never a traceback, a path or a value in it.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import tomllib
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from .. import __version__
from ..core import config as config_mod
from ..core import engine, guard, shadow
from ..core.ledger import EVENT_TYPES, Ledger
from . import codes, merchant, reader, schema
from .errors import EXIT_CODES, ExportError

MAX_EVENTS = 100_000
MAX_LINE_BYTES = 8 * 1024
MAX_SHADOW_LINES = 50_000
MAX_EVENT_CENTS = 10 ** 9  # $10 million in one round-up or order; anything bigger is not ours
FIXTURE_TIME = "T15:00:00Z"

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_ID = re.compile(r"[A-Za-z0-9._:-]{1,200}")
_PRICE = re.compile(r"\d{1,9}(\.\d{1,9})?")
_SYMBOL = re.compile(r"[A-Z][A-Z0-9.]{0,9}")
_MESSAGE_PREFIXES = (("unknown order in your account", "order_not_ours"), ("top up ", "cash_short"),
                     ("buy blocked by guardrails", "guardrail_block"))
_CONFIG_KEYS = ("enabled", "dry_run", "multiplier", "buy_weekday", "monthly_cap_cents", "broker", "bank",
                "alpaca_env", "live_unlocked")


def _unreadable(detail: str = "") -> ExportError:
    return ExportError("state_unreadable", detail)


# ---- small parsers (each raises ExportError or returns a clean value) --------------------------------

def _json(data: bytes):
    return schema.loads(data.decode("utf-8"))


def _day(value) -> str:
    if type(value) is str and _DATE.fullmatch(value):
        try:
            date.fromisoformat(value)
            return value
        except ValueError:
            pass
    raise _unreadable("date")


def _utc(value) -> datetime:
    if type(value) is not str or not 10 < len(value) < 40:
        raise _unreadable("timestamp")
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as e:
        raise _unreadable("timestamp") from e
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).replace(microsecond=0)


def _stamp(value) -> str:
    return _utc(value).strftime("%Y-%m-%dT%H:%M:%SZ")


def _cents(value, low=0) -> int:
    if type(value) is not int or not low <= value <= MAX_EVENT_CENTS:
        raise _unreadable("money")
    return value


def _paid(value) -> int | None:
    """Amount paid, or None when the ledger has none (older ledgers) or it is not a sane integer."""
    if type(value) is int and 0 < value <= MAX_EVENT_CENTS:
        return value
    return None


def _id(value) -> str:
    if type(value) is not str or not _ID.fullmatch(value):
        raise _unreadable("id")
    return value


# ---- the ledger: validate every event before the real Ledger sees any ---------------------------------

def _event(raw, known: frozenset[str]) -> dict:
    if type(raw) is not dict:
        raise _unreadable("event is not an object")
    kind = raw.get("type")
    if type(kind) is not str or kind not in EVENT_TYPES:
        raise _unreadable("event type")
    event = {"type": kind, "at": _stamp(raw.get("at"))}
    if kind == "roundup":
        event.update(txn_id=_id(raw.get("txn_id")), date=_day(raw.get("date")), cents=_cents(raw.get("cents")),
                     amount_cents=_paid(raw.get("amount_cents")), merchant=merchant.sanitize(raw.get("merchant")))
    elif kind == "buy":
        symbol = raw.get("symbol")
        if type(symbol) is not str or not _SYMBOL.fullmatch(symbol) or symbol not in known:
            raise _unreadable("symbol is not in the allowlist")
        event.update(date=_day(raw.get("date")), batch_id=_id(raw.get("batch_id")), symbol=symbol,
                     notional_cents=_cents(raw.get("notional_cents"), low=1),
                     client_order_id=_id(raw.get("client_order_id")))
    elif kind == "reconciled":
        event["client_order_id"] = _id(raw.get("client_order_id"))
        if "void" in raw:
            if type(raw["void"]) is not bool:
                raise _unreadable("void flag")
            event["void"] = raw["void"]
    elif kind == "alert":
        for key in ("message", "kind"):
            if key in raw:
                if type(raw[key]) is not str:
                    raise _unreadable("alert text")
                event[key] = raw[key][:200]  # only ever matched against fixed prefixes, never exported
    return event


def parse_ledger(data: bytes, known: frozenset[str]) -> list[dict]:
    if data.count(b"\n") > MAX_EVENTS + 1:
        raise _unreadable("too many ledger lines")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise _unreadable("ledger encoding") from e
    events = []
    for line in text.splitlines():
        if not line.strip():
            continue
        if len(line) > MAX_LINE_BYTES:
            raise _unreadable("ledger line too long")
        try:
            raw = schema.loads(line)
        except (ValueError, RecursionError) as e:  # JSONDecodeError is a ValueError
            raise _unreadable("ledger line is not valid JSON") from e
        events.append(_event(raw, known))
        if len(events) > MAX_EVENTS:
            raise _unreadable("too many ledger events")
    return events


def _open_ledger(events: list[dict], directory: str) -> Ledger:
    path = os.path.join(directory, "ledger.jsonl")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for event in events:
            f.write(json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n")
    return Ledger(path)


# ---- config, flags, targets, run state ------------------------------------------------------------------

def _load_config(files: dict[str, bytes]):
    """The validated Config, or None when config.toml fails the same loader the money path uses."""
    raw = files.get("config.toml")
    try:
        if raw is None:
            return config_mod.from_dict({})
        return config_mod.from_dict(tomllib.loads(raw.decode("utf-8")))
    except Exception:  # any reason the loader cannot accept it means "invalid"
        return None


def _paused(files: dict[str, bytes]) -> bool:
    """State.paused(): flags.json `paused`; unreadable or malformed flags count as paused."""
    raw = files.get("flags.json")
    if raw is None:
        return False
    try:
        flags = _json(raw)
    except Exception:
        return True
    return bool(flags.get("paused")) if isinstance(flags, dict) else True


def _gate_passed(files: dict[str, bytes]) -> bool:
    raw = files.get("go_live.json")
    if raw is None:
        return False
    try:
        gate = _json(raw)
    except Exception:
        return False
    return isinstance(gate, dict) and gate.get("passed") is True


def _targets(files: dict[str, bytes], universe: guard.Universe, limits: guard.Limits):
    """(status, {symbol: weight_bps}). Anything the guard would refuse is "invalid" and exports no items."""
    raw = files.get("targets.json")
    if raw is None:
        return "none", {}
    try:
        data = _json(raw)
        weights = data.get("targets", data) if isinstance(data, dict) else None
        if not isinstance(weights, dict):
            return "invalid", {}
        if not weights:
            return "none", {}
        if guard.validate_targets(dict(weights), universe, limits):
            return "invalid", {}
        bps = {}
        for symbol, weight in weights.items():
            value = Decimal(repr(weight)) * 10_000
            if value != value.to_integral_value() or not 1 <= value <= 10_000:
                return "invalid", {}
            bps[symbol] = int(value)
        if sum(bps.values()) != 10_000:
            return "invalid", {}
        return "valid", bps
    except Exception:
        return "invalid", {}


def _last_run(files: dict[str, bytes], as_of: date):
    """(run dict or None, "no_data"/"unreadable"). The status text is mapped onto the closed list."""
    raw = files.get("last_run.json")
    if raw is None:
        return None, "no_data"
    try:
        data = _json(raw)
        if not isinstance(data, dict) or type(data.get("ok")) is not bool or type(data.get("status")) is not str:
            raise _unreadable("last run")
        day = _day(data.get("day"))
        status = data["status"] if data["status"] in codes.RUN_STATUSES else "other"
        return {"day": day, "at": _stamp(data.get("at")), "status": status, "ok": data["ok"],
                "age_days": max(0, (as_of - date.fromisoformat(day)).days)}, None
    except Exception:
        return None, "unreadable"


def _pending_proposals(proposals: dict[str, bytes] | None, as_of: date) -> int | None:
    if proposals is None:
        return None
    start = datetime.combine(as_of, time.min, tzinfo=timezone.utc)
    count = 0
    for data in proposals.values():
        try:
            proposal = _json(data)
            if (isinstance(proposal, dict) and proposal.get("status") == "pending"
                    and _utc(proposal.get("expires_at")) > start):
                count += 1
        except Exception:
            continue  # a proposal we cannot read is not counted as pending
    return count


def _shadow(files: dict[str, bytes], price: str | None) -> tuple[int, int | None]:
    """(invested cents, value cents or None) of the all-VTI shadow; lines that are not exactly right are skipped."""
    raw = files.get("shadow.jsonl")
    lines = []
    if raw is not None:
        if raw.count(b"\n") > MAX_SHADOW_LINES:
            raise _unreadable("too many shadow lines")
        for text in raw.decode("utf-8", "replace").splitlines():
            if not text.strip() or len(text) > MAX_LINE_BYTES:
                continue
            try:
                item = schema.loads(text)
            except (ValueError, RecursionError):
                continue
            if (isinstance(item, dict) and type(item.get("cents")) is int
                    and 1 <= item["cents"] <= MAX_EVENT_CENTS and type(item.get("price")) is str
                    and _PRICE.fullmatch(item["price"])):
                lines.append({"cents": item["cents"], "price": item["price"]})
    invested = shadow.invested_cents(lines)
    if not invested or not price:
        return invested, None
    value = shadow.value_cents(lines, price)
    return invested, (value if value else None)


# ---- transactions (docs/adr/0007) ----------------------------------------------------------------------

def _transactions(events: list[dict], bought_cents: int, reasons: dict[str, str]) -> dict:
    """Round-ups grouped by the ISO week of their date, newest week first, capped, with FIFO status.

    Round-ups are matched to buy orders oldest first, in ledger append order. A round-up is committed when
    the running total through it is covered by the non-voided buys; a straddling one is waiting. No ids."""
    weeks: dict[tuple[int, int], list[dict]] = {}
    running = 0
    for e in events:
        if e["type"] != "roundup":
            continue
        running += e["cents"]
        row = {"date": e["date"], "merchant": e["merchant"], "paid_cents": e["amount_cents"],
               "roundup_cents": e["cents"], "status": "committed" if 0 < running <= bought_cents else "waiting"}
        weeks.setdefault(date.fromisoformat(e["date"]).isocalendar()[:2], []).append(row)
    keys = sorted(weeks, reverse=True)
    out, budget = [], schema.MAX_TXN_ROWS
    for key in keys[:schema.MAX_TXN_WEEKS]:
        rows = weeks[key]
        rows.sort(key=lambda r: r["date"], reverse=True)  # stable: same-day rows keep ledger append order
        shown = rows[:min(schema.MAX_TXN_ROWS_PER_WEEK, budget)]
        budget -= len(shown)
        paid = None if any(r["paid_cents"] is None for r in rows) else sum(r["paid_cents"] for r in rows)
        out.append({"week": f"{key[0]}-W{key[1]:02d}", "start": date.fromisocalendar(key[0], key[1], 1).isoformat(),
                    "count": len(rows), "paid_cents": paid, "roundup_cents": sum(r["roundup_cents"] for r in rows),
                    "committed_cents": sum(r["roundup_cents"] for r in rows if r["status"] == "committed"),
                    "rows_omitted": len(rows) - len(shown), "rows": shown})
    if any(w["paid_cents"] is None for w in out):
        reasons["transactions.weeks.paid_cents"] = "no_data"
    shown_rows = [r for w in out for r in w["rows"]]
    for field in ("paid_cents", "merchant"):
        if any(r[field] is None for r in shown_rows):
            reasons[f"transactions.rows.{field}"] = "no_data"
    return {"weeks": out, "older_weeks_omitted": len(keys) > schema.MAX_TXN_WEEKS}


# ---- the snapshot -----------------------------------------------------------------------------------

def _alert_code(event: dict) -> str:
    if event["type"] == "reconciled":
        return "order_dead_refunded"
    if event.get("kind") == "relink":
        return "relink"
    message = event.get("message", "")
    for prefix, code in _MESSAGE_PREFIXES:
        if message.startswith(prefix):
            return code
    return "other"


def target_rules(universe: guard.Universe, limits: guard.Limits) -> dict | None:
    """What a starting allocation must satisfy (docs/adr/0008), from the same Universe and Limits guard uses.

    None when a value would not fit the schema exactly (more than 50 ETFs, a non-integer or out-of-range
    min_holdings, a cap that is not whole basis points): the key is then left out rather than shown wrong,
    and the snapshot itself still exports. `spare targets check` uses the full limits either way."""
    allowed = sorted(universe.etfs)
    bps = Decimal(repr(limits.max_etf_weight)) * 10_000
    if (len(allowed) > schema.MAX_ALLOWED_SYMBOLS or type(limits.min_holdings) is not int
            or not 5 <= limits.min_holdings <= schema.MAX_ALLOWED_SYMBOLS
            or bps != bps.to_integral_value() or not 1 <= bps <= 3_500 or type(limits.allow_stocks) is not bool):
        return None
    return {"allowed": allowed, "min_holdings": limits.min_holdings, "max_etf_bps": int(bps),
            "stocks_enabled": limits.allow_stocks}


def _bps(part: int, whole: int) -> int:
    return (part * 20_000 + whole) // (2 * whole)  # half up, integers only


def build_snapshot(files: reader.StateFiles, *, as_of: date, now: datetime, source: str,
                   universe: guard.Universe | None = None) -> dict:
    """The snapshot dict for `files` as of the day `as_of`. `source` is git, directory or fixture."""
    universe = universe or config_mod.load_universe()
    known = frozenset(universe.etfs | universe.stocks)
    data = files.files
    if "ledger.jsonl" not in data:
        raise ExportError("state_empty")
    events = parse_ledger(data["ledger.jsonl"], known)

    reasons: dict[str, str] = {}
    cfg = _load_config(data)
    valid = cfg is not None
    paused = _paused(data)
    limits = cfg.limits if cfg else guard.Limits()

    with tempfile.TemporaryDirectory(prefix="spare-export-") as tmp:
        ledger = _open_ledger(events, tmp)  # only validated, trimmed events reach the real Ledger
        pot = ledger.pot_cents()
        invested_month = ledger.invested_in_month_cents(as_of.isoformat()[:7])
        held = ledger.holdings_cents()
        last_buy = ledger.last_buy_date()
        voided = ledger.voided_order_ids()
        buys = ledger.of_type("buy")
        bought_cents = sum(e["notional_cents"] for e in ledger.buys())  # orders placed, voided ones excluded

    week = as_of.isocalendar()[:2]
    roundups_week = sum(e["cents"] for e in events
                        if e["type"] == "roundup" and date.fromisoformat(e["date"]).isocalendar()[:2] == week)
    last_buy_index = max((i for i, e in enumerate(events) if e["type"] == "buy"), default=-1)
    since_last_buy = sum(e["cents"] for e in events[last_buy_index + 1:] if e["type"] == "roundup")

    # config
    config = {"valid": valid, "paused": paused}
    if cfg:
        config.update(enabled=cfg.enabled, dry_run=cfg.dry_run, multiplier=cfg.multiplier,
                      buy_weekday=cfg.buy_weekday, monthly_cap_cents=cfg.monthly_cap_cents, broker=cfg.broker,
                      bank=cfg.bank, alpaca_env=cfg.alpaca_env,
                      live_unlocked=cfg.alpaca_env == "live" and not cfg.dry_run and _gate_passed(data))
    else:
        for key in _CONFIG_KEYS:
            config[key] = None
            reasons[f"config.{key}"] = "unreadable"

    # mode
    mode = None
    if cfg:
        if source == "fixture":
            mode = "demo"
        elif cfg.dry_run or (cfg.alpaca_env == "live" and not config["live_unlocked"]):
            mode = "dry_run"
        else:
            mode = "live" if cfg.alpaca_env == "live" else "paper"
    if mode is None:
        reasons["mode"] = "unreadable"

    # targets and holdings
    status, target_bps = _targets(data, universe, limits)
    symbols = sorted(set(held) | set(target_bps))
    total = sum(held.values())
    holdings = []
    for symbol in symbols:
        cents = held.get(symbol, 0)
        holdings.append({"symbol": symbol, "committed_cents": cents,
                         "committed_bps": _bps(cents, total) if total else None,
                         "target_bps": target_bps.get(symbol) if status == "valid" else None,
                         "market_value_cents": None})
    if holdings:
        reasons["holdings.market_value_cents"] = "not_available_yet"
        if not total:
            reasons["holdings.committed_bps"] = "not_applicable"
        if any(h["target_bps"] is None for h in holdings):
            reasons["holdings.target_bps"] = "not_applicable"

    # next buy
    room = est = next_day = None
    blockers = set()
    if paused:
        blockers.add("paused")
    if status != "valid":
        blockers.add("no_targets" if status == "none" else "invalid_targets")
    if cfg:
        room = max(0, cfg.monthly_cap_cents - invested_month)
        est = engine.buy_amount(pot, cfg.monthly_cap_cents, invested_month)
        last = date.fromisoformat(last_buy) if last_buy else None
        next_day = next((d for d in (as_of + timedelta(days=i) for i in range(14))
                         if engine.is_buy_day(d, cfg.buy_weekday, last)), None)
        if next_day is None:
            raise _unreadable("no buy day found")
        if not cfg.enabled:
            blockers.add("disabled")
        if cfg.dry_run:
            blockers.add("dry_run")
        if est == 0:
            blockers.add("cap_reached" if pot >= engine.MIN_ORDER_CENTS else "pot_below_minimum")
        if last and last.isocalendar()[:2] == week:
            blockers.add("already_bought_this_week")
    else:
        blockers.add("config_invalid")
        for path in ("month_room_cents", "next_buy.date", "next_buy.estimate_cents"):
            reasons[path] = "unreadable"

    # valuation, shadow
    valuation_day, price, valuation_reason = None, None, "no_data"
    if "valuation.json" in data:
        valuation_reason = "unreadable"
        try:
            raw = _json(data["valuation.json"])
            if isinstance(raw, dict):
                valuation_day = _day(raw.get("day"))
                valuation_reason = None
                if type(raw.get("vti_price")) is str and _PRICE.fullmatch(raw["vti_price"]):
                    price = raw["vti_price"]
        except Exception:
            valuation_day = None
    if valuation_day is None:
        reasons["valuation.day"] = valuation_reason
    reasons["valuation.populations_match"] = "not_available_yet"
    shadow_invested, shadow_value = _shadow(data, price)
    if shadow_value is None:
        reasons["shadow.value_cents"] = "no_data"

    # recent buys and alerts
    rows = [{"date": e["date"], "symbol": e["symbol"], "cents": e["notional_cents"],
             "voided": e["client_order_id"] in voided, "fill_state": None} for e in buys]
    rows.sort(key=lambda r: r["symbol"])
    rows.sort(key=lambda r: r["date"], reverse=True)  # stable: same-day buys stay in symbol order
    rows = rows[:schema.MAX_BUYS]
    if rows:
        reasons["recent_buys.fill_state"] = "not_available_yet"
    alerts = [{"at": e["at"], "code": _alert_code(e)} for e in reversed(events)
              if e["type"] == "alert" or (e["type"] == "reconciled" and e.get("void"))][:schema.MAX_ALERTS]

    transactions = _transactions(events, bought_cents, reasons)

    # runs, freshness
    last_run, last_run_reason = _last_run(data, as_of)
    run_out = last_run or {k: None for k in ("day", "at", "status", "ok", "age_days")}
    if last_run is None:
        for key in run_out:
            reasons[f"last_run.{key}"] = last_run_reason
    if last_run is None and last_run_reason == "no_data":
        stale_reason = "never_run"
    elif last_run is None:
        stale_reason = "run_failed"  # cannot prove it ran, so it is not shown as fresh
    elif paused:
        stale_reason = "paused"
    elif not last_run["ok"]:
        stale_reason = "run_failed"
    elif last_run["age_days"] > schema.STALE_RUN_DAYS:
        stale_reason = "run_old"
    else:
        stale_reason = "none"

    pending = _pending_proposals(files.proposals, as_of)
    if pending is None:
        reasons["proposals.pending_count"] = "no_data"

    # fixed "not yet" fields
    reasons["account_alias"] = "not_available_yet"
    for path in ("cash_cents", "cash_as_of", "execution_state", "bank.status", "bank.last_sync_at",
                 "bank.last_reconciliation_at", "bank.workflow_run_id"):
        reasons[path] = "not_available_yet"
    commit = files.commit if source == "git" else None
    if commit is None:
        reasons["state_commit"] = "not_applicable"

    generated = (f"{as_of.isoformat()}{FIXTURE_TIME}" if source == "fixture"
                 else now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    snapshot = {
        "schema_version": schema.SCHEMA_VERSION,
        "schema_minor": schema.SCHEMA_MINOR,
        "generated_at": generated,
        "as_of": as_of.isoformat(),
        "producer": {"name": schema.PRODUCER_NAME, "version": __version__, "commit": None},
        "state_source": source,
        "state_commit": commit,
        "mode": mode,
        "account_alias": None,
        "reasons": reasons,
        "config": config,
        "ledger_events": len(events),
        "pot_cents": pot,
        "pot_basis": "committed",
        "roundups_week_cents": roundups_week,
        "roundups_since_last_buy_cents": since_last_buy,
        "invested_month_cents": invested_month,
        "month_room_cents": room,
        "invested_total_cents": total,
        "cash_cents": None,
        "cash_as_of": None,
        "next_buy": {"date": next_day.isoformat() if next_day else None, "estimate_cents": est,
                     "blockers": [b for b in codes.BLOCKERS if b in blockers]},
        "targets": {"status": status,
                    "items": [{"symbol": s, "weight_bps": target_bps[s]} for s in sorted(target_bps)]
                    if status == "valid" else []},
        "holdings": holdings,
        "valuation": {"day": valuation_day, "populations_match": None},
        "shadow": {"invested_cents": shadow_invested, "value_cents": shadow_value, "comparison_enabled": False},
        "recent_buys": rows,
        "alerts": alerts,
        "proposals": {"pending_count": pending},
        "last_run": run_out,
        "freshness": {"stale": stale_reason != "none", "stale_reason": stale_reason},
        "bank": {"status": None, "last_sync_at": None, "last_reconciliation_at": None, "workflow_run_id": None},
        "execution_state": None,
        "transactions": transactions,
    }
    rules = target_rules(universe, limits) if cfg else None  # no valid config: the limits are unknown
    if rules is not None:
        snapshot["target_rules"] = rules
    return snapshot


# ---- the command ----------------------------------------------------------------------------------------

class _Parser(argparse.ArgumentParser):
    def error(self, message):  # never print argparse's usage text, and never echo the input
        raise ExportError("usage")

    def exit(self, status=0, message=None):
        raise ExportError("usage")


def _parser() -> argparse.ArgumentParser:
    p = _Parser(prog="spare snapshot", add_help=False)
    p.add_argument("--state-dir")
    p.add_argument("--state-ref")
    p.add_argument("--repo")
    p.add_argument("--expected-remote")
    p.add_argument("--as-of")
    p.add_argument("--fetch", action="store_true")
    p.add_argument("--fixture", action="store_true")
    p.add_argument("--schema", action="store_true")
    return p


def _emit(stream, text: str) -> None:
    buffer = getattr(stream, "buffer", None)
    if buffer is not None:
        buffer.write(text.encode("utf-8"))  # bytes: Windows must not turn \n into \r\n
        buffer.flush()
    else:
        stream.write(text)
        stream.flush()


def schema_info() -> dict:
    """What `--schema` prints: the contract in machine-readable form."""
    return {"schema_version": schema.SCHEMA_VERSION, "schema_minor": schema.SCHEMA_MINOR,
            "supported_majors": list(schema.SUPPORTED_MAJORS), "top_keys": list(schema.TOP_KEYS),
            "optional_top_keys": list(schema.OPTIONAL_TOP_KEYS),
            "enums": {name.lower(): list(getattr(codes, name)) for name in codes.__all__},
            "nullable": {path: sorted(r) for path, r in schema.NULLABLE.items()}}


def _run(argv, now, environ) -> str:
    args = _parser().parse_args(argv)
    if args.schema:
        if len(argv) != 1:
            raise ExportError("usage")
        return json.dumps(schema_info(), indent=2, sort_keys=True) + "\n"
    if bool(args.state_dir) == bool(args.state_ref):
        raise ExportError("usage")
    try:
        as_of = date.fromisoformat(_day_arg(args.as_of)) if args.as_of else None
    except ValueError as e:
        raise ExportError("usage") from e
    if args.state_dir:
        if args.repo or args.expected_remote or args.fetch:
            raise ExportError("usage")
        source = "fixture" if args.fixture else "directory"
        files = reader.read_directory(args.state_dir)
    else:
        remote = args.expected_remote or environ.get("SPARE_EXPECTED_REMOTE")
        if not args.repo or not remote or args.fixture:
            raise ExportError("usage")
        source = "git"
        files = reader.read_git(args.repo, args.state_ref, remote, fetch=args.fetch)
    now = now or datetime.now(timezone.utc)
    snapshot = build_snapshot(files, as_of=as_of or now.astimezone(timezone.utc).date(), now=now, source=source)
    text = json.dumps(snapshot, indent=2, sort_keys=True) + "\n"
    try:
        reloaded = schema.loads(text)  # the strict loader the site uses
    except ValueError as e:
        raise ExportError("self_validation_failed") from e
    if schema.validate(reloaded):
        raise ExportError("self_validation_failed")
    return text


def _day_arg(value: str) -> str:
    if not _DATE.fullmatch(value):
        raise ValueError("date")
    return value


def main(argv: list[str] | None = None, stdout=None, stderr=None, now: datetime | None = None,
         environ=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    stdout = sys.stdout if stdout is None else stdout
    stderr = sys.stderr if stderr is None else stderr
    environ = os.environ if environ is None else environ
    try:
        text = _run(argv, now, environ)
    except ExportError as e:
        code = e.code
    except Exception:  # a bug or hostile input we did not anticipate: fixed code, no traceback
        code = "state_unreadable"
    else:
        _emit(stdout, text)
        return 0
    _emit(stderr, json.dumps({"error": code}) + "\n")
    return EXIT_CODES[code]
