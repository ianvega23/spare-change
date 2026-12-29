# Snapshot schema v1

The only contract between spare-change (which does every calculation) and the local dashboard
(which does none). Code: `spare/export/schema.py` (`validate`) and `spare/export/codes.py`
(enums). Golden files: `tests/fixtures/snapshots/`. Version: `schema_version` 1,
`schema_minor` 2 (minor 1 adds the optional `transactions` key, ADR 0007; minor 2 adds the optional
`target_rules` key, ADR 0008).

## Rules

- Money is **integer cents**. Percentages are **integer basis points** (`_bps`, 10000 = 100%).
  Floats, bools and numeric strings are rejected. Money fields are 0 to 10^12, except
  `pot_cents`, which may go negative once fix 3.5 (reversals) lands (the only signed field).
- Parsing is strict. Use `schema.loads(text)`, not `json.loads`: it rejects duplicate keys, `NaN`,
  `Infinity` and any integer above 2^53 (JavaScript cannot hold it exactly). `validate` also
  rejects such integers and any float, so a hand-built dict cannot slip them through.
- Dates `YYYY-MM-DD`. Timestamps UTC, to the second, `YYYY-MM-DDTHH:MM:SSZ`.
- Every key is always present, except two: `transactions` (minor 1) and `target_rules` (minor 2) are
  optional. A consumer treats each as absent when the producer's `schema_minor` is older; the validator
  rejects `transactions` when `schema_minor` is 0 and `target_rules` when it is below 2.
- **Null vs zero.** `0` means "the source exists and sums to zero". Anything unknown, missing or
  not yet built is `null`, and every null leaf has a code in `reasons["<dotted.path>"]`:
  `not_available_yet`, `no_data`, `not_applicable`, `unreadable`. A reason for a field that is not
  null, or a null without a reason, is invalid. Array fields use one path for every row
  (`holdings.target_bps`). Each path accepts only some reasons (`NULLABLE` in the schema).
- A missing `ledger.jsonl` is exporter error `state_empty` (exit 3), not an empty ledger. An empty
  ledger file is `ledger_events: 0` with real zeros.
- **No free text.** Messages, reasons, summaries, errors, transaction ids, order ids and account ids
  never appear. Merchant text appears at exactly one path, `transactions.weeks[].rows[].merchant`,
  after the sanitizer below; nowhere else. Strings are enums, dates, timestamps, 40-hex commits, an opaque
  hex `account_alias`, a version, or a ticker symbol (`^[A-Z][A-Z0-9.]{0,9}$`). The pattern is only
  a shape check: the exporter must also require every symbol to be in `config.load_universe()`
  (and, for holdings, in the ledger's own holdings). Any string that could reach a CSS class or a
  `data-*` attribute is an enum. `reasons` keys come from the fixed `NULLABLE` list. Validation
  errors name the field and rule, never the value.
- `account_alias` (`^[0-9a-f]{16,64}$`) must be a **keyed or salted** hash (for example
  HMAC-SHA256 with a secret that never leaves the private side), never a bare hash of an account
  id: account ids are guessable enough to be brute-forced from an unkeyed hash.
- Strict: an unknown key, a missing key, a wrong type or an out-of-enum string is an error. (The
  site is more lenient with a newer minor: it ignores extra keys. The exporter is not.)
- Unsupported major (`schema_version` not in `[1]`): `validate` returns a single "unsupported major
  version" error and checks nothing else. The golden `incompatible.json` is this case (version 2).
  It is deliberately not valid v1.
- Blockers are listed once each, in the canonical order of `codes.BLOCKERS`.
- Caveat for every screen until fixes 3.1 to 3.6 land: totals are recorded round-ups and
  committed orders, not verified fills.

## Fields

"Now" = available from today's state files. "After 3.x" = the key exists, is `null` with reason
`not_available_yet` until that money-path fix.

| Field | Type | Rule | Availability |
|---|---|---|---|
| schema_version | int | must be 1 | now |
| schema_minor | int | 0 to current minor (2) | now |
| generated_at | timestamp | | now |
| as_of | date | the day the numbers describe | now |
| producer | {name, version, commit} | name `spare-change`; version `x.y.z`; commit 40-hex or null | now |
| state_source | enum | git, directory, fixture | now |
| state_commit | 40-hex or null | required for git, null (`not_applicable`) otherwise | now |
| mode | enum or null | demo, dry_run, paper, live. `demo` iff state_source is fixture. Must not lie: `live` only when `jobs.live_unlocked` would be true (alpaca_env live, dry_run false, go_live.json `passed`); `dry_run` whenever config.dry_run is true (and also when live is requested but still locked); `paper` only for alpaca_env paper with dry_run false. Once `last_run.mode` exists (3.4) the exporter exports the weaker of config and last_run. Null (`unreadable`) iff config.valid is false | now |
| account_alias | hex string or null | keyed hash, 16 to 64 chars (see Rules) | after 3.3 |
| reasons | {path: code} | see rules | now |
| config.valid | bool | false = config.toml failed the loader | now |
| config.paused | bool | follows `State.paused()`: flags.json `paused`, and **unreadable or malformed flags count as paused** | now |
| config.alpaca_env | `paper` or `live` or null | | now |
| config.live_unlocked | bool or null | `jobs.live_unlocked(cfg, state)`: needs go_live.json `passed`; true requires alpaca_env live and dry_run false | now |
| config.enabled, dry_run | bool or null | null (`unreadable`) iff valid is false | now |
| config.multiplier | 1 to 3 or null | | now |
| config.buy_weekday | 0 (Monday) to 4 or null | | now |
| config.monthly_cap_cents | int >= 100 or null | | now |
| config.broker | `alpaca` or null | | now |
| config.bank | `plaid` or `teller` or null | config.toml still allows teller | now |
| ledger_events | int >= 0 | count of ledger lines | now |
| pot_cents | int | `Ledger.pot_cents()` | now |
| pot_basis | `committed` or `filled` | `committed` until 3.6 | now |
| roundups_week_cents | int >= 0 | round-ups whose txn date is in the ISO week of as_of | now |
| roundups_since_last_buy_cents | int >= 0 | round-ups appended after the last buy event (append order) | now |
| invested_month_cents | int >= 0 | `invested_in_month_cents(as_of[:7])` | now |
| month_room_cents | int or null | `max(0, monthly_cap_cents - invested_month_cents)`; null (`unreadable`) iff config invalid | now |
| invested_total_cents | int >= 0 | must equal the sum of holdings committed_cents | now |
| cash_cents, cash_as_of | int or null, timestamp or null | both null or both set; never 0 for unknown | after 3.4 |
| next_buy.date | date or null | next eligible buy day per `engine.is_buy_day`; null iff config invalid | now |
| next_buy.estimate_cents | int or null | `engine.buy_amount`; 0 requires exactly one of pot_below_minimum / cap_reached; null iff config invalid; never above pot or room | now |
| next_buy.blockers | enum list | paused, disabled, dry_run, no_targets, invalid_targets, pot_below_minimum, cap_reached, already_bought_this_week, config_invalid, cash_short. Each must be listed exactly when it applies (cash_short and already_bought_this_week are not cross-checked) | now (cash_short after 3.4) |
| targets.status | enum | none, valid, invalid | now |
| targets.items | [{symbol, weight_bps}] | empty unless valid; valid sums to exactly 10000 | now |
| holdings | [{symbol, committed_cents, committed_bps, target_bps, market_value_cents}] | symbols unique | committed now |
| holdings[].committed_bps | bps or null | null (`not_applicable`) iff invested_total_cents is 0 | now |
| holdings[].target_bps | bps or null | the symbol's weight when targets are valid, else null (`not_applicable`) | now |
| holdings[].market_value_cents | int or null | null unless valuation.populations_match is true | after 3.6 |
| valuation.day | date or null | day of valuation.json; null if absent | now |
| valuation.populations_match | bool or null | null until 3.6, and whenever day is null | after 3.6 |
| shadow.invested_cents | int | | now |
| shadow.value_cents | int or null | null (`no_data`) when nothing is invested or no VTI price; never 0 for that | now |
| shadow.comparison_enabled | bool | must be false until 3.7 | now (true after 3.7) |
| recent_buys | up to 10 rows, newest first | {date, symbol, cents >= 1, voided, fill_state} | now |
| recent_buys[].fill_state | enum or null | pending, filled, partial, canceled, rejected | after 3.6 |
| alerts | up to 5 rows, newest first | {at, code}; codes: relink, order_not_ours, order_dead_refunded, cash_short, guardrail_block, other | now |
| proposals.pending_count | int or null | pending and unexpired proposals; null (`no_data`) when proposals/ is absent | now |
| last_run.day, at, status, ok, age_days | date, timestamp, enum, bool, int (all nullable) | all null or all set | now |
| freshness.stale, stale_reason | bool, enum | none, never_run, run_old, run_failed, paused. stale is true exactly when the reason is not none; more than 3 days old (`STALE_RUN_DAYS`) must be stale | now |
| bank.status | enum or null | connected, relink_required, failed, unknown | after 3.4 |
| bank.last_sync_at, last_reconciliation_at | timestamp or null | | after 3.4 |
| bank.workflow_run_id | int or null | | after 3.4 |
| transactions | object, optional | minor 1. `{weeks, older_weeks_omitted}`; see "Transactions" below | now |
| target_rules | object, optional | minor 2. `{allowed, min_holdings, max_etf_bps, stocks_enabled}`; see "Target rules" below | now |
| execution_state | enum or null | idle, pending_submission, awaiting_reconciliation, partially_completed, outcome_unknown, completed. Null until 3.2; **never render null as idle** | after 3.2 |

## Target rules (minor 2, docs/adr/0008)

What a starting allocation must satisfy, so the Targets page can show the choices before anyone types.
Derived from the same `Universe` and config limits `guard.validate_targets` uses; the site never decides
with them, it only displays them. `spare targets check` is still the only judge.

- `allowed`: the allowlisted ETF symbols, sorted, unique, at most 50.
- `min_holdings`: int, 5 to 50. `max_etf_bps`: int, 1 to 3500 (the hard cap is 35%).
- `stocks_enabled`: bool (individual stocks are not listed in `allowed`).

Written only when `config.toml` is valid. With an invalid config the limits are unknown and the key is
absent.

## Transactions (minor 1, docs/adr/0007)

`transactions: {"weeks": [Week...], "older_weeks_omitted": bool}`. Always written by a minor-1 exporter
(an empty ledger gives `{"weeks": [], "older_weeks_omitted": false}`).

```
Week: {"week": "2026-W09", "start": "2026-02-23", "count": 5, "paid_cents": 45700 | null,
       "roundup_cents": 4300, "committed_cents": 2000, "rows_omitted": 0, "rows": [Row...]}
Row:  {"date": "2026-02-26", "merchant": "Corner Bakery Demo" | null, "paid_cents": 9000 | null,
       "roundup_cents": 1000, "status": "committed" | "waiting"}
```

- Weeks are the ISO week of the transaction date (the same rule as `roundups_week_cents`), `start` is its
  Monday, newest first, at most 8; `older_weeks_omitted` is true when more existed. Rows are sorted by
  date descending, then ledger append order. At most 100 rows per week and 400 in total. `count`,
  `paid_cents`, `roundup_cents` and `committed_cents` cover **all** the week's round-ups, before the cap;
  `rows_omitted` is how many are not listed. Weeks without a round-up are not listed.
- `roundup_cents` is the ledger `cents` (after the multiplier). `paid_cents` is the ledger `amount_cents`;
  null with reason `no_data` (path `transactions.rows.paid_cents`) when an older ledger has none. A week's
  `paid_cents` is null (`transactions.weeks.paid_cents`, `no_data`) when any of its round-ups has none.
  `merchant` is null (`transactions.rows.merchant`, `no_data`) when missing or empty after sanitizing.
- No transaction id and no id of any kind is exported. Rows have no key; the UI keys them by index.
- **Status is first-in-first-out coverage in ledger append order.** B is the sum of `notional_cents` of the
  non-voided buys (`Ledger.buys()`). Walk the round-ups in append order with a running sum: a round-up is
  `committed` when the running sum through it is above 0 and at most B, otherwise `waiting` (a round-up
  that straddles the boundary is waiting). A voided buy leaves B, so its money returns to waiting.
  `committed` means "in an order" (an order placed, not a confirmed fill), `waiting` means "waiting for
  the next buy". The UI must never say "invested" or "filled".
- **Merchant sanitizer** (`spare/export/merchant.py`): NFKD, delete control, bidi and format characters,
  drop non-ASCII, replace anything outside `[A-Za-z0-9 &'.,#*/+@()-]` with a space, collapse spaces,
  trim, cap at 40; an empty result is null. The schema re-checks `[A-Za-z0-9 &'.,#*/+@()-]{1,40}`. The
  UI renders it with `textContent` only: never in an attribute, a URL or a title.
- Validator contradictions: a week's `count` is its rows plus `rows_omitted`; `committed_cents` is at most
  `roundup_cents`; with no rows omitted, `committed_cents`, `roundup_cents` and `paid_cents` equal the sums
  over the rows (paid null exactly when a row's is null); with rows omitted they cannot fall below the
  rows listed. Not checked: row `paid_cents` against `roundup_cents`. A purchase under a dollar, or a
  multiplier above 1, makes a round-up larger than the amount paid, so that check would reject real data.
- Fixtures: `python -m spare fixtures --scenario transactions` has a part-committed, part-waiting week, a
  voided buy and a round-up with no `amount_cents`. Merchants in fixtures and goldens come only from
  `spare.export.fixtures.MERCHANTS` ("Corner Bakery Demo", "Example Fuel", "Sample Grocer", "Demo Books").

`last_run.status` enum: not_buy_day, bought, dry_run, no_targets, cash_short, invalid, paused,
config_invalid, error, disabled, pot_too_small, cap_reached, market_closed, other.

## Exporter notes (tasks D3 and D4)

- The exporter's read allowlist must include `go_live.json` (for `config.live_unlocked` and
  `mode`) alongside ledger, targets, config.toml, last_run, valuation, shadow, flags, proposals
  and decisions. It reads only the `passed` flag, never anything else from it.
- **Holdings**: export only symbols in the ledger's own holdings (`Ledger.holdings_cents()`) plus
  the approved target symbols. Never export `valuation.json` positions the owner holds outside
  Spare Change; market value stays null unless the populations are proven to match (after 3.6).
- **Exporter error codes** (stderr `{"error": "<code>"}`): exit 2 usage, 3 `state_empty` /
  `state_unreadable`, 4 remote mismatch, 5 self-validation failed, 6 `git_unavailable`, and a
  distinct `fetch_failed` (network or auth failure while fetching) so the site can say "could not
  reach GitHub" instead of "state is unreadable" or "git is missing".
- For D3/D4: resolve the ref to one SHA first; read blobs with `git cat-file`; reject symlink and
  submodule tree entries; cap sizes; validate the types of every ledger event before calling any
  `Ledger` method; check the remote host exactly; use hardened fetch flags.
- **Alert mapping is informational only.** Free-text matching must never drive `freshness`,
  `next_buy.blockers`, `mode` or any other decision. Those come from structured state only.
- **Alerts** come from `alert` ledger events, newest first, plus `reconciled` events with
  `void: true`. `kind == "relink"` is `relink`. Otherwise the message prefix decides:
  `unknown order in your account` is `order_not_ours`, `top up ` is `cash_short`,
  `buy blocked by guardrails` is `guardrail_block`, anything else is `other`. This matching is
  brittle (the messages are free text in `spare/core/invest.py`), so unknown text must map to
  `other`, never pass through. A voided buy is `order_dead_refunded`, and it is only a
  `reconciled` event, not an `alert` event.
- **Proposals**: `proposals/*.json` with `status == "pending"` and `expires_at` after `as_of`
  (`proposals.pending()` alone also returns expired ones that the bot has not marked yet).
  Only the count is exported, never the summary, reasons or targets.
- `recent_buys[].voided` is true when a `reconciled` event with `void` exists for the order.
  The order id itself is never exported.
- Symbols must be re-checked against the allowlist before export. The schema regex alone would
  accept a short merchant word in capitals.

## Private financial data: never publish

A real snapshot is the owner's private financial data. Never commit one, paste one in an issue,
show one in a screenshot, or use one as a public demo (the public demo uses fixtures only).

- `state_commit` fingerprints the private repository's state. Show it on the Health screen only,
  never in screenshots, docs or a public demo.
- `expected_remote` (the owner/repo the exporter insists on) must never appear in a snapshot, in
  `/api/snapshot`, or on the Health screen. It is exporter configuration, not data.
- `account_alias` is a keyed hash, but still treat it as private.

## Goldens

`healthy`, `empty` (ledger_events 0, never run), `stale` (last run 5 days old), `paused`,
`dry_run`, `relink` (an alert), `transactions` (the Transactions tab's cases), `incompatible` (schema_version 2, the unsupported-major case; fails
validation on purpose). All use mode `demo`, state_source `fixture`. Since minor 1 they are the exporter's
own output (`python -m spare snapshot --state-dir DIR --fixture --as-of DATE`), and
`dashboard/contract/*.json` are byte copies of them; `incompatible` stays hand-built.

## Running the exporter (D2 to D4)

- `python -m spare fixtures --out DIR --scenario healthy|empty|stale|paused|dry_run|relink|transactions` writes a
  synthetic state directory in the real formats. With `--fixture` the exporter labels it
  `state_source: fixture`, `mode: demo`, and `generated_at` is `<as_of>T15:00:00Z`, so the output is
  byte-for-byte the golden of the same name (as_of 2026-03-04, except `empty`: 2026-03-02).
- `python -m spare snapshot --state-dir DIR [--fixture] [--as-of DATE]` or
  `--state-ref REF --repo PATH [--expected-remote OWNER/REPO | env SPARE_EXPECTED_REMOTE] [--fetch]`.
  `--fetch` needs a ref like `origin/state`. `--schema` prints the contract (keys, enums, nullable paths).
  `--fetch` is the one write the exporter makes: it updates `refs/remotes/origin/<branch>` and fetched
  objects in the checkout's `.git`. It does not write `FETCH_HEAD`, check anything out, or touch the working
  tree, and it refuses (`fetch_failed`) when the checkout's own config has any key outside a short harmless
  list (a repo-local credential helper, proxy, askpass or URL rewrite, for example). The owner's global
  git config, including a credential manager, still applies.
- Read allowlist: `ledger.jsonl flags.json config.toml targets.json valuation.json last_run.json
  go_live.json shadow.jsonl` and `proposals/*.json`. `shadow.jsonl` is included because the shadow
  value needs VTI's price at each buy. Caps: ledger 32 MiB and 100,000 events, shadow 4 MiB, proposals
  64 KiB each (500 files), everything else 256 KiB.
- Errors: stderr is exactly `{"error": "<code>"}`. Exit 2 `usage`, 3 `state_empty` / `state_unreadable`,
  4 `remote_mismatch`, 5 `self_validation_failed`, 6 `git_unavailable` and `fetch_failed`.
  Any unexpected exception is `state_unreadable`; there is never a traceback.
- A ledger buy whose symbol is not in `config.load_universe()` makes the whole export
  `state_unreadable` (fail closed) rather than hiding money from `invested_total_cents`.
- `recent_buys` is the last 10 buy events (not only the last batch), same-day rows ordered by symbol.
  The goldens healthy, stale, paused and relink were extended from 5 to 10 rows for this reason: their
  invested totals need three weekly buys, so the ledger behind them holds 15 buy events.
- A pending proposal counts when `status` is `pending` and `expires_at` is after 00:00 UTC of `as_of`.
