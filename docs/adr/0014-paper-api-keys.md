# ADR 0014: a paper account can connect with its own API keys

Status: accepted, 2026-12-30. Owner's decision. Amends ADR 0012 "Alpaca Connect".

## Context

ADR 0012 chose Alpaca Connect (OAuth) over API keys and assumed the owner's account could connect without Alpaca's
approval. In practice `/oauth/authorize` answers "unknown client" for the submitted, unpublished app. It gives the
same answer with `env=live` and for a made-up client id, so changing the account type does not help. That blocks the
dry runs, which need an Alpaca connection.

## Decision

- When the server is set to `SPARE_ALPACA_ENV=paper`, the Alpaca page also offers a form for the paper account's
  own key and secret. Connect stays, and is still the only way to connect a live account.
- The keys are tried on `paper-api.alpaca.markets` first. Only accepted keys are stored, encrypted, in the same
  token store as before. They are never shown again, logged, or put in the session or an audit event.
- **Never live.** A server set to live refuses the form, and stored keys not marked paper do not count as a connection.
- Nothing else changes: dry run by default, the real-orders switch still needs a live connection, and the guard and
  `spare/core` are untouched.

## Consequences

- API keys do not expire on their own and carry the account's full API access. For a paper account that is play money.
- Disconnecting deletes the keys here; the owner deletes them in Alpaca to cut them off completely.
- Moving to a live account needs a working Connect app. The new connection restarts the dry-run count.
