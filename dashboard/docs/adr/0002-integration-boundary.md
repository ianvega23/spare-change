# ADR-0002: Integration boundary

Status: proposed by site-architect, implemented in W1.

## Decision

- The site never imports `spare`, never reads state files, ledger or config, and copies no calculation.
  Code review rejects any money maths in `dashboard/`.
- Mechanism: subprocess, fixed argv, `shell=False`:
  `[python, "-m", "spare", "snapshot", "--repo", <spare_path>, "--state-ref", "origin/state", "--as-of", <today>, "--fetch"]`,
  cwd = `<spare_path>`, environment scrubbed to PATH, SYSTEMROOT, HOME and USERPROFILE (no PLAID_*, APCA_*,
  ANTHROPIC_*), 30 s timeout, 1 MB stdout cap, JSON on stdout only.
- Config: `site.toml` (git-ignored, from `site.example.toml`): `spare_path` (default `..`), `python`, `state_ref`
  (default `origin/state`), `expected_remote` (owner/repo), `port` (default 8765). `SPARE_REPO` overrides the
  path. Never taken from an HTTP request.
- Versioning: the snapshot has `schema_version` (int major), `schema_minor` and `producer.version/commit`. The site
  supports majors `[1]`. `contract/COMPAT.json` records the tested spare-change commit; `python -m spare_site
  doctor` compares. spare-change tags the commit that introduces v1 as `snapshot-v1`.
- Differences: unsupported major gives a full-page "Incompatible versions" screen and nothing else. Same major
  with extra keys: ignore extras. Missing required key or wrong type: hard error `schema_invalid`. A new required
  field is a major bump; an optional field is a minor bump.
- Failures: the exporter prints `{"error": "<code>"}` on stderr; exit 0 ok, 2 usage, 3 state unreadable,
  4 remote mismatch, 5 self-validation failed, 6 git unavailable. The site maps codes to fixed messages, never
  shows raw stderr, and keeps the last good snapshot marked stale with its age.
- Cost: about 300 ms per call plus the git fetch; the site caches 60 s. The exporter uses the owner's existing
  git credentials. CI tests against golden files in `contract/` and a stub exporter (no token in CI);
  `verifier` runs the real integration locally.

## Implementation notes (W1, hardened after security review S1)

Deviations from the decision text above:
- `--repo` is passed as one token, `--repo=<path>`, so a path can never be read as another option.
- `expected_remote` is not in the fixed argv; the site only records it for `doctor`, and it is never put in
  `/api/snapshot`. A snapshot containing a key named `expected_remote` is rejected as `schema_invalid`.
- CSP is the full list: `default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self';
  connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; object-src 'none'`, plus
  `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
  `Cross-Origin-Resource-Policy` and `Cross-Origin-Opener-Policy: same-origin`, `Cache-Control: no-store`.
  No inline script, style or `style=` attribute can work. No `Access-Control-*` headers are ever sent.
- `/api/snapshot` always answers 200 with an envelope (`ok`, `stale`, `snapshot`, `fetched_at`, `age_seconds`,
  `identity_changed`, `throttled`, `error`); failures are in `error`, not the HTTP status.

Startup checks (`bridge.prepare`):
- `spare_path` is resolved to its real path, must not start with `-`, and must contain `spare/__init__.py` and `.git`.
- `state_ref` must match `^[A-Za-z0-9._/-]{1,100}$`, with no leading `-` and no `..`.
- `python` and `git` are resolved to absolute paths with `shutil.which` and refused if they sit inside `spare_path`
  or the site folder. `NoDefaultCurrentDirectoryInExePath=1` is set. PATH given to the child drops relative entries
  and entries inside those folders.
- `spare_path` (and `SPARE_REPO`) is code-execution trust: the exporter is Python from that folder. The resolved
  path is printed loudly at startup.
- If the port is busy the server exits with a clear message. It binds exclusively (no address reuse, and
  `SO_EXCLUSIVEADDRUSE` on Windows) and never falls back to another port.

Running the exporter:
- Fixed argv, `shell=False`, `stdin=DEVNULL`, own process group (Windows `CREATE_NEW_PROCESS_GROUP|CREATE_NO_WINDOW`,
  POSIX new session). On timeout or oversize output the whole process tree is killed (`taskkill /T /F`, or `killpg`).
- stdout is read incrementally and the process is killed past 1 MB; stderr has its own 4 KB reader. Only exactly
  `{"error": <code>}` with a code from a fixed set is accepted from stderr, otherwise `bridge_error`.
- A non-zero exit is an error even if a snapshot was printed. Exit 0 with invalid JSON is `schema_invalid`.
  JSON is parsed strictly: NaN/Infinity, duplicate keys, floats and integers above 2**53 are rejected.
- Environment: copied only `PATH` (sanitised), `SYSTEMROOT`, `SYSTEMDRIVE`, `APPDATA`, `LOCALAPPDATA`, `PATHEXT`,
  `USERPROFILE`, `HOMEDRIVE`, `HOMEPATH`; `HOME` is set to `USERPROFILE`; `TEMP`/`TMP`/`TMPDIR` point at a private
  temp folder outside the checkout. Set always: `PYTHONNOUSERSITE=1`, `PYTHONDONTWRITEBYTECODE=1`, `PYTHONUTF8=1`,
  `GIT_TERMINAL_PROMPT=0`, `GCM_INTERACTIVE=never`. Never `PYTHONPATH`.

**What env scrubbing does and does not do.** It removes secret environment variables (`PLAID_*`, `APCA_*`,
`ANTHROPIC_*`, tokens). It does not remove the owner's git credentials: the exporter's `git fetch` reads them from
`HOME`/`USERPROFILE` (credential manager, `.git-credentials`, SSH keys). Prefer a fine-grained read-only token or a
deploy key limited to the one private repository with `contents:read` only, so the code that runs here cannot
write to it or reach other repositories.

Cache:
- Single flight: one lock, one exporter process at a time. Later callers wait (at most 4) and reuse the result;
  more are answered at once from the cache with `throttled: true`.
- Success is cached 60 s, failure 5 s. A forced refresh (`POST /api/refresh`) runs at most once per 10 s.
- The last good snapshot lives in memory only, keyed by (resolved repo, state_ref, `account_alias`, `mode`).
  A new snapshot with a different alias or mode replaces the old one and sets `identity_changed`; the old one is
  never shown again. An incompatible major drops the snapshot.

HTTP:
- Host must be exactly one header equal to `127.0.0.1:<port>` or `localhost:<port>`. `Origin`, if present, must be
  exactly `http://` plus one of those. `POST /api/refresh` additionally needs that exact Origin (missing or `null`
  is refused), `Content-Type: application/json`, the header `X-Spare-Site: refresh`, and a body of at most 1 KB.
- Static files are read from `web/` once at startup into a dict (route to bytes and fixed content type). Request
  paths are only looked up in that dict, query strings ignored, no decoding, no listings, dotfiles skipped. Symlinks
  and junctions in `web/` stop startup. Restart to pick up edits.
- Socket timeout 10 s, request line 8 KB, headers 32 KB, 16 handler threads, no request logging.

**Known exposure.** Any process on this PC, including other Windows users, can call `GET /api/snapshot` directly.
Host and Origin checks only stop web pages in browsers (DNS rebinding and cross-site requests); they are not
authentication. This is accepted for a read-only v1 and must be revisited, with real authentication, before any
control (run now, pause, approve) is added.
