# Changelog

## 0.1.0 (unreleased)

The first release: everything in `docs/PLAN.md` phases 1 to 10. Defaults are dry run and Alpaca paper.

- Dashboard (`dashboard/`): a local, read-only web dashboard over the snapshot exporter, with sample
  data and its own tests. It never holds keys and never places orders.
- Money engine: round-ups in integer cents, 1x/2x/3x multiplier, weekly buy of the whole pot,
  monthly cap, split toward the targets with new money only, append-only ledger, idempotent orders.
- Guardrails in plain code: allowlist of 15 ETFs, opt-in S&P 500 stocks (`allowlist/sp500.csv`),
  per-holding and total caps, small vs big changes, no selling.
- Broker: Alpaca (paper and live). The Public.com adapter was removed; a config with
  `broker = "public"` now stops with a clear message.
- Banks: Plaid by default (`spare enroll` opens Plaid Link on `127.0.0.1`; the free Trial plan
  covers Chase). The Teller adapter was removed (Teller no longer has a public sign-up: ADR 0005); a
  config with `bank = "teller"` now stops with a clear message.
- Read-only snapshot for dashboards: `python -m spare snapshot` prints one validated JSON summary
  (schema v1, `docs/snapshot-v1.md`, ADR 0006) from a state directory or a git ref, and
  `python -m spare fixtures` writes sample state. It reads only an allowlist of files, never changes
  `spare/core`, and fails closed with fixed error codes.
- GitHub Actions jobs `invest`, `brain` and `bot`, each with its own environment and keys, sharing a
  `state` branch.
- Telegram bot: onboarding, signed Approve/Skip proposals, `/status`, `/pause`, `/resume`, Sunday update.
- Claude allocator with schema-enforced output, output checks, one retry, cost tracking and a
  monthly budget; Haiku for the weekly summary and merchant categories.
- Shadow all-VTI portfolio.
- Evals: 60 profiles, 50 injection attacks, offline CI gate, opt-in live runs.
- `python -m spare setup`: guided setup of config, GitHub environments and secrets, and a ruleset
  that locks `main` so the `bot` and `brain` jobs can't change the code the `invest` job runs.
- `spare enroll` answers only requests addressed to `127.0.0.1`/`localhost` (blocks DNS rebinding).
- `python -m spare doctor`: checks the setup without touching money.
- Workflows no longer lose the state branch quietly: a push that fails three times now fails the job
  with an error naming what may be unpublished, and a failed `git ls-remote` (network or auth) is an
  error instead of being read as "no state branch yet".
