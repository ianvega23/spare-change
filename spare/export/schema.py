"""Snapshot schema v1: the only contract between spare-change and the dashboard.

`validate(snapshot)` returns a list of problems (empty = valid). It is strict on purpose: unknown
keys, wrong types, floats or bools where money should be, strings outside the enums and formats,
and a `0` where the rules require `null` are all rejected. Error messages name the field and the
rule, never the offending value, so a leaked merchant or id cannot reappear in a log.

Human-readable mirror: docs/snapshot-v1.md. Pure standard library; imports nothing from the money
path, so it can never alter it.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime

from . import codes
from .merchant import MERCHANT_PATTERN

SCHEMA_VERSION = 1  # major: bumped when a required field is added, removed or changes meaning
SCHEMA_MINOR = 2    # bumped when an optional field is added (1: `transactions`, ADR 0007; 2: `target_rules`, ADR 0008)
SUPPORTED_MAJORS = (1,)
PRODUCER_NAME = "spare-change"

MAX_CENTS = 10 ** 12  # $10 billion; anything bigger is a bug, not a balance
MAX_SAFE_INT = 2 ** 53  # JavaScript cannot represent integers above this exactly; always rejected
MAX_BUYS = 10
MAX_ALERTS = 5
MAX_TXN_WEEKS = 8
MAX_TXN_ROWS_PER_WEEK = 100
MAX_TXN_ROWS = 400
STALE_RUN_DAYS = 3  # mirrors spare.jobs.STALE_RUN_DAYS (not imported: the schema stays standalone)

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_TS = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_HEX40 = re.compile(r"[0-9a-f]{40}")
_ALIAS = re.compile(r"[0-9a-f]{16,64}")
_VERSION = re.compile(r"\d{1,3}\.\d{1,3}\.\d{1,3}(?:[-+][0-9A-Za-z.]{1,20})?")
_SYMBOL = re.compile(r"[A-Z][A-Z0-9.]{0,9}")
_WEEK = re.compile(r"\d{4}-W\d{2}")

_UNREADABLE = frozenset({"unreadable"})
_NOT_APPLICABLE = frozenset({"not_applicable"})
_NO_DATA = frozenset({"no_data", "unreadable"})
_LATER = frozenset({"not_available_yet", "no_data", "unreadable"})

# Every field that may be null, and the reason codes it may carry. Array fields use one path for
# all items (no index): "holdings.target_bps" covers every holdings row.
NULLABLE: dict[str, frozenset[str]] = {
    "state_commit": _NOT_APPLICABLE,
    "mode": _UNREADABLE,
    "account_alias": frozenset({"not_available_yet"}),
    "config.enabled": _UNREADABLE, "config.dry_run": _UNREADABLE, "config.multiplier": _UNREADABLE,
    "config.buy_weekday": _UNREADABLE, "config.monthly_cap_cents": _UNREADABLE,
    "config.broker": _UNREADABLE, "config.bank": _UNREADABLE,
    "config.alpaca_env": _UNREADABLE, "config.live_unlocked": _UNREADABLE,
    "month_room_cents": _UNREADABLE,
    "cash_cents": _LATER, "cash_as_of": _LATER,
    "next_buy.date": _UNREADABLE, "next_buy.estimate_cents": _UNREADABLE,
    "holdings.committed_bps": _NOT_APPLICABLE,
    "holdings.target_bps": _NOT_APPLICABLE,
    "holdings.market_value_cents": frozenset({"not_available_yet", "not_applicable"}),
    "valuation.day": _NO_DATA,
    "valuation.populations_match": frozenset({"not_available_yet"}),
    "shadow.value_cents": _NO_DATA,
    "recent_buys.fill_state": frozenset({"not_available_yet"}),
    "proposals.pending_count": _NO_DATA,
    "last_run.day": _NO_DATA, "last_run.at": _NO_DATA, "last_run.status": _NO_DATA,
    "last_run.ok": _NO_DATA, "last_run.age_days": _NO_DATA,
    "bank.status": _LATER, "bank.last_sync_at": _LATER, "bank.last_reconciliation_at": _LATER,
    "bank.workflow_run_id": _LATER,
    "execution_state": frozenset({"not_available_yet", "unreadable"}),
    "transactions.weeks.paid_cents": frozenset({"no_data"}),
    "transactions.rows.paid_cents": frozenset({"no_data"}),
    "transactions.rows.merchant": frozenset({"no_data"}),
}
_CONFIG_DEPENDENT = ("enabled", "dry_run", "multiplier", "buy_weekday", "monthly_cap_cents",
                     "broker", "bank", "alpaca_env", "live_unlocked")
_LAST_RUN_KEYS = ("day", "at", "status", "ok", "age_days")

TOP_KEYS = ("schema_version", "schema_minor", "generated_at", "as_of", "producer", "state_source",
            "state_commit", "mode", "account_alias", "reasons", "config", "ledger_events",
            "pot_cents", "pot_basis", "roundups_week_cents", "roundups_since_last_buy_cents",
            "invested_month_cents", "month_room_cents", "invested_total_cents", "cash_cents",
            "cash_as_of", "next_buy", "targets", "holdings", "valuation", "shadow", "recent_buys",
            "alerts", "proposals", "last_run", "freshness", "bank", "execution_state")
OPTIONAL_TOP_KEYS = ("transactions", "target_rules")  # added in minors 1 and 2; absent from older producers
MAX_ALLOWED_SYMBOLS = 50


def _reject_constant(name):
    raise ValueError(f"{name} is not allowed in a snapshot")


def _no_duplicates(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key in snapshot")
        out[key] = value
    return out


def loads(text: str | bytes):
    """Parse snapshot JSON strictly: duplicate keys, NaN, Infinity and integers above 2**53 are
    errors (ValueError). Use this, not json.loads, on anything that will go through validate()."""
    return json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_reject_constant,
                      parse_int=_safe_int)


def _safe_int(text: str) -> int:
    value = int(text)
    if abs(value) > MAX_SAFE_INT:
        raise ValueError("integer above 2**53 is not allowed in a snapshot")
    return value


def is_supported(snapshot) -> bool:
    """True when the major version is one this code (and the site) understands."""
    version = snapshot.get("schema_version") if isinstance(snapshot, dict) else None
    return type(version) is int and version in SUPPORTED_MAJORS


def validate(snapshot) -> list[str]:
    """Problems with `snapshot`, or [] when it is a valid schema-v1 snapshot."""
    if not isinstance(snapshot, dict):
        return ["snapshot: must be a JSON object"]
    if not is_supported(snapshot):
        return ["schema_version: unsupported major version (supported: "
                + ", ".join(str(m) for m in SUPPORTED_MAJORS) + ")"]
    return _Validator(snapshot).run()


class _Validator:
    def __init__(self, snap: dict):
        self.snap = snap
        self.errors: list[str] = []
        self.nulls: set[str] = set()

    # ---- primitives: each returns the value when valid, else records an error and returns None --

    def err(self, path: str, rule: str) -> None:
        self.errors.append(f"{path}: {rule}")

    def integer(self, path, v, lo=0, hi=MAX_CENTS):
        if type(v) is not int:
            self.err(path, "must be an integer (no floats, bools or strings)")
        elif abs(v) > MAX_SAFE_INT:
            self.err(path, "integer above 2**53")
        elif not lo <= v <= hi:
            self.err(path, f"must be between {lo} and {hi}")
        else:
            return v
        return None

    def boolean(self, path, v):
        if type(v) is not bool:
            self.err(path, "must be true or false")
            return None
        return v

    def choice(self, path, v, options):
        if type(v) is not str or v not in options:
            self.err(path, "must be one of " + ", ".join(options))
            return None
        return v

    def day(self, path, v):
        if type(v) is str and _DATE.fullmatch(v):
            try:
                date.fromisoformat(v)
                return v
            except ValueError:
                pass
        self.err(path, "must be a real date, YYYY-MM-DD")
        return None

    def stamp(self, path, v):
        if type(v) is str and _TS.fullmatch(v):
            try:
                datetime.strptime(v, "%Y-%m-%dT%H:%M:%SZ")
                return v
            except ValueError:
                pass
        self.err(path, "must be a UTC timestamp, YYYY-MM-DDTHH:MM:SSZ")
        return None

    def pattern(self, path, v, rx, what):
        if type(v) is not str or not rx.fullmatch(v):
            self.err(path, f"must be {what}")
            return None
        return v

    def obj(self, path, v, keys, optional=()):
        if not isinstance(v, dict):
            self.err(path, "must be an object")
            return None
        for k in v:
            if k not in keys and k not in optional:
                self.err(f"{path}.{k}" if path else str(k), "unknown key")
        for k in keys:
            if k not in v:
                self.err(f"{path}.{k}" if path else k, "required key is missing")
        return v

    def array(self, path, v, max_len):
        if not isinstance(v, list):
            self.err(path, "must be an array")
            return []
        if len(v) > max_len:
            self.err(path, f"at most {max_len} items")
            return v[:max_len]
        return v

    def nullable(self, path, v, check, rule_path=None):
        """None is recorded (it then needs a reason); anything else must pass `check`."""
        if v is None:
            self.nulls.add(rule_path or path)
            return None
        return check(path, v)

    def money(self, path, v, lo=0):
        return self.integer(path, v, lo, MAX_CENTS)

    def bps(self, path, v, lo=0):
        return self.integer(path, v, lo, 10_000)

    # ---- the whole snapshot ---------------------------------------------------------------

    def run(self) -> list[str]:
        s = self.snap
        self.obj("", s, TOP_KEYS, OPTIONAL_TOP_KEYS)
        g = s.get
        self.integer("schema_version", g("schema_version"), SCHEMA_VERSION, SCHEMA_VERSION)
        minor = self.integer("schema_minor", g("schema_minor"), 0, SCHEMA_MINOR)
        self.stamp("generated_at", g("generated_at"))
        as_of = self.day("as_of", g("as_of"))
        self.producer(g("producer"))
        source = self.choice("state_source", g("state_source"), codes.STATE_SOURCES)
        commit = self.nullable("state_commit", g("state_commit"),
                               lambda p, v: self.pattern(p, v, _HEX40, "40 lowercase hex characters"))
        if source == "git" and g("state_commit") is None:
            self.err("state_commit", "must be set when state_source is git")
        if source not in (None, "git") and commit is not None:
            self.err("state_commit", "only exists when state_source is git")
        self.nullable("account_alias", g("account_alias"),
                      lambda p, v: self.pattern(p, v, _ALIAS, "an opaque lowercase hex alias"))
        cfg = self.config(g("config"))
        mode = self.nullable("mode", g("mode"), lambda p, v: self.choice(p, v, codes.MODES))
        self.mode_rules(mode, source, cfg)

        self.integer("ledger_events", g("ledger_events"))
        self.money("pot_cents", g("pot_cents"), lo=-MAX_CENTS)  # may go negative after fix 3.5
        self.choice("pot_basis", g("pot_basis"), codes.POT_BASES)
        for key in ("roundups_week_cents", "roundups_since_last_buy_cents", "invested_month_cents",
                    "invested_total_cents"):
            self.money(key, g(key))
        room = self.nullable("month_room_cents", g("month_room_cents"), self.money)
        self.cash(g("cash_cents"), g("cash_as_of"))

        nb = self.next_buy(g("next_buy"), cfg)
        self.month_room_rule(room, g("invested_month_cents"), cfg)
        tg = self.targets(g("targets"))
        holdings = self.holdings_block(g("holdings"), tg, g("invested_total_cents"))
        val = self.valuation(g("valuation"))
        self.holdings_market_value(holdings, val)
        self.shadow(g("shadow"))
        self.recent_buys(g("recent_buys"))
        self.alerts(g("alerts"))
        self.proposals(g("proposals"))
        lr = self.last_run(g("last_run"))
        self.freshness(g("freshness"), lr)
        self.bank(g("bank"))
        self.nullable("execution_state", g("execution_state"),
                      lambda p, v: self.choice(p, v, codes.EXECUTION_STATES))
        if "transactions" in s:
            if minor == 0:
                self.err("transactions", "needs schema_minor 1 or higher")
            self.transactions(g("transactions"))
        if "target_rules" in s:
            if type(minor) is int and minor < 2:
                self.err("target_rules", "needs schema_minor 2 or higher")
            self.target_rules(g("target_rules"))

        self.blocker_rules(nb, cfg, tg, g("pot_cents"), g("month_room_cents"))
        self.estimate_rules(nb, g("pot_cents"), g("month_room_cents"), cfg)
        self.reasons(g("reasons"))
        return self.errors

    # ---- sections ---------------------------------------------------------------------------

    def producer(self, v):
        v = self.obj("producer", v, ("name", "version", "commit"))
        if v is None:
            return
        self.choice("producer.name", v.get("name"), (PRODUCER_NAME,))
        self.pattern("producer.version", v.get("version"), _VERSION, "a version like 0.1.0")
        c = v.get("commit")
        if c is not None:
            self.pattern("producer.commit", c, _HEX40, "40 lowercase hex characters or null")

    def config(self, v):
        keys = ("valid", "paused", "enabled", "dry_run", "multiplier", "buy_weekday",
                "monthly_cap_cents", "broker", "bank", "alpaca_env", "live_unlocked")
        v = self.obj("config", v, keys)
        if v is None:
            return None
        valid = self.boolean("config.valid", v.get("valid"))
        self.boolean("config.paused", v.get("paused"))
        checks = {"enabled": self.boolean,
                  "dry_run": self.boolean,
                  "multiplier": lambda p, x: self.integer(p, x, 1, 3),
                  "buy_weekday": lambda p, x: self.integer(p, x, 0, 4),
                  "monthly_cap_cents": lambda p, x: self.integer(p, x, 100, MAX_CENTS),
                  "broker": lambda p, x: self.choice(p, x, codes.BROKERS),
                  "alpaca_env": lambda p, x: self.choice(p, x, codes.ALPACA_ENVS),
                  "live_unlocked": self.boolean,
                  "bank": lambda p, x: self.choice(p, x, codes.BANKS)}
        for k in _CONFIG_DEPENDENT:
            self.nullable(f"config.{k}", v.get(k), checks[k])
            if valid is True and v.get(k) is None:
                self.err(f"config.{k}", "cannot be null when config.valid is true")
            if valid is False and v.get(k) is not None:
                self.err(f"config.{k}", "must be null when config.valid is false (0 or false is not 'unknown')")
        return v

    def mode_rules(self, mode, source, cfg):
        cfg = cfg or {}
        valid = cfg.get("valid")
        if (mode is None) != (valid is False):
            self.err("mode", "is null exactly when config.valid is false")
        if mode == "demo" and source != "fixture":
            self.err("mode", "demo is only for state_source fixture")
        if source == "fixture" and mode not in ("demo", None):
            self.err("mode", "must be demo for state_source fixture")
        if valid is True and cfg.get("live_unlocked") is True and not (
                cfg.get("alpaca_env") == "live" and cfg.get("dry_run") is False):
            self.err("config.live_unlocked", "requires alpaca_env live and dry_run false")
        if mode in ("dry_run", "paper", "live") and valid is True:
            env, dry, unlocked = cfg.get("alpaca_env"), cfg.get("dry_run"), cfg.get("live_unlocked")
            if dry is True and mode != "dry_run":
                self.err("mode", "must be dry_run whenever config.dry_run is true")
            if mode == "live" and not (env == "live" and dry is False and unlocked is True):
                self.err("mode", "live only when alpaca_env is live, dry_run is false and go-live passed")
            if mode == "paper" and not (env == "paper" and dry is False):
                self.err("mode", "paper only when alpaca_env is paper and dry_run is false")
            if mode == "dry_run" and dry is False and not (env == "live" and unlocked is False):
                self.err("mode", "dry_run needs config.dry_run true (or live env still locked)")

    def cash(self, cash, as_of):
        c = self.nullable("cash_cents", cash, lambda p, v: self.money(p, v))
        a = self.nullable("cash_as_of", as_of, self.stamp)
        if (cash is None) != (as_of is None):
            self.err("cash_cents", "and cash_as_of must both be null or both be set")
        return c, a

    def next_buy(self, v, cfg):
        v = self.obj("next_buy", v, ("date", "estimate_cents", "blockers"))
        if v is None:
            return None
        self.nullable("next_buy.date", v.get("date"), self.day)
        self.nullable("next_buy.estimate_cents", v.get("estimate_cents"), self.money)
        blockers = self.array("next_buy.blockers", v.get("blockers"), len(codes.BLOCKERS))
        ok = True
        for i, b in enumerate(blockers):
            if self.choice(f"next_buy.blockers[{i}]", b, codes.BLOCKERS) is None:
                ok = False
        if ok:
            idx = [codes.BLOCKERS.index(b) for b in blockers]
            if idx != sorted(set(idx)):
                self.err("next_buy.blockers", "must be unique and in canonical order")
        return v

    def month_room_rule(self, room, invested, cfg):
        if not cfg:
            return
        if cfg.get("valid") is False and room is not None:
            self.err("month_room_cents", "must be null when config.valid is false")
        if cfg.get("valid") is True:
            cap = cfg.get("monthly_cap_cents")
            if room is None:
                self.err("month_room_cents", "cannot be null when config.valid is true")
            elif type(cap) is int and type(invested) is int and room != max(0, cap - invested):
                self.err("month_room_cents", "must equal max(0, monthly_cap_cents - invested_month_cents)")

    def targets(self, v):
        v = self.obj("targets", v, ("status", "items"))
        if v is None:
            return {}
        status = self.choice("targets.status", v.get("status"), codes.TARGET_STATUSES)
        items = self.array("targets.items", v.get("items"), 50)
        weights: dict[str, int] = {}
        for i, item in enumerate(items):
            item = self.obj(f"targets.items[{i}]", item, ("symbol", "weight_bps"))
            if item is None:
                continue
            sym = self.pattern(f"targets.items[{i}].symbol", item.get("symbol"), _SYMBOL, "a ticker symbol")
            w = self.bps(f"targets.items[{i}].weight_bps", item.get("weight_bps"), lo=1)
            if sym and w:
                if sym in weights:
                    self.err(f"targets.items[{i}].symbol", "duplicate symbol")
                weights[sym] = w
        if status == "valid" and (not items or sum(weights.values()) != 10_000):
            self.err("targets.items", "weight_bps must be non-empty and sum to exactly 10000 when status is valid")
        if status in ("none", "invalid") and items:
            self.err("targets.items", "must be empty unless status is valid")
        return {"status": status, "weights": weights}

    def holdings_block(self, v, tg, invested_total):
        rows = self.array("holdings", v, 100)
        out = []
        total = 0
        seen = set()
        for i, row in enumerate(rows):
            p = f"holdings[{i}]"
            row = self.obj(p, row, ("symbol", "committed_cents", "committed_bps", "target_bps",
                                    "market_value_cents"))
            if row is None:
                continue
            sym = self.pattern(f"{p}.symbol", row.get("symbol"), _SYMBOL, "a ticker symbol")
            if sym in seen:
                self.err(f"{p}.symbol", "duplicate symbol")
            seen.add(sym)
            cents = self.money(f"{p}.committed_cents", row.get("committed_cents"))
            total += cents or 0
            self.nullable(f"{p}.committed_bps", row.get("committed_bps"),
                          lambda pp, x: self.bps(pp, x), "holdings.committed_bps")
            self.nullable(f"{p}.target_bps", row.get("target_bps"),
                          lambda pp, x: self.bps(pp, x, lo=1), "holdings.target_bps")
            self.nullable(f"{p}.market_value_cents", row.get("market_value_cents"), self.money,
                          "holdings.market_value_cents")
            # null-vs-zero rules
            if type(invested_total) is int:
                if invested_total == 0 and row.get("committed_bps") is not None:
                    self.err(f"{p}.committed_bps", "must be null when nothing is invested (0 is not 'no data')")
                if invested_total > 0 and row.get("committed_bps") is None:
                    self.err(f"{p}.committed_bps", "cannot be null once something is invested")
            if tg:
                expected = tg["weights"].get(sym) if tg["status"] == "valid" else None
                if row.get("target_bps") != expected:
                    self.err(f"{p}.target_bps", "must equal the symbol's targets weight_bps, else null")
            out.append(row)
        if type(invested_total) is int and total != invested_total:
            self.err("invested_total_cents", "must equal the sum of holdings committed_cents")
        return out

    def valuation(self, v):
        v = self.obj("valuation", v, ("day", "populations_match"))
        if v is None:
            return None
        self.nullable("valuation.day", v.get("day"), self.day)
        self.nullable("valuation.populations_match", v.get("populations_match"), self.boolean)
        if v.get("day") is None and v.get("populations_match") is not None:
            self.err("valuation.populations_match", "must be null without a valuation day")
        return v

    def holdings_market_value(self, holdings, val):
        match = val.get("populations_match") if val else None
        for i, row in enumerate(holdings):
            if row.get("market_value_cents") is not None and match is not True:
                self.err(f"holdings[{i}].market_value_cents",
                         "must be null unless valuation.populations_match is true (0 is not 'unknown')")

    def shadow(self, v):
        v = self.obj("shadow", v, ("invested_cents", "value_cents", "comparison_enabled"))
        if v is None:
            return
        inv = self.money("shadow.invested_cents", v.get("invested_cents"))
        self.nullable("shadow.value_cents", v.get("value_cents"), self.money)
        if self.boolean("shadow.comparison_enabled", v.get("comparison_enabled")) is True:
            self.err("shadow.comparison_enabled", "must be false until fix 3.7 lands")
        if inv == 0 and v.get("value_cents") is not None:
            self.err("shadow.value_cents", "must be null when shadow.invested_cents is 0 (0 is not 'no data')")

    def recent_buys(self, v):
        rows = self.array("recent_buys", v, MAX_BUYS)
        for i, row in enumerate(rows):
            p = f"recent_buys[{i}]"
            row = self.obj(p, row, ("date", "symbol", "cents", "voided", "fill_state"))
            if row is None:
                continue
            self.day(f"{p}.date", row.get("date"))
            self.pattern(f"{p}.symbol", row.get("symbol"), _SYMBOL, "a ticker symbol")
            self.money(f"{p}.cents", row.get("cents"), lo=1)
            self.boolean(f"{p}.voided", row.get("voided"))
            self.nullable(f"{p}.fill_state", row.get("fill_state"),
                          lambda pp, x: self.choice(pp, x, codes.FILL_STATES), "recent_buys.fill_state")

    def alerts(self, v):
        for i, row in enumerate(self.array("alerts", v, MAX_ALERTS)):
            p = f"alerts[{i}]"
            row = self.obj(p, row, ("at", "code"))
            if row is None:
                continue
            self.stamp(f"{p}.at", row.get("at"))
            self.choice(f"{p}.code", row.get("code"), codes.ALERT_CODES)

    def proposals(self, v):
        v = self.obj("proposals", v, ("pending_count",))
        if v is not None:
            self.nullable("proposals.pending_count", v.get("pending_count"),
                          lambda p, x: self.integer(p, x, 0, 10_000))

    def last_run(self, v):
        v = self.obj("last_run", v, _LAST_RUN_KEYS)
        if v is None:
            return None
        checks = {"day": self.day, "at": self.stamp,
                  "status": lambda p, x: self.choice(p, x, codes.RUN_STATUSES),
                  "ok": self.boolean, "age_days": lambda p, x: self.integer(p, x, 0, 100_000)}
        for k in _LAST_RUN_KEYS:
            self.nullable(f"last_run.{k}", v.get(k), checks[k])
        nulls = [v.get(k) is None for k in _LAST_RUN_KEYS]
        if any(nulls) and not all(nulls):
            self.err("last_run", "fields are all null or all set")
        return v

    def freshness(self, v, lr):
        v = self.obj("freshness", v, ("stale", "stale_reason"))
        if v is None:
            return
        stale = self.boolean("freshness.stale", v.get("stale"))
        reason = self.choice("freshness.stale_reason", v.get("stale_reason"), codes.STALE_REASONS)
        if stale is not None and reason is not None and stale != (reason != "none"):
            self.err("freshness.stale", "must be true exactly when stale_reason is not none")
        if lr:
            if lr.get("day") is None:
                if reason not in (None, "never_run", "run_failed"):
                    self.err("freshness.stale_reason", "must be never_run or run_failed without a last run")
            else:
                if reason == "never_run":
                    self.err("freshness.stale_reason", "never_run contradicts a recorded last run")
                age = lr.get("age_days")
                if type(age) is int and age > STALE_RUN_DAYS and stale is False:
                    self.err("freshness.stale", f"must be true when the last run is over {STALE_RUN_DAYS} days old")

    def bank(self, v):
        v = self.obj("bank", v, ("status", "last_sync_at", "last_reconciliation_at", "workflow_run_id"))
        if v is None:
            return
        self.nullable("bank.status", v.get("status"), lambda p, x: self.choice(p, x, codes.BANK_STATUSES))
        self.nullable("bank.last_sync_at", v.get("last_sync_at"), self.stamp)
        self.nullable("bank.last_reconciliation_at", v.get("last_reconciliation_at"), self.stamp)
        self.nullable("bank.workflow_run_id", v.get("workflow_run_id"),
                      lambda p, x: self.integer(p, x, 1, 10 ** 15))

    # ---- target rules (minor 2, docs/adr/0008) ------------------------------------------------

    def target_rules(self, v):
        v = self.obj("target_rules", v, ("allowed", "min_holdings", "max_etf_bps", "stocks_enabled"))
        if v is None:
            return
        allowed = self.array("target_rules.allowed", v.get("allowed"), MAX_ALLOWED_SYMBOLS)
        seen = []
        for i, sym in enumerate(allowed):
            sym = self.pattern(f"target_rules.allowed[{i}]", sym, _SYMBOL, "a ticker symbol")
            if sym:
                seen.append(sym)
        if seen != sorted(set(seen)):
            self.err("target_rules.allowed", "symbols must be sorted and unique")
        self.integer("target_rules.min_holdings", v.get("min_holdings"), 5, MAX_ALLOWED_SYMBOLS)
        self.integer("target_rules.max_etf_bps", v.get("max_etf_bps"), 1, 3_500)
        self.boolean("target_rules.stocks_enabled", v.get("stocks_enabled"))

    # ---- transactions (minor 1, docs/adr/0007) ------------------------------------------------

    def transactions(self, v):
        v = self.obj("transactions", v, ("weeks", "older_weeks_omitted"))
        if v is None:
            return
        older = self.boolean("transactions.older_weeks_omitted", v.get("older_weeks_omitted"))
        weeks = self.array("transactions.weeks", v.get("weeks"), MAX_TXN_WEEKS)
        total, previous = 0, None
        for i, week in enumerate(weeks):
            start, shown = self.week(f"transactions.weeks[{i}]", week)
            total += shown
            if start is not None:
                if previous is not None and start >= previous:
                    self.err(f"transactions.weeks[{i}].start", "weeks must be newest first, each once")
                previous = start
        if total > MAX_TXN_ROWS:
            self.err("transactions.weeks", f"at most {MAX_TXN_ROWS} rows in total")
        if older is True and len(weeks) != MAX_TXN_WEEKS:
            self.err("transactions.older_weeks_omitted", "can only be true when all 8 weeks are listed")

    def week(self, p, w):
        """Check one week. Returns (its Monday as a date or None, number of rows listed)."""
        w = self.obj(p, w, ("week", "start", "count", "paid_cents", "roundup_cents", "committed_cents",
                            "rows_omitted", "rows"))
        if w is None:
            return None, 0
        label = self.pattern(f"{p}.week", w.get("week"), _WEEK, "an ISO week like 2026-W10")
        start_text = self.day(f"{p}.start", w.get("start"))
        start = None
        if start_text is not None:
            start = date.fromisoformat(start_text)
            iso = start.isocalendar()
            if start.weekday() != 0:
                self.err(f"{p}.start", "must be a Monday")
                start = None
            elif label is not None and label != f"{iso[0]}-W{iso[1]:02d}":
                self.err(f"{p}.week", "must be the ISO week that start falls in")
        count = self.integer(f"{p}.count", w.get("count"), 1, 10 ** 7)
        paid = self.nullable(f"{p}.paid_cents", w.get("paid_cents"), self.money, "transactions.weeks.paid_cents")
        roundup = self.money(f"{p}.roundup_cents", w.get("roundup_cents"))
        committed = self.money(f"{p}.committed_cents", w.get("committed_cents"))
        omitted = self.integer(f"{p}.rows_omitted", w.get("rows_omitted"), 0, 10 ** 7)
        rows = self.array(f"{p}.rows", w.get("rows"), MAX_TXN_ROWS_PER_WEEK)

        sums = {"roundup": 0, "committed": 0, "paid": 0, "ok": True, "paid_null": False}
        last_day = None
        for j, row in enumerate(rows):
            day = self.row(f"{p}.rows[{j}]", row, start, sums)
            if day is not None and last_day is not None and day > last_day:
                self.err(f"{p}.rows[{j}].date", "rows must be sorted by date, newest first")
            last_day = day if day is not None else last_day

        if count is not None and omitted is not None and count != len(rows) + omitted:
            self.err(f"{p}.count", "must equal the rows listed plus rows_omitted")
        if roundup is not None and committed is not None and committed > roundup:
            self.err(f"{p}.committed_cents", "cannot exceed roundup_cents")
        if sums["ok"] and roundup is not None and committed is not None and omitted is not None:
            if omitted == 0:
                if committed != sums["committed"]:
                    self.err(f"{p}.committed_cents", "must equal the sum over committed rows")
                if roundup != sums["roundup"]:
                    self.err(f"{p}.roundup_cents", "must equal the sum over rows")
                if (w.get("paid_cents") is None) != sums["paid_null"] or (
                        paid is not None and paid != sums["paid"]):
                    self.err(f"{p}.paid_cents", "must be the sum of row paid_cents, null if any row is null")
            else:
                if committed < sums["committed"]:
                    self.err(f"{p}.committed_cents", "cannot be below the committed rows listed")
                if roundup < sums["roundup"]:
                    self.err(f"{p}.roundup_cents", "cannot be below the rows listed")
                if paid is not None and (sums["paid_null"] or paid < sums["paid"]):
                    self.err(f"{p}.paid_cents", "contradicts the rows listed")
        return start, len(rows)

    def row(self, p, row, start, sums):
        row = self.obj(p, row, ("date", "merchant", "paid_cents", "roundup_cents", "status"))
        if row is None:
            sums["ok"] = False
            return None
        day_text = self.day(f"{p}.date", row.get("date"))
        day = date.fromisoformat(day_text) if day_text else None
        if day is not None and start is not None and not 0 <= (day - start).days <= 6:
            self.err(f"{p}.date", "must fall in the week")
        self.nullable(f"{p}.merchant", row.get("merchant"),
                      lambda pp, x: self.pattern(pp, x, MERCHANT_PATTERN,
                                                 "1 to 40 characters from A-Z a-z 0-9 space & ' . , # * / + @ ( ) -"),
                      "transactions.rows.merchant")
        paid = self.nullable(f"{p}.paid_cents", row.get("paid_cents"), self.money, "transactions.rows.paid_cents")
        roundup = self.money(f"{p}.roundup_cents", row.get("roundup_cents"))
        status = self.choice(f"{p}.status", row.get("status"), codes.TXN_STATUSES)
        if roundup is None or status is None or (paid is None and row.get("paid_cents") is not None):
            sums["ok"] = False
        else:
            sums["roundup"] += roundup
            if status == "committed":
                sums["committed"] += roundup
            if paid is None:
                sums["paid_null"] = True
            else:
                sums["paid"] += paid
        return day

    # ---- cross-field rules ------------------------------------------------------------------

    def blocker_rules(self, nb, cfg, tg, pot, room):
        if not nb or not isinstance(nb.get("blockers"), list):
            return
        b = set(x for x in nb["blockers"] if isinstance(x, str))
        valid = (cfg or {}).get("valid")

        def expect(code, condition, path="next_buy.blockers"):
            if (code in b) != bool(condition):
                self.err(path, f"{code} must be listed exactly when it applies")

        if cfg:
            expect("config_invalid", valid is False)
            expect("paused", cfg.get("paused") is True)
            if valid is True:
                expect("disabled", cfg.get("enabled") is False)
                expect("dry_run", cfg.get("dry_run") is True)
        if tg and tg.get("status"):
            expect("no_targets", tg["status"] == "none")
            expect("invalid_targets", tg["status"] == "invalid")
        if valid is False:
            if nb.get("date") is not None:
                self.err("next_buy.date", "must be null when config.valid is false")
        elif valid is True and nb.get("date") is None:
            self.err("next_buy.date", "cannot be null when config.valid is true")

    def estimate_rules(self, nb, pot, room, cfg):
        if not nb or not cfg:
            return
        valid = cfg.get("valid")
        est = nb.get("estimate_cents")
        blockers = nb.get("blockers") if isinstance(nb.get("blockers"), list) else []
        if valid is False:
            if est is not None:
                self.err("next_buy.estimate_cents", "must be null when config.valid is false")
            return
        if est is None:
            if valid is True:
                self.err("next_buy.estimate_cents", "cannot be null when config.valid is true")
            return
        if type(est) is not int:
            return
        small = [c for c in ("pot_below_minimum", "cap_reached") if c in blockers]
        if est == 0 and len(small) != 1:
            self.err("next_buy.estimate_cents", "0 requires exactly one of pot_below_minimum or cap_reached")
        if est > 0 and small:
            self.err("next_buy.estimate_cents", "must be 0 when pot_below_minimum or cap_reached is listed")
        if type(pot) is int and est > max(pot, 0):
            self.err("next_buy.estimate_cents", "cannot exceed pot_cents")
        if type(room) is int and est > room:
            self.err("next_buy.estimate_cents", "cannot exceed month_room_cents")

    def reasons(self, v):
        if not isinstance(v, dict):
            self.err("reasons", "must be an object")
            return
        for path, code in v.items():
            if path not in NULLABLE:
                self.err("reasons", "has a key that is not a nullable field")
            elif path not in self.nulls:
                self.err(f"reasons.{path}", "has a reason but the field is not null")
            elif type(code) is not str or code not in NULLABLE[path]:
                self.err(f"reasons.{path}", "must be one of " + ", ".join(sorted(NULLABLE[path])))
        for path in sorted(self.nulls):
            if path not in v:
                self.err(f"reasons.{path}", "a null field needs a reason code")
