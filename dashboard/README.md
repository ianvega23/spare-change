# Spare Change dashboard

A local dashboard for Spare Change, in the `dashboard/` folder of this repo. It runs on
your own computer, listens on `127.0.0.1` only, and shows a read-only snapshot of your state. It never
holds bank or broker keys and never places orders.

Python 3.11+ and git on your PATH. No packages to install.

## Set up

1. Use your own **private** copy of this repo (see the main README). This folder is already inside it.
2. In this folder (`dashboard/`), copy the example config and edit it:
   - Windows: `copy site.example.toml site.toml`
   - Linux: `cp site.example.toml site.toml`

   The default `spare_path = ".."` already points at the repo root. Set `expected_remote` to your own private `owner/repo`.
3. Check the setup, then start it:

       python -m spare_site doctor
       python -m spare_site

4. Open <http://127.0.0.1:8765/>.

`SPARE_REPO=<path>` overrides `spare_path`.

## Preview with sample data

No setup needed. This serves one of the golden snapshots in `contract/` through the real bridge and server
(only the exporter is replaced), so no state, network or keys are involved:

    python -m spare_site --fixture healthy
    # then open http://127.0.0.1:8765/  (add --port 8790 to use another port)

Fixtures: `healthy`, `empty`, `stale`, `paused`, `dry_run`, `relink`, `transactions`, `incompatible`. To see an error screen add
`--simulate-error CODE` (`state_empty`, `fetch_failed`, `state_unreadable`, `remote_mismatch`, `export_invalid`,
`git_unavailable`, `usage`, `crash`); add `--after-first` to load once, then fail on Refresh (shows the stale banner).

The screens are Overview `#/`, Holdings `#/holdings`, Activity `#/activity` and Health `#/health`.
The snapshot's `account_alias` is used in memory to notice an account change and is removed before anything is
sent to the browser; Health shows "Account link: Not reported yet". `mode` must be one of demo, dry_run, paper, live.

## Security notes

- `spare_path` (and `SPARE_REPO`) is a folder whose code this site runs. Point it only at a copy you trust; the
  resolved path is printed at startup. It must contain `spare/__init__.py` and `.git`.
- The exporter uses your existing git credentials. Prefer a fine-grained read-only token or a deploy key
  (`contents:read` on the one private repository). Environment scrubbing removes secret variables, not your
  git credentials.
- Any process on this PC, including other Windows users, can read `http://127.0.0.1:<port>/api/snapshot`. The Host
  and Origin checks only stop web pages in browsers. Accepted for a read-only v1; to be revisited before any control
  (run now, pause, approve) is added.
- If the port is busy the site stops with an error; it never picks another port.

## How it works

The server runs `python -m spare snapshot ...` in your spare-change copy, checks the result against
the schema major it supports, and serves it at `/api/snapshot`. All calculations stay in spare-change.
If a refresh fails you see a fixed message and the last good snapshot marked stale. Details in
`docs/adr/`.

## Tests

    python -m unittest discover -s tests

The browser-side helper tests (formatting and rendering, with a fake DOM) run under Node if it is installed and
are skipped otherwise. Nothing is installed for them.

Totals shown are recorded round-ups and committed orders, not verified fills.
