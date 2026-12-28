# ADR 0006: A read-only snapshot is the only thing a dashboard may read

**Status:** accepted

## Context

A local website (kept in a separate private repository) should show the pot, holdings and recent buys.
It must never hold bank or broker keys, place orders, or re-implement the money maths. The numbers
live in the `state` branch (ledger, flags, targets and so on), and some of those files can be written by
the `brain` and `bot` jobs, so they are untrusted input.

## Decision

- `python -m spare snapshot` reads a fixed allowlist of state files and prints one JSON document,
  "snapshot schema v1" (`docs/snapshot-v1.md`). It is the only interface the dashboard uses.
- The code is in `spare/export/`. It uses the Python standard library and `spare.core` only, never
  `spare.brain` or `spare.bot`, and `spare/core` is not changed.
- Every ledger event is type-checked before any `Ledger` method runs. The output is re-parsed and
  validated against the schema before it is printed. Anything wrong fails closed with a fixed error
  code (`{"error": code}` on stderr, exit 2 to 6) and no traceback.
- Only enums, dates, ticker symbols (which must be in the allowlist) and integer cents leave the
  exporter. Merchant text, transaction ids, order ids, account ids and free-text messages never do.
- State is read from a directory, or from a git ref resolved to one commit, with `git cat-file` and no
  checkout. Symlinks, submodules, oversized files and anything outside the allowlist are refused. The
  remote must be exactly `github.com/<expected owner>/<repo>`. `--fetch` refuses if the checkout's local
  git config contains settings that can run a program or reroute credentials.
- Money is integer cents and percentages are integer basis points. A value that is unavailable is
  `null` with a reason code. It is never shown as zero.

## Consequences

- The dashboard can change without touching the money path, and the exporter cannot move money.
- Adding a required field is a major version bump of the schema; an optional field is a minor bump.
- Real accounting caveats stay visible: until order intents and fill accounting land (docs/PLAN.md
  fixes 3.2 to 3.6), totals are recorded round-ups and committed orders, not verified fills.
- `account_alias`, cash and bank status are `null` ("not available yet") until those fixes exist.
