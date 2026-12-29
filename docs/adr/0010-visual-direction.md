# ADR 0010: Visual direction for the dashboard (private-bank ledger)

**Status:** look superseded by ADR 0011 (2026-12-29); its wording and data rules still apply. Originally accepted (owner decisions, 2026-12-28). Amends where ADR 0009's Connect content is placed, not its
rules.

## Context

The design critique (`.impeccable/critique/2026-12-29T04-23-22Z__dashboard-web.md`, local only: 41 findings,
24/40) found the copy and the honest-data rules strong but the visual shell generic: system sans everywhere,
rounded white cards, pill chips, blue beside green, one weight. The Overview never answers "did this week's buy
happen?", and the best news ("Already bought this week") shows as an amber blocker. The owner chose a
"private-bank ledger" direction and asked for every finding to go into this redesign.

Fixed: no change to `spare/`, `server.py`, `bridge.py`, `dom.js`, the contract or the snapshot schema. The CSP
stays unchanged. No new requests, scripts, fonts or files in `web/`. Colours and sizes live in `tokens.css`
only (the lint test). Text goes in with `textContent` only. The UI never says "invested" or "filled".

## Decision

### 1. Four tabs: Overview, Holdings, Ledger, Setup

- **Ledger** = Activity + Transactions: buys grouped by date, the last check, purchases by week, alerts.
- **Setup** (page title "Setup and health") = Connect + Health: the ADR 0009 notice and status rows, steps and
  secrets, then versions, state, config, the last bridge error and unavailable fields. Bank-link status is one
  function, so Health stops hard-coding "Not reported yet".
- **Old routes keep working.** `routeFromHash` maps `#/activity` and `#/transactions` to `/ledger`, and
  `#/connect` and `#/health` to `/setup`, by own-property lookup (`#/constructor` still gives null).
  `aria-current` follows the result. The hash is not rewritten, so routing in app.js does not change.
- The section builders stay exported. The new page builder is `renderSetupPage` (`renderSetup` is taken by
  the no-state screen).

### 2. Visual system

- Warm paper background, kept on purpose. Ruled sheets: 1px rule, 2px radius, no shadows; edge to edge on
  phones.
- Colour roles: green ink = recorded or positive, links, focus, current tab; ink = information; amber and red
  = action needed only. Blue is retired.
- Status is a word with a shape mark, never a filled pill.
- Accounting rules: a single ink rule above a sum line; a double rule below a grand total or a closing
  balance, only where the rows above really add up. The pot is the balance carried forward (double rule).
- A slim sticky header: brand, mode mark, "As of", a quiet Refresh button.
- The caveat is written into the labels ("Placed in orders") and appears once as a page footer
  (`#caveat` moves below `<main>`).
- Type: serif `"Iowan Old Style", "Sitka Text", Charter, Georgia, serif` for the headline figure and page
  titles only (Windows 11 gives Sitka Text or Georgia; Ubuntu runners fall back to DejaVu/Liberation, so CI
  screenshots are not visual truth). System sans for all UI text. `lining-nums tabular-nums` on every number.
  Scale: figure 36–48px serif 400 > page title 24px serif 400 > sheet title 16px sans 600 > labels 13px muted;
  body 16px.

Colour tokens (contrast recomputed by script, 2026-12-28: every text pair is at least 5.65:1 light and
6.98:1 dark; hairline rule vs surface 2.43:1 light, 2.10:1 dark):

| Token | Light | Dark |
|---|---|---|
| `--color-bg` | `#f6f4ef` | `#121613` |
| `--color-surface` | `#fcfbf8` | `#191e1a` |
| `--color-surface-sunk` | `#efece4` | `#0e110f` |
| `--color-text` | `#1c2420` | `#e9e6dd` |
| `--color-text-muted` | `#575e58` | `#a6aaa2` |
| `--color-rule` | `#a8a397` | `#4a524c` |
| `--color-rule-soft` | `#c9c4b8` | `#343b36` |
| `--color-accent` | `#1d5a45` | `#86c4a5` |
| `--color-on-accent` | `#fcfbf8` | `#121613` |
| `--color-warn-text` / `-bg` | `#7a4a00` / `#f5ead2` | `#e3b867` / `#33291a` |
| `--color-danger-text` / `-bg` | `#9a2a24` / `#f7e4df` | `#ee9c92` / `#3a201d` |

Removed: `--color-info-*`, `--color-accent-soft`, `--color-border*` (become `--color-rule*`), `--radius-lg`,
`--radius-pill`, shadows. The allocation chart becomes one bar per Holdings row with an ink target tick
taller than the bar.

### 3. "Last buy" and "This week's buy is placed", from existing fields only

Display-only, in render.js, plus a date helper `isoWeek(iso)` in format.js. Fields: `recent_buys[].date`,
`.symbol`, `.cents`, `.voided` (newest first, at most 10), `as_of`, `next_buy.blockers`, `next_buy.date`,
`next_buy.estimate_cents`, `last_run.*`, `alerts[]`.

- **Last buy:** D = `recent_buys[0].date`; the batch is every row dated D. Show the date, the count and sum of
  placed (non-voided) rows, and each voided row by symbol and amount ("back in the pot": `Ledger.buys()`
  excludes voided orders, so `pot_cents` gets that money back). Link to Ledger. If the list holds 10 rows and
  no older date, say "at least $X in the 10 listed orders". No rows: "No buys yet". Missing array: "Unknown".
  Ledger groups buys by date the same way (Placed, Voided, Net).
- **Positive status** "This week's buy is placed" (green circle) only when `next_buy.blockers` has
  `already_bought_this_week` **and** a placed row falls in the ISO week of `as_of`. Blocker alone: ink
  "Marked as bought this week; no order is listed". `already_bought_this_week` leaves "Held back by".
- **Last check** comes from `last_run.*`, separate from the last buy.
- **Voided alert** lists voided rows from `recent_buys`; if none, "An older order was voided; it is not in
  the 10 most recent buys." It never claims a link between an alert and a row.
- This adds one display-only integer-cents sum. A later schema minor could export `last_buy`.

### 4. Phone nav: one row

Four links in one row, never wrapping (`overflow-x: auto` only as a 200%-zoom safety net). Current tab is ink
with a 3px accent underline. The header is sticky; the status line collapses when empty.

### Copy

- Drop the "At a glance" heading; "As of" once in the header; drop "Snapshot made … ago" and "Age: Today".
- Overview's "values not available" note counts only Overview's own fields.
- Plain words: "Execution state" → "Order in progress"; "Committed" → "Placed"; "pts" → "points";
  "Shadow VTI" → "Same money in VTI"; "Ledger events" → "Entries recorded"; "Invested this month" → "Orders
  placed this month"; "Invested in total" → "Placed in orders, all time"; "Waiting to be invested" → "Pot,
  carried forward to the next buy".
- **Never "filled" (owner decision):** a broker fill state reads "Completed at the broker", "Partly completed
  at the broker", etc.
- Health field paths use a `FIELD_LABELS` map ("Other field" fallback); broker uses `BROKER_NAMES`.
- Modes are ink marks; only "Mode unknown" is amber.
- Caveat: "Totals are recorded round-ups and orders placed, not confirmed fills."
- Execution state on Overview only for in-flight or unknown states (amber). Null still reads "Not reported
  yet. This is not the same as idle" on Setup; nothing renders null as idle.
- "Copied" clears after 2s and on the next copy. Week jumps on Ledger are buttons that move focus, never `#`
  links.

### app.js exception (for the security reviewer)

Allowed: the 30s timer updates only the as-of text and rebuilds notices only when they change; after Retry,
focus moves to the new notice or status line; a non-OK or unparseable answer maps to `bad_response` (only a
network failure is `server_unreachable`); the throttled message reads "A refresh ran moments ago or is still
running" (the envelope has no busy flag); elapsed seconds on the Refresh button (not in a live region);
"Updated" clears after 10s. Not allowed: new requests, `innerHTML`, routing changes. **Keyboard shortcuts are
deferred** (owner decision).

## Rejected

Keep 6 tabs (two-row nav, overlapping pages); 5 tabs; one long page; wrapping nav; bottom tab bar; hamburger
menu; a bundled serif (new file type and request); pure white sheets; tinted info notices; adding `last_buy`
to the schema now; showing the positive status from the blocker alone; hiding execution state on Setup too.

## Tests

- Four nav items; each old hash resolves to its new route; hostile hashes give null.
- Null execution state on Setup says "Not reported yet" and "not the same as idle"; no page shows "Idle" for
  null; Overview shows the line for in-flight states and hostile values.
- Last buy: complete batch; 10-row "at least"; voided row named; blocker plus row gives the positive status;
  blocker without row gives the ink status; no rows gives "No buys yet". "Already bought this week" never
  appears under "Held back by".
- No "invested" or "filled" in screen text, anywhere.
- Each status mark has one shape and text; no `.chip` or `info` tone left in `web/`.
- Token lint passes; the request allowlist is unchanged.
- app.js: a timer tick keeps focus in a notice; a parse failure gives `bad_response`; "Updated" clears.
- Verifier on Edge, 127.0.0.1, `--fixture` only: one-row nav at 320px, no horizontal scroll, computed font on
  Windows 11, contrast by script.

## Consequences

`dashboard/DESIGN.md` is the visual source of truth; `design/MASTER.md` stays as a provenance record with a
pointer to it. ADR 0009's rules and tests stand; its content now sits on Setup.

## Not verified yet

Whether Edge resolves "Sitka Text" on Windows 11; whether Georgia honours `lining-nums`; that four labels fit
one row at 320px.
