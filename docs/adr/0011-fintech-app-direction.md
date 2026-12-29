# ADR 0011: Visual direction, modern fintech app

**Status:** accepted (owner decision, 2026-12-29). Replaces the look in ADR 0010; its wording rules and
data rules stay.

## Context

The owner found the ADR 0010 "private-bank ledger" dashboard looked like a demo, not a real website: plain
bordered sheets in one narrow column, small text, a serif, many explanations and banners, no charts, no
logo. Asked what was wrong, they answered "all of it" (look, amount of text, layout, demo labels) and chose
a modern fintech app direction (Wealthfront or Acorns style) with a real web font.

## Decision

- **Shell:** a sidebar with a logo mark, icon navigation, Refresh, the mode pill and the as-of line on wide
  screens; a top bar and a fixed bottom tab bar on phones. The four routes and their hashes are unchanged.
- **Overview:** the balance ("Placed in orders, all time", at cost) leads with this month's change, then a
  bar chart of round-ups by week from `transactions.weeks`. Then the Next buy card, four stat cards,
  Allocation, Recent buys, Checks (with broker cash and proposals) and Alerts.
- **Holdings** gains four stat cards above the table. Ledger and Setup keep their content in the new cards.
- **Font:** Inter 4.1 variable (`web/fonts/InterVariable.woff2`, SIL Open Font License, licence file beside
  it), served by this site. The server gains one MIME type, `.woff2` as `font/woff2`. The CSP already allows
  `font-src 'self'`; it is unchanged.
- **Icons:** six plain SVG files in `web/icons/`, used as CSS masks (`img-src 'self'`). The web lint now
  accepts the SVG namespace string in `.svg` files only; a new test checks icons hold only svg, path, rect and
  circle, with no script, link, style or URL.
- **Colour:** cool neutral canvas, white cards, one emerald accent, tinted amber and red for action. Soft
  card shadows come from two tokens only. Every text pair is at least 5.19:1 (light) and 6.98:1 (dark).
- **Chart:** SVG rects cloned from `#tpl-chart` with integer heights (no inline style, no floats on money);
  a visually hidden table carries the numbers.
- **Sample data** is labelled "Sample data" instead of "Demo".

## Unchanged

The snapshot, bridge, server routes and headers, the CSP, `spare/core`, the Targets flow, the never
"invested" or "filled" rule, Unknown never shown as zero, status as word plus shape, focus handling and the
live status line.

## Tests changed

ADR 0010's look pins (no shadows, no font files, no `url(`, serif on two rules, the files list, the reading
order on Overview) are replaced by ADR 0011 pins: the exact files in `web/`, `web/fonts/` and `web/icons/`;
the font is the licensed Inter file; every `url()` is one of those same-origin files; one `@font-face`;
shadows only through tokens; no serif; the new Overview reading order (balance, next buy, this week, last
buy, pot). Safety assertions are unchanged.
