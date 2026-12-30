# ADR 0015: a paper connection places practice orders

Status: accepted, 2026-12-30. Owner's decision. Amends ADR 0012 "Dry run first" and ADR 0014 for paper accounts only.

## Context

A dry run only lists what it would buy. The owner wants to see their real round-ups invested with play money.

## Decision

- With a **paper** Alpaca connection, the buy job places its orders in the paper account. Every other rule is the
  same: buy day, monthly cap, targets, guard checks, order ids, Pause.
- With a **live** connection nothing changes: dry run by default; real orders need dry runs with a plan on two days,
  a production bank link and the typed phrase. Practice buys do not count toward the two days.
- **Practice has its own ledger**, `practice-ledger.jsonl` in the state folder. Before each run it gets a copy of any new
  real round-ups; nothing is ever copied back. The real `ledger.jsonl` is never used with a paper account.
- The dashboard shows the practice ledger only while a paper account is connected, with the mode "Paper".

## Rejected

One shared ledger, voiding the practice buys when a live account connects. The security review showed ways a real
buy could be voided (and its money invested twice) or a paper order counted as real.

## Consequences

- After practising, all real round-ups are still in the pot. The monthly cap still limits each month.
- In paper mode the real ledger gets its round-ups from the daily bank sync only.
- Connecting a different paper account continues the same practice ledger.
- `spare/core` and the guard are unchanged.
