# ADR 0007: Transactions in the snapshot (schema v1.1)

**Status:** accepted (owner decisions, 2026-12-28)

## Context

The owner wants a Transactions tab: purchases grouped by week, each with its date, store, amount paid and
the amount that went toward investing. ADR 0006 says merchant text never leaves the exporter. Each
`roundup` ledger event already stores `txn_id`, `date`, `cents`, `amount_cents` and `merchant`;
`engine.clean_merchant` caps the merchant at 60 characters and strips long digit runs. Nothing needs to
come from Plaid at view time, and `spare/core` does not change.

## Decision

- `SCHEMA_MINOR = 1`. One new **optional** top-level key, `transactions`. A consumer treats it as absent
  when the producer's minor is 0.
- Shape:
  - `transactions: {"weeks": [Week, ...], "older_weeks_omitted": bool}`, at most 8 weeks, newest first.
  - `Week: {"week": "YYYY-Www", "start": "YYYY-MM-DD", "count": int, "paid_cents": int|null,
    "roundup_cents": int, "committed_cents": int, "rows_omitted": int, "rows": [Row, ...]}`.
  - `Row: {"date": "YYYY-MM-DD", "merchant": str|null, "paid_cents": int|null, "roundup_cents": int,
    "status": "committed"|"waiting"}`.
- Caps: 8 weeks, 100 rows per week, 400 rows in total. Week totals are computed over all rows before the
  cap. Worst case is about 50 KB, far under the bridge's 1 MB limit.
- A week is the ISO week of the transaction `date` (same as `roundups_week_cents`); `start` is its Monday.
  Rows sort by date descending, then by ledger append order.
- No `txn_id` and no id of any kind is exported. The UI keys rows by index.
- **Status is first-in-first-out coverage, in ledger append order.** Let B be the sum of `notional_cents`
  of non-voided buys. Walk the round-ups in append order with a running sum. A round-up is `committed`
  if its running sum is above 0 and at most B, otherwise `waiting` (so a zero-cent round-up is never
  "in an order" when there are no buys). A round-up that straddles the boundary is
  `waiting`. A voided buy leaves B, so its money returns to `waiting`. This uses existing ledger views and
  adds no new money maths. Plainly: round-ups are matched to buy orders oldest first, and an order placed
  is not a confirmed fill.
- Labels in the UI: `committed` reads "In an order", `waiting` reads "Waiting for the next buy". Never
  "invested" or "filled".
- `paid_cents` is null when `amount_cents` is missing (older ledgers), with reason code `no_data`. Add
  `transactions.rows.paid_cents`, `transactions.rows.merchant` and `transactions.weeks.paid_cents` (a week
  total is null when any row's amount is unknown) to `NULLABLE`.
- **Merchant is the only free text allowed in the snapshot, and only at this path.**
  - Sanitizer: NFKD, drop non-ASCII, delete control, bidi and format characters, replace anything outside
    `[A-Za-z0-9 &'.,#*/+@()-]` with a space, collapse spaces, trim, cap at 40 characters. An empty result
    becomes null.
  - The schema re-checks `[A-Za-z0-9 &'.,#*/+@()-]{1,40}`.
  - The dashboard renders it with `textContent` only: never in an attribute, a URL or a `title`. It is
    never sent to Telegram, `brain` or any model. It reaches only the localhost browser, in memory.
  - Public fixtures and `dashboard/contract/*.json` use only merchants from a fixed invented list (for
    example "Corner Bakery Demo", "Example Fuel").

## Tests

- Schema: an unknown key, an extra row key, float cents, over-cap rows or weeks, a bad week string and
  unsorted order are rejected. Contradictions are rejected: `committed_cents` must equal the sum over
  committed rows and `count` equals rows plus `rows_omitted`. (A check that `paid_cents` is at least
  `roundup_cents` was dropped: a purchase under a dollar or a multiplier above 1 makes the round-up larger
  than the amount paid.)
- Sanitizer: hostile inputs (`<script>`, RTL override, zero-width characters, emoji, 10 KB, newline, `{{`,
  null bytes) come out safe. A canary merchant planted in every other event field never appears elsewhere
  in the output; the old blanket "no merchant" scan now allows exactly this one path.
- Status: no buy gives all waiting; a buy smaller than the pot gives a mixed result; a voided buy returns
  its rows to waiting; a straddling row is waiting; round-ups from other weeks still count toward the
  running sum.
- Dates: a Sunday/Monday boundary, a year boundary (2026-W53), a late-posted older transaction.
- Fixtures: the canary check on the real fixtures; contract merchants are a subset of the invented list.

## Consequences

- Merchant text exists only in the localhost process. `spare/core` is unchanged.
- The ledger records committed notionals until fill accounting lands (docs/PLAN.md 3.6), so the tab can
  show an order placed, not a confirmed fill.
- A "hide merchants" toggle (shoulder-surfing) is a sensible follow-up.
