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
.venv/Scripts/python manage.py create_owner <your-username>  # password + authenticator app code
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
