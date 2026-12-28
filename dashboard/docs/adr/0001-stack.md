# ADR-0001: Stack

Status: proposed by site-architect, implemented in W1. The owner confirms the open items in
`context/site-architecture.md`.

## Context

The site is a private, local dashboard on the owner's Windows PC (CI on GitHub Ubuntu). It must be
simple to audit, hold no secrets, and need nothing installed beyond Python.

## Decision

- Server: Python 3.11+ standard library only, `http.server.ThreadingHTTPServer` on `127.0.0.1`. No pip dependencies.
- Front end: plain HTML, CSS and ES modules in `web/`. No build step, no node_modules, no bundler.
- Run: `python -m spare_site` from `dashboard/` (not `python -m spare site`: the dashboard stays outside the `spare` package).
- Routes are a fixed allowlist: static files, `GET /api/snapshot`, `POST /api/refresh` (custom header).
- The browser renders with `textContent` only, never `innerHTML`. Money is formatted from integer cents with
  integer math. Charts are hand-written inline SVG.
- Headers: `Cache-Control: no-store`, CSP `default-src 'self'`, Host and Origin checks against DNS rebinding.
  No third-party scripts, fonts or CDNs. Fonts: system stack or bundled woff2.
- Design: the `ui-ux-pro-max` design-system workflow gives `design/MASTER.md`, then `web/tokens.css`; every
  stylesheet uses only those tokens. `unslop` runs last.
- Playwright (via `webapp-testing`) is a dev-only dependency for `verifier`.

## Rejected

Node frameworks (second runtime, supply chain, build step), GitHub Pages (public, deferred),
Flask or FastAPI (a pip dependency for no gain).

## Given up

Components, TypeScript, hot reload, chart libraries.

## Implementation notes

- The full CSP and extra headers are listed in ADR-0002. Inline `<script>`, `<style>` and `style=""` do not work.
- Static files are loaded into memory at startup; restart after editing `web/`.
