# ADR 0012: A hosted, single-user app on Oracle Cloud

**Status:** proposed (owner decisions, 2026-12-29). Supersedes the GitHub Actions and `state`-branch runtime
(docs/design.md, ADR 0006) and the site rules "never holds keys, never places orders" for this deployment.

## Context

The owner wants Spare Change to run as a website, independent of GitHub, that they open, sign in to and
use. Owner decisions:

- **One user, the owner, on their own live Alpaca account.** No tester, no other users, not published.
- **No AI allocation.** The owner sets targets with the Targets form. The brain and Telegram bot are not part
  of this app.
- **Alpaca Connect (OAuth)**, not pasted API keys.
- **Plaid Trial plan** (free, production, up to 10 bank links, Transactions included).
- **Cloudflare** in front (Access and a tunnel), and **Oracle Cloud Always Free** as the host.

Plaid reads card purchases to work out round-ups. It does not move money. The owner funds Alpaca
themselves (for example a recurring deposit in Alpaca); the app buys with cash already there.

## Decision

### Shape

One small Python app on one Oracle Always Free Ampere A1 VM (Ubuntu LTS):

| Part | What |
|---|---|
| `server/` | Web app: sign-in, Connect Alpaca, Link bank, Targets, dashboard pages, Pause |
| `spare/core` | Unchanged money path (ledger, engine, guard), plus one change: the Alpaca adapter accepts an OAuth bearer token as well as keys |
| Database | SQLite file on the VM (one user; WAL mode). Holds the ledger, targets, settings, encrypted tokens, order log |
| Jobs | systemd timers: daily round-up sync from Plaid, the weekly buy, a nightly encrypted backup |
| Edge | `cloudflared` tunnel (no open inbound ports on the VM) and Cloudflare Access |

**Stack:** Python 3.12 and Django (built-in sessions, CSRF protection, password hashing, admin, migrations)
with SQLite. Extra packages are kept to: Django, `cryptography` (token encryption and Access JWT check),
`gunicorn`. Plaid and Alpaca calls keep using the existing standard-library adapters. The dashboard keeps the
ADR 0011 design; its pages are served by the app and read the app's own data through the same snapshot
builder (`spare/export/build.py`), so the money numbers are computed exactly as today.

### Who can get in (three locks)

> Amended by ADR 0013: the third lock (app password + TOTP) and the TOTP prompts are gone; the verified
> Cloudflare Access identity is the sign-in.

1. **Cloudflare Access** allows exactly the owner's email (one-time code or Google sign-in). Nobody else
   reaches the VM at all.
2. **The app checks the Access token** (`Cf-Access-Jwt-Assertion`, verified against the team's public keys,
   audience and email pinned in config) on every request, so a request that skipped Cloudflare is refused.
3. **The app's own sign-in:** one owner account, a long password plus a TOTP code, a session that expires.

Admin is on a non-default path and also behind all three locks.

### Alpaca Connect

- The owner registers one OAuth app in the Alpaca dashboard (Connect / OAuth Apps). Its redirect URI is
  `https://<domain>/connect/alpaca/callback`. The developer's own live account can connect without Alpaca
  approval.
- **Connect:** redirect to `https://app.alpaca.markets/oauth/authorize` with `response_type=code`,
  `client_id`, `redirect_uri`, `scope=trading`, `env=live` and a random single-use `state` tied to the
  session. **Callback:** check `state`, then POST server-side to `https://api.alpaca.markets/oauth/token`
  (the client secret never leaves the server). Store the access token encrypted.
- Orders go to `https://api.alpaca.markets/v2` with `Authorization: Bearer <token>`. If Alpaca answers 401
  or 403, the token is marked disconnected, no order is placed, and the owner is told to reconnect.
- **Disconnect** deletes the token; the owner can also revoke the app in Alpaca.

### Plaid

- Plaid Link runs in the browser; the server creates the `link_token` and exchanges the `public_token` for an
  `access_token`, stored encrypted. Products: Transactions only. One bank link (Trial items are never freed
  by removal, so relinking is avoided).
- A daily job calls `/transactions/sync` and records round-ups into the ledger with the existing rules.

### Weekly buy (unchanged rules)

`spare/core` decides everything, as today: the buy day, the amount (pot, monthly cap), the split by
targets, `guard.validate_targets`, `validate_buy`, `validate_order_plan`, `check_tradable`, buys only,
fractional notional orders with a deterministic `client_order_id`, never a retried submit, reconciliation
by `client_order_id` afterwards.

### Real-money safeguards

- **Dry run first.** Live orders stay off until the owner switches them on in Setup, after at least two dry
  runs whose proposed orders they have seen. The switch asks for the TOTP code.
- **Monthly cap** (default $200), the minimum order, ETFs from the allowlist only, at least 5 holdings, at
  most 35% each: the existing guard limits, never loosened.
- **Pause** on every page stops the next buy.
- **Order log:** every planned, sent and reconciled order, and every Connect or Disconnect, is recorded.
- **Email** after every buy run and on any failure.
- **Funding:** keep only what is meant to be invested in Alpaca.

### Secrets

- On the VM, in one root-owned environment file read by systemd: Django secret key, the token-encryption
  key, Alpaca client ID and secret, Plaid client ID and secret, Access team and audience. Never in git.
- Bank and broker tokens are encrypted at rest (AES-GCM via `cryptography`), keyed from that file.
- Backups are encrypted before they leave the VM.

### Server hardening

- Ubuntu with automatic security updates; SSH by key only, from the owner's IP or through the Cloudflare
  tunnel; no inbound ports open in Oracle's security list except what SSH needs; the app runs as a non-root
  user.
- Oracle may reclaim Always Free VMs that look idle; the always-on app and daily jobs keep it in use. The
  backup lets the app be rebuilt on a new VM.

## Phases (one PR each, owner merges each before the next)

1. **This ADR**, and the CLAUDE.md and docs updates that describe the new runtime.
2. **App skeleton:** `server/` Django project, SQLite, owner sign-in with TOTP, the Access JWT check, the
   encrypted token store, a health page. Runs locally.
3. **Alpaca Connect:** connect, callback, disconnect; the bearer-token mode in the Alpaca adapter; a
   read-only account page (status, cash, positions).
4. **Plaid:** Link, token exchange, daily `/transactions/sync` into the ledger.
5. **Weekly buy job:** the existing engine and guard on the app's data; dry run by default; Pause; order log;
   email.
6. **Dashboard pages** served by the app (ADR 0011 design) and the Targets form saving to the database.
7. **Oracle deployment:** VM, `cloudflared`, Access policy, systemd services and timers, backups, a runbook.
   Then the dry-run weeks, then the owner switches on live.

## What the owner sets up (cannot be done for them)

- An Oracle Cloud account (Always Free, a card is needed to sign up; pick a home region with Ampere A1 capacity).
- A Cloudflare account and a domain on it; Zero Trust (free) for Access and the tunnel.
- The Alpaca OAuth app (needs the final domain for the redirect URI).
- A Plaid account on the Trial plan.
- TOTP on their phone, and two-factor sign-in on Oracle, Cloudflare, Alpaca and Plaid.

## Unchanged

`spare/core` money rules and tests, integer cents, the guard's hard limits, the never "invested" or "filled"
wording, Unknown never shown as zero, the ADR 0011 look.

## Amendments while building

- **Phase 4: the money records stay in the state-folder format.** Instead of moving the ledger into SQLite, the
  app keeps a folder (`SPARE_STATE_DIR`, outside the code checkout) in exactly the format `spare/core` already
  reads and writes: `ledger.jsonl`, `targets.json`, `config.toml` and the rest. The existing round-up, buy,
  reconcile and snapshot code then runs on it unchanged, and the dashboard's numbers come from the same snapshot
  builder. SQLite holds only the app's own records: the owner account, encrypted tokens and the audit log.
  Backups cover both.
- **Phase 4: Plaid on the bank page.** Plaid Link must load Plaid's script from `cdn.plaid.com` (Plaid does not
  allow self-hosting it), so the bank page alone gets `script-src` and `frame-src` for that host. Every other page
  keeps the strict policy. Unlink calls Plaid's `/item/remove`, which revokes the bank token. Trial slots are not
  given back either way, so revoking costs nothing. **Accepted risk:** that script runs with the bank page's full
  powers (Plaid offers no integrity hash). A compromised `cdn.plaid.com` could read the account and bank pages and
  press their buttons, but no page can place an order, `connect-src 'self'` blocks easy exfiltration, and the
  script is allowed on that one page only, by its exact URL. The bank page also sends
  `Cross-Origin-Opener-Policy: same-origin-allow-popups`, because many banks log in through a popup.
- **Phase 4: one writer at a time.** Sync now, the daily sync and the weekly buy take a lock on the state folder
  (a thread lock plus an OS file lock), so two of them can never record the same purchase twice.
- **Phase 5: the live switch is the app's, not config.toml's.** The buy job always runs with
  `dry_run = not switch.live` and the connected account's environment, whatever `config.toml` says. In a dry run the
  broker handed to `spare.core.invest.run` is wrapped so it cannot place an order at all. Only `web/buy.py` builds an
  ordering Alpaca client (a test pins this). Real orders also need: a production (real) Plaid link, dry runs with a
  plan on at least two different days since Alpaca was connected, and a switch approved (fresh TOTP, same lockout as
  sign-in) after the current Alpaca and bank connections were made. Any connect, disconnect or unlink turns the
  switch off. The live decision is read once, inside the state lock.
- **Phase 6: the dashboard in the app.** `/` serves `dashboard/web` with `<meta name="spare-hosted">`; in hosted
  mode Setup links to the app's pages, and links may go only to a fixed list of them (`dom.js`). `/api/snapshot`
  builds the snapshot from the state folder, with `dry_run` and `alpaca_env` taken from the live switch and the
  Alpaca connection, in memory. `/api/refresh` and `/api/targets/check` require the exact Origin, the
  `X-Spare-Site` marker and a JSON body, like the local dashboard. Targets are saved by the `/targets/` page with
  a fresh authenticator code (same lockout as sign-in), checked by `targets_cli.check`, under the state lock.
  Whether real orders are on is decided by audit-event order (the approval must come after the newest Alpaca or
  bank connection), not by clock readings, which can tie.
- **Phase 7: deployment files in `deploy/`.** `install.sh` (Ubuntu 24.04 on Ampere A1; ufw allows only SSH;
  automatic security updates; a `spare` system user; code owned by root and read-only to the service; hashed
  installs), sandboxed systemd units (gunicorn on 127.0.0.1:8000 only; `ProtectSystem=strict` with write access to
  the state, database and backup folders only), timers (sync daily 13:00 UTC, buy on weekdays 15:30 UTC without
  catch-up, backup 04:00 UTC), and `manage.py backup` / `restore_backup`: AES-GCM encrypted archives of a
  consistent database copy and the state folder under a separate backup key, newest 30 kept, restored only into a
  new folder. `deploy/README.md` is the runbook.
- **Open owner decision:** the CLI's go-live gate (`go_live.json`, the two-week paper run of phase 9) is not used
  by the hosted app; its dry runs on the live account take that role. The owner can choose to connect a paper
  account first and run it for two weeks before connecting the live one.
- **Phase 3: Alpaca access stays read-only until phase 5** (`ReadOnlyAlpaca`); the HTTP transport never follows
  redirects.

## Rejected

- **GitHub Actions and the `state` branch:** the owner wants the app independent of GitHub.
- **The owner's PC:** a missed buy day when it is asleep.
- **Pasted Alpaca keys:** the owner chose Connect; tokens can be revoked in Alpaca without rotating keys.
- **Postgres or a managed database:** one user does not need it; SQLite plus encrypted backups is simpler.
- **A JavaScript framework:** the existing plain ES-module front end and strict CSP stay.
- **Multi-user:** live trading for anyone else needs Alpaca approval and raises adviser questions.

## Risks

- **A compromised VM can trade the account.** Mitigated by the three locks, no open ports, encrypted tokens,
  the guard limits, the monthly cap, Pause, and keeping little cash in Alpaca.
- **Plaid or Alpaca change their APIs or terms:** the adapters are small and tested; failures stop the buy,
  never guess.
- **Oracle capacity or reclamation:** backups and the runbook allow a rebuild.
