# ADR 0013: Google (through Cloudflare Access) is the only sign-in

Status: accepted, 2026-12-30. Owner's decision. Amends ADR 0012 "Who can get in (three locks)".

## Context

ADR 0012 put three locks in front of the hosted app:
1. Cloudflare Access, letting in only the owner's email.
2. The app verifying the Access JWT on every request.
3. A separate app account with a password and a TOTP code.

TOTP codes were also required to turn on real orders and to save targets.

When the app went live the owner signed in through Cloudflare with Google, then hit a second form asking for a
username, password and authenticator code they had never set up. They asked for Google sign-in only, with no
authenticator code anywhere.

## Decision

- **Sign-in is the verified Access identity.** `CloudflareAccessMiddleware` already rejects any request without a
  valid RS256 Access JWT for `SPARE_ACCESS_EMAIL` (lock 2 is unchanged). When the token verifies, the new
  `AccessLoginMiddleware` signs that person in as the single owner account. The account is created on the first
  visit, with an unusable password. An existing account is reused.
- **No authenticator code anywhere.**
  - Saving targets needs no code. The guardrail check before writing is unchanged.
  - Turning on real orders needs the owner to type "turn on real orders". This stops a stray click, not an
    attacker.
  - Every other condition stays:
    - dry runs that showed a plan on at least two different days;
    - a live Alpaca connection and a production bank;
    - valid targets;
    - the switch turns itself off on any reconnect.
- **Sign out** ends the app session, then sends the browser to `/cdn-cgi/access/logout` to end the Cloudflare session
  too.
- **The owner's PC in dev mode** (`SPARE_DEV=1`, no Access) keeps the old password-and-code form and the
  `create_owner` command. Nothing else uses them.

## Consequences

- One factor now guards the app: the owner's Google account (via Cloudflare). Anyone who controls that Google
  account can open the app, change targets, and turn on real orders after typing the phrase. **The owner should
  keep 2-step verification on for that Google account.**
- What still limits damage, unchanged:
  - the guardrail caps in `spare/core/guard.py`;
  - weekly buys only, and the app never withdraws or moves money out;
  - dry runs on two days before live;
  - the switch resets on any reconnect;
  - no open inbound ports on the server;
  - the Alpaca and Plaid tokens stay encrypted.
- The `OwnerSecurity` model and `web/totp.py` remain for dev mode.
- Setting the owner account inactive refuses every request (403): a server-side kill switch besides Cloudflare
  Access and Pause.
