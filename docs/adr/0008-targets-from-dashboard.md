# ADR 0008: Targets from the dashboard

**Status:** accepted (owner decisions, 2026-12-28)

## Context

The owner wants to enter a percentage for each allowed ETF, check it against the real guardrails, and
save it once as the starting targets. The Telegram onboarding that normally proposes a first allocation is
deferred. `guard.classify` treats a first allocation as "big", so it would normally need a signed Approve.

## Decision

- New code lives in `spare/targets_cli.py`, registered in `cli.py` like `snapshot`. It is outside
  `spare/core`, and `guard.py` is unchanged. It only calls `guard.validate_targets` and
  `config.load_universe`.
- Wire format is integer basis points. Each value must be a multiple of 100 (whole percents, as `guard`
  requires). The CLI converts `bps / 10000` at the boundary.
- **`spare targets check`** (read-only):
  - Input is JSON on stdin, at most 2 KB: `{"weights_bps": {"VTI": 3500, ...}}`. Shape is pre-validated:
    symbol pattern, at most 50 entries, integer 0..10000. Positive, multiple of 100 and sum exactly 10000
    are answered as error codes (see "Built" below).
  - Limits come from `config.toml` on the already-fetched `--state-ref`. No network call. An invalid
    config exits with `config_invalid`.
  - Output is `{"ok": bool, "errors": [{"code": enum, "symbol": sym|null}]}`, at most 10 errors. Enum:
    `over_etf_cap, too_few_holdings, not_allowed, not_whole_percent, sum_not_100, stocks_disabled,
    over_stock_cap, stocks_total_over_cap, weight_not_positive, other`. (The two stock-cap codes were added
    while building it: guard has those branches too, and none may map to `other`.) A test drives every branch of `guard.validate_targets` and asserts none
    maps to `other`, so wording drift in guard fails the build.
- **Bridge:** `POST /api/targets/check` uses the same machinery as the exporter: fixed argv, `shell=False`,
  scrubbed environment, 10 s timeout, stdin from the validated body, 4 KB stdout cap, single flight and at
  most 2 calls per second. No `--fetch`, no credentials.
- **Allowed ETFs:** a second optional minor bump (schema 1.2) adds `target_rules: {"allowed": [symbols, at
  most 50], "min_holdings": int, "max_etf_bps": int, "stocks_enabled": bool}`, derived from `Universe`
  and the config limits. Fund names are static text in the site's `copy.js`.
- **Targets page:** a form only when `targets.status == "none"`; otherwise read-only with "Changes go
  through proposals and Approve." On a passing check it shows a copy-ready command
  `python -m spare targets set VTI=3500 VXUS=2000 ...` (tokens `[A-Z.]+=\d+` only).
- **`spare targets set`** is the only writer and is never called by the site:
  - Needs a TTY. Fetches `origin/state` through the existing reader with the expected-remote check, then
    re-validates everything itself and trusts nothing from `check`.
  - Refuses if `targets.json` exists (even invalid or empty) or any proposal is pending.
  - Prints the table and requires the typed word `SAVE`.
  - Makes one commit in a temporary clone of the state branch, using the owner's own git identity and
    login, no force, no trailers. It writes `targets.json` as `proposals.decide` does:
    `{"targets": {...}, "source": "owner_cli", "approved_at": <iso>}`, and appends one line to
    `decisions.jsonl`: `{"type": "seed_targets", "at": ..., "by": "owner_cli"}`.
  - On a non-fast-forward rejection it refetches, rechecks the refusals and retries, at most 3 times.
  - Exit codes: 0 ok, 2 usage, 3 invalid (guard), 4 `targets_exist`, 5 `proposal_pending`,
    6 `state_unavailable`, 7 `push_failed`, 8 `cancelled`.
- **Owner exceptions, accepted 2026-12-28:** (1) seeding the first allocation through `targets set`
  instead of a signed Approve, with the conditions above; (2) after seeding, `brain.json` is untouched, so
  the Sunday brain may auto-apply a small change (10 points or less) under the existing rules.
- After seeding the normal flow applies: `classify` and the 10-point and weekly rules in `guard`, with the
  first allocation counted as big.

## Built (phase 1, `spare targets check`)

- Flags: `check --state-dir DIR` or `check --state-ref REF --repo PATH --expected-remote owner/repo`. There
  is no `--fetch`.
- The answer is always exit 0 on stdout. Other failures print `{"error": code}` on stderr: `usage` and
  `bad_input` exit 2, `config_invalid`, `state_unreadable` and `state_empty` exit 3, `remote_mismatch` 4,
  `self_validation_failed` 5, `git_unavailable` and `fetch_failed` 6. A closed output pipe exits 1.
- `target_rules` is left out of the snapshot when a limit would not fit the schema exactly (more than 50
  ETFs, a `min_holdings` that is not an integer from 5 to 50, a cap that is not whole basis points).
- Shape rules (pattern, at most 50 entries, integer 0..10000) are `bad_input`. Value rules (positive,
  multiple of 100, sum exactly 10000) are answered as error codes, so the page can say which row is wrong.

## Built (phase 2, the check route and the form)

- `POST /api/targets/check` in `dashboard/spare_site/server.py`: the same Host and Origin checks as Refresh,
  `X-Spare-Site: targets-check` (exactly one marker header; the Refresh route now also requires exactly one),
  JSON content type, a body of at most 2 KB, no chunked bodies, no CORS headers.
- `bridge.TargetsChecker`: the body is re-checked and re-encoded canonically before it reaches stdin; argv is
  `targets check --repo=<copy> --state-ref <ref> [--expected-remote=<owner/repo>]`, never `--fetch`; the
  scrubbed environment, a 10 s timeout and a 4 KB stdout cap. A second caller is told `busy`, never queued;
  starts are at least 0.5 s apart. The answer must be exactly `{ok, errors}` with known codes and symbols
  from the request, or it is refused as `bad_answer`.
- The form lives on Holdings (`#/targets` opens it) and appears only when `targets.status` is `none` and the
  snapshot has `target_rules`. It sums the typed percents for display only. The save command appears only
  when the check said yes for exactly the numbers on screen; any edit clears it.
- The form is the one exception to the site's no-form-controls test: number inputs in `render.js` only.
  `fetch` is allowed for exactly three routes.
- Sample-data mode (`--fixture`) answers with the real `spare targets check` against a fixture state folder.

## Built (phase 3, `spare targets set`)

- `spare/targets_set.py`, routed from `cli.py` as `targets set`. Nothing in the site or in `targets check`
  imports it (a test checks).
- Flags: `--repo` (default `.`), `--expected-remote owner/repo` (or `SPARE_EXPECTED_REMOTE`), `--branch`
  (default `state`). The configured `remote.origin.url` must be exactly github.com/<expected>, with no token
  in it.
- Each attempt clones the branch fresh into a temporary folder and runs every refusal and guard check on
  that clone, so what is checked is exactly what the commit is based on. A rejected push starts a new
  attempt (at most 3); SAVE is asked once. The commit touches only `targets.json` and `decisions.jsonl`.
- An unreadable proposal counts as pending. Any `targets.json`, even empty or invalid, counts as existing.
- It needs a terminal on both stdin and stdout; otherwise it exits 2 without touching anything.
- Like the exporter, it refuses links: the clone runs with `core.symlinks=false`, and `targets.json`,
  `targets.json.tmp`, `decisions.jsonl`, `config.toml` and `proposals/` must be plain files (a plain folder
  for `proposals/`) in `git ls-tree` and on disk, or it stops with `state_unavailable`. A job that can push
  to `state` can therefore never make this command write outside its temporary clone.
- `--branch` can never be `main`, `master` or `HEAD`. git runs with `LC_ALL=C` (the rejected-push check
  reads git's English message) and a timeout that kills git's children too. A push that times out says it
  may have landed.
- The remote check reads `remote.origin.url` as configured. Clone and push then go through the owner's own
  global `insteadOf` rules, if any; repo-local config cannot reach the clone. (The decision text above says
  "through the existing reader"; the reader's fetch is not used here, because the commit must be based on
  the exact tree that was checked.)

## Rejected

A JavaScript copy of guard (it would drift); reimplementing guard in `spare_site` (money maths in the
site); Pyodide or WASM (heavy, still duplicates); an HTTP service in `spare/core`; letting the site write
state itself (it would hold push rights and bypass the signed flow).

## Threat model

Any local process can call `/api/targets/check`. Worst case: a few CPU-bound subprocess runs (bounded by
single flight and the rate limit) and a yes/no answer about weights it supplied. The output carries no
state, so it cannot read anything, and `set` trusts nothing from it. CSRF from a web page: require the
exact Origin `http://127.0.0.1:<port>` or `http://localhost:<port>` (missing or `null` refused), exactly
one Host, `Content-Type: application/json`, header `X-Spare-Site: targets-check`, a body of 2 KB or less
and no CORS headers. This is the same bar as `/api/refresh`, and "Known exposure" in the dashboard's
ADR 0002 stays true. Any future endpoint that writes needs real authentication first.

## Tests

Guard parity (`check` agrees with `validate_targets` on 36%, 4 holdings, a symbol outside the allowlist, a
non-multiple of 100, a sum of 9900); the `set` refusal matrix (existing, invalid, empty, pending proposal,
concurrent push); Origin, Host and CSRF negatives; env scrub; `spare/core` untouched.
