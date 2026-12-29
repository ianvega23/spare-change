# Spare Change dashboard: visual design system

Direction: **modern fintech app** (`docs/adr/0011-fintech-app-direction.md`, which replaces the look in
ADR 0010). This is the source of truth for the look. Values live in `web/tokens.css`; `styles.css` uses only
those custom properties (the lint test enforces it). One self-hosted font, local icons, no inline styles, no
request to anywhere but this site.

## Principles

1. **An app, not a document.** A sidebar with the logo and icon navigation on wide screens; a top bar and a
   bottom tab bar on phones. White cards on a cool neutral canvas.
2. **The balance leads.** Overview opens with "Placed in orders, all time" as the one large figure, this
   month's change beside it, and round-ups by week beneath it as a bar chart.
3. **Numbers before words.** Key figures are stat cards (label, value, one short note). Explanations are one
   muted line, not paragraphs.
4. **One accent.** Emerald for the primary action, the current page, positive status and charts. Amber and
   red only when something needs action.
5. **Never colour alone.** Every status is a word plus a shape mark; the chart has a hidden table.
6. **Honest numbers.** Unknown is "Unknown", never $0. "Placed", never "invested" or "filled". Sample data
   is labelled "Sample data". The caveat sits in the footer.

## Layout

| Area | Wide (from 110ch) | Phone |
|---|---|---|
| Brand, Refresh | top of the sidebar | top bar |
| Navigation | sidebar list with icons | fixed bottom tab bar, icon above label |
| Mode, as-of, status | foot of the sidebar | under the top bar |
| Content | up to `--content-max`, 12-column card grid from 150ch | one column; stats in two columns |

Overview grid: balance and chart (8) with Next buy (4); four stat cards; Allocation (7) with Recent buys (5);
Checks (6) with Alerts (6). Holdings starts with four stat cards above the table.

## Tokens

| Token | Use |
|---|---|
| `--color-bg` | canvas |
| `--color-surface` | cards, sidebar, tab bar |
| `--color-surface-sunk` | code, bar tracks, pills, empty chart |
| `--color-surface-hover` | hovered nav item and quiet buttons |
| `--color-text` / `--color-text-muted` | ink / labels and notes |
| `--color-rule` / `--color-rule-soft` | card edges / row dividers |
| `--color-accent` / `--color-accent-strong` / `--color-accent-wash` | links, primary button / hover, current nav text / current nav background, positive pill |
| `--color-chart` / `--color-chart-soft` | latest bar and fills / earlier bars |
| `--color-warn-*`, `--color-danger-*` | notices and marks that need action |
| `--shadow-card`, `--shadow-raised` | the only shadows |

Every text pair is at least 5.19:1 in light and 6.98:1 in dark (WCAG AA needs 4.5:1).

Type: Inter (variable, `web/fonts/InterVariable.woff2`, SIL Open Font License) for everything. Tabular
figures only on numbers: in Inter they also widen hyphens. Scale: label 13, small 14, body 15, card title 18,
stat 26, page title 28, balance 36-52 px. Bold (600) for values and titles, tight tracking on large figures.

Shape: cards 16 px radius with a 1 px edge and a soft shadow; buttons, inputs and nav items 10 px; pills fully
round. Spacing on a 4 px base.

## Components

- **Card** (`.sheet`): title row (`.card-head`, optional link on the right), then content.
- **Stat card** (`.stat`): label, value, one note; the month card adds a progress bar.
- **Chart** (`#tpl-chart`): bars are integer-height SVG rects cloned from the template (the CSP forbids
  inline styles); the latest week is solid emerald, earlier weeks soft; labels are HTML below; a visually
  hidden table carries the numbers for screen readers.
- **Allocation row**: symbol, share bar with a target tick, percent.
- **Activity row**: date and order count, amount on the right.
- **Status pill** (`.status-line .mark`): word plus shape on a tinted pill.
- **Notice**: tinted rounded banner, title and one line, optional action.

## Icons

`web/icons/*.svg`: simple stroke shapes drawn for this project, applied as CSS masks so they take the text
colour. A test checks they are plain shapes with no script, link or style.

## Accessibility

Focus moves to the page heading on route change; visible focus rings in the accent; the skip link; the
status line is a live region and is never hidden; 44 px touch targets; the reduced-motion setting turns
transitions off.
