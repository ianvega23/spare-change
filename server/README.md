# Spare Change: the hosted app

One owner, one Oracle Cloud VM, Cloudflare in front (docs/adr/0012). This folder is the web app; the money
rules stay in `spare/core`.

## Run it on this PC (development)

```bash
cd server
python -m venv .venv
.venv/Scripts/python -m pip install --require-hashes --only-binary :all: -r requirements.txt   # Linux: .venv/bin/python
export SPARE_DEV=1                                           # PowerShell: $env:SPARE_DEV="1"
.venv/Scripts/python manage.py migrate
.venv/Scripts/python manage.py create_owner <your-username>  # dev only: password + authenticator code (hosted uses Google via Cloudflare, ADR 0013)
.venv/Scripts/python manage.py runserver 127.0.0.1:8000
```

`SPARE_DEV=1` uses a throwaway secret key and token key and skips the Cloudflare Access check. Never set it on
the server.

## Tests

```bash
SPARE_DEV=1 .venv/Scripts/python manage.py test web
```

## On the server (phase 7)

Every setting comes from the environment: `SPARE_SECRET_KEY`, `SPARE_TOKEN_KEY` (make one with
`python -c "from web.crypto import new_key; print(new_key())"` inside `manage.py shell`), `SPARE_ALLOWED_HOSTS`,
`SPARE_DB_PATH` (outside the code folder), `SPARE_ACCESS_TEAM_DOMAIN`, `SPARE_ACCESS_AUD`, `SPARE_ACCESS_EMAIL`. The app refuses to start
without them.

## Alpaca Connect (phase 3)

Paper account only: with `SPARE_ALPACA_ENV=paper`, `/account/` also takes the paper account's own API keys, so you can
practise before Alpaca turns on your Connect app (`docs/adr/0014-paper-api-keys.md`).

Register one OAuth app in the Alpaca dashboard (Connect / OAuth Apps) with the return address
`https://<your-domain>/connect/alpaca/callback`. Then set `SPARE_ALPACA_CLIENT_ID`, `SPARE_ALPACA_CLIENT_SECRET`,
`SPARE_ALPACA_REDIRECT_URI` (that same address) and `SPARE_ALPACA_ENV` (on the server it defaults to `live`, your real account, unlike the rest of the repo
which defaults to paper; dev defaults to `paper`). Until phase 5 the app can only read the account. Without them the Alpaca page says Connect is not set up. The page at `/account/` reads the account and
positions; it never places orders. Disconnect removes the token here; also remove the app under Connected apps in
Alpaca to cut it off there.

## Plaid (phase 4)

Set `SPARE_PLAID_CLIENT_ID`, `SPARE_PLAID_SECRET` and `SPARE_PLAID_ENV` (`production` on the server for the Trial
plan's real banks; dev defaults to `sandbox`, Plaid's test bank: user `user_good`, password `pass_good`). The bank
page at `/bank/` opens Plaid Link; Sync now (or `python manage.py sync_bank`, which the daily timer runs) records
new posted purchases as round-ups in `SPARE_STATE_DIR`. Unlink revokes the token at Plaid.

## Weekly buy (phase 5)

`/buy/` shows whether orders are live or a dry run, with Run now, Pause and the real-orders switch.
`python manage.py run_buy` (the weekday timer) collects round-ups and, on your buy day, splits the pot by your
targets with `spare.core.invest.run`: the monthly cap, every guardrail, deterministic order ids, no retried orders.
With a paper connection it places practice orders in the paper account, kept in their own ledger (ADR 0015).
With a live connection it is a dry run (nothing placed) until you turn on real orders, which needs a live Alpaca connection, a linked
bank, valid targets, at least two dry runs that showed a plan, and typing "turn on real orders" (ADR 0013).
Optional email: `SPARE_SMTP_HOST`, `SPARE_SMTP_PORT`, `SPARE_SMTP_USER`, `SPARE_SMTP_PASSWORD`, `SPARE_SMTP_FROM`,
`SPARE_SMTP_TO`.

## Dashboard and targets (phase 6)

After sign-in, `/` is the dashboard from `dashboard/web` in hosted mode. Its numbers come from `/api/snapshot`, built
from `SPARE_STATE_DIR` by the same snapshot builder as the local dashboard; the mode shown follows the app's
real-orders switch. Setup links to the app's pages: Alpaca, Bank, Targets, Weekly buy and Activity. Targets are
saved on `/targets/` and checked by the guardrails before they are written.

