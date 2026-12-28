"""Fixture state directories for the snapshot goldens (python -m spare fixtures).

Each scenario is a complete state directory in the formats spare/core writes (ledger.jsonl via
Ledger.append, targets.json, flags.json, ...), so the exporter, the dashboard and the tests can run
without a bank, a broker or a private repository. Everything is synthetic: round-ups are coarse
(a few events stand in for a week), merchants are invented and no account data exists.
Deterministic: the same scenario always writes the same bytes.
"""
from __future__ import annotations

import os
from pathlib import Path

from ..core import engine, shadow
from ..core.ledger import Ledger
from ..core.state import State

SCENARIOS = ("healthy", "empty", "stale", "paused", "dry_run", "relink", "transactions")
AS_OF = {name: "2026-03-04" for name in SCENARIOS}
AS_OF["empty"] = "2026-03-02"

TARGETS = {"BND": 0.2, "SGOV": 0.15, "VNQ": 0.1, "VTI": 0.35, "VXUS": 0.2}
SLICES = {"BND": 800, "SGOV": 600, "VNQ": 400, "VTI": 1400, "VXUS": 800}  # one $40 buy
BUY_PRICE, NOW_PRICE = "250.00", "260.00"  # VTI, so the all-VTI shadow is worth exactly +4%
# The only merchants a fixture or a public golden may contain (docs/adr/0007).
MERCHANTS = ("Corner Bakery Demo", "Example Fuel", "Sample Grocer", "Demo Books")


class FixtureError(Exception):
    pass


def _roundup(ledger: Ledger, n: int, day: str, cents: int, paid: bool = True) -> None:
    extra = {"amount_cents": 10_000 - cents} if paid else {}  # older ledgers have no amount_cents
    ledger.append("roundup", at=f"{day}T09:00:00+00:00", txn_id=f"fixture-{n:04d}", date=day,
                  cents=cents, merchant=MERCHANTS[n % len(MERCHANTS)], **extra)


def _buy_batch(ledger: Ledger, day: str, previous: str, ids: list[str]) -> str:
    batch = engine.batch_id(previous, ids)
    for symbol, cents in SLICES.items():
        ledger.append("buy", at=f"{day}T14:30:00+00:00", date=day, batch_id=batch, symbol=symbol,
                      notional_cents=cents, client_order_id=engine.client_order_id(batch, symbol),
                      status="filled", qty="1.000000000", price="1.00")
    return batch


def _history(ledger: Ledger, current: list[tuple[str, int]]) -> str:
    """Three weekly buys of $40 (Feb 16, Feb 23, Mar 2), then this week's round-ups. Returns the last batch id."""
    n, batch, ids = 0, "", []
    for buy_day, days in (("2026-02-16", ("09", "10", "11", "12")), ("2026-02-23", ("16", "17", "18", "19")),
                          ("2026-03-02", ("23", "24", "25", "26"))):
        for d in days:
            n += 1
            _roundup(ledger, n, f"2026-02-{d}", 1000)
            ids.append(f"fixture-{n:04d}")
        batch = _buy_batch(ledger, buy_day, batch, ids)
        ids = []
    for day, cents in current:
        n += 1
        _roundup(ledger, n, day, cents)
    return batch


def _write_common(state: State, name: str) -> None:
    root = state.root
    (root / "config.toml").write_text(
        f"dry_run = {'true' if name == 'dry_run' else 'false'}\nmultiplier = 2\n", encoding="utf-8")
    state._write_json("flags.json", {"paused": name == "paused"})
    state._write_json("targets.json", TARGETS)
    state._write_json("valuation.json", {"day": "2026-03-04", "vti_price": NOW_PRICE,
                                         "positions_cents": {}})
    (root / "proposals").mkdir()
    state._write_json("proposals/fixture0001.json", {
        "id": "fixture0001", "status": "approved", "created_at": "2026-02-20T09:00:00+00:00",
        "expires_at": "2026-02-27T09:00:00+00:00", "summary": "example", "targets": TARGETS})


def _last_run(state: State, day: str, status: str, ok: bool = True) -> None:
    state._write_json("last_run.json", {"status": status, "day": day, "ok": ok,
                                        "at": f"{day}T14:05:00+00:00"})


def write(out: str | os.PathLike, scenario: str) -> Path:
    """Write the scenario into `out` (created; must be empty). Returns the directory."""
    if scenario not in SCENARIOS:
        raise FixtureError("unknown scenario; choose one of " + ", ".join(SCENARIOS))
    root = Path(out)
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise FixtureError("the output directory must not exist or must be empty")
    root.mkdir(parents=True, exist_ok=True)
    state = State(root)
    ledger = state.ledger()
    if scenario == "empty":
        (root / "ledger.jsonl").write_text("", encoding="utf-8")
        return root
    _write_common(state, scenario)
    if scenario == "dry_run":
        for i, cents in enumerate([254] * 10 + [255] * 2, 1):
            _roundup(ledger, i, f"2026-03-0{2 + i % 3}", cents)
        _last_run(state, "2026-03-04", "dry_run")
        return root
    if scenario == "transactions":
        # healthy's history, then: this week's round-ups (the last has no amount_cents, an older-ledger row),
        # a Sunday round-up posted late (ISO week of Mar 1 is the week before), and the Mar 2 VTI order voided,
        # so its $14 goes back to waiting and a past week ends up part committed, part waiting.
        batch = _history(ledger, [("2026-03-02", 425), ("2026-03-03", 425)])
        _roundup(ledger, 15, "2026-03-04", 425, paid=False)
        _roundup(ledger, 16, "2026-03-01", 300)
        ledger.append("reconciled", at="2026-03-04T14:00:00+00:00", void=True, status="canceled",
                      client_order_id=engine.client_order_id(batch, "VTI"))
    elif scenario == "relink":
        _history(ledger, [("2026-03-02", 638), ("2026-03-03", 637)])
        ledger.append("alert", at="2026-03-04T14:05:00+00:00", kind="relink",
                      message="Your bank needs you to sign in again")
    else:
        _history(ledger, [("2026-03-02", 425), ("2026-03-03", 425), ("2026-03-04", 425)])
    for i in range(3):
        state.append_jsonl("shadow.jsonl", shadow.entry(("2026-02-16", "2026-02-23", "2026-03-02")[i],
                                                        4000, BUY_PRICE))
    if scenario == "stale":
        _last_run(state, "2026-02-27", "not_buy_day")
    elif scenario == "paused":
        _last_run(state, "2026-03-04", "paused")
    else:
        _last_run(state, "2026-03-04", "not_buy_day")
    return root
