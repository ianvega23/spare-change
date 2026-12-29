# ADR 0009: The Connect tab

**Status:** accepted (owner decision, 2026-12-28)

## Context

The owner wants to link Plaid and Alpaca and start using the program from the dashboard. Keys must never
pass through the dashboard (CLAUDE.md), and Alpaca has no safe "log in" flow for a local app: its OAuth
would give the site power to trade.

## Decision

- The tab is read-only text driven only by snapshot fields. It starts no process.
- Status rows show evidence, not claims:
  - Bank: `config.bank` (Plaid); round-ups recorded, from `ledger_events` and `transactions`, with the date
    of the most recent row; a `relink` alert code shows "Relink needed"; `bank.status` is null today, so
    it says "Link status isn't reported yet."
  - Broker: `config.broker`, `config.alpaca_env`, `mode`, `config.dry_run`, and whether `recent_buys`
    holds a buy.
  - Run: `last_run.*` and `freshness.stale_reason`.
  - Targets: `targets.status` and `next_buy.blockers`.
- The snapshot cannot show whether GitHub secrets exist, and the site never calls GitHub. The tab says so
  and offers `gh secret list --env money` as a copy-ready command (names only, never values).
- Steps, with copy buttons (static text in `copy.js`, no snapshot text):
  1. Open a terminal in your copy of the repository (`gh auth login` if needed).
  2. `python -m spare enroll`: Plaid Link opens in your browser on this computer; the token is saved to
     `plaid/token.txt` on this PC; this website never sees it.
  3. `python -m spare setup`: type each key into the terminal (input hidden); it goes straight to GitHub
     secrets. Never paste keys into this website.
  4. `gh secret list --env money`: you should see names such as `PLAID_ACCESS_TOKEN`, never values.
  5. Click Refresh here; status rows update after the next run.
- A boxed notice: "This site cannot link accounts, store keys, or place orders."
- No launcher. Spawning `enroll` or `setup` from a local web server would put the site on the secret
  path and open the CSRF, any-local-process and process-spawning risks that the dashboard's ADR 0002
  accepts only for read-only calls.

## Tests

No form input, no `type=password` and no text field anywhere in `web/` (a grep test); the tab makes no
request except `GET /api/snapshot`; every row renders for a snapshot with null `bank.status`; copy strings
contain no secret-looking placeholders. The exact secret names and the `gh secret list` output must be
confirmed against `spare/setup.py` by the verifier.
