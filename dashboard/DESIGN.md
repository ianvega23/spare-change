# Spare Change dashboard: visual design system

Direction: **private-bank ledger**, calm and exact (`docs/adr/0010-visual-direction.md`). This is the source
of truth for the look. Values live in `web/tokens.css`; `styles.css` uses only those custom properties (the
lint test enforces it). No font files, no new requests, no inline styles.

## Principles

1. **One figure leads.** At most one serif headline figure per page.
2. **Ruled, not boxed.** Sheets separated by hairlines on warm paper. No shadows, pills or glow.
3. **Colour means something.** Green ink: recorded or positive, links, focus, current tab. Ink: information.
   Amber and red: action needed. No blue.
4. **Never colour alone.** Every status is a word plus a shape mark.
5. **Accounting notation is real.** Single rule above a sum line; double rule below a grand total or closing
   balance; only where the rows really add up.
6. **Honest numbers.** Unknown is "Unknown", never $0. "Placed", never "invested" or "filled". The caveat sits
   in the labels and once in the footer.
7. **One clock per screen.** The header carries "As of"; pages do not repeat ages.

## Tokens

Colour (light / dark): see ADR 0010 for values and contrast.

| Token | Use |
|---|---|
| `--color-bg` | page paper, sticky header |
| `--color-surface` | sheets |
| `--color-surface-sunk` | code, bar track, skeleton |
| `--color-text` | ink, total rules, target tick |
| `--color-text-muted` | labels, captions |
| `--color-rule` | sheet edges, header rule, column-head rule, button border |
| `--color-rule-soft` | lines between rows |
| `--color-accent` | positive, links, focus, current tab, bar fill |
| `--color-on-accent` | skip link text |
| `--color-warn-*`, `--color-danger-*` | action needed, failure, voided |

Type: `--font-serif` (`"Iowan Old Style", "Sitka Text", Charter, Georgia, serif`, figure and page title
only), `--font-sans` (system, all UI), `--font-mono` (commands), `--numeric` (`lining-nums tabular-nums`).
Weights 400, 500, 600. Leading 1.15 / 1.5.

Space 2–48px scale, `--tap-min` 44px, `--measure-prose` 60ch. Shape: radius 2px / 4px, rule 1px, double rule
3px, focus 3px. Motion: 120ms / 200ms, opacity and colour only, 0 under reduced motion. No depth tokens
besides `--z-header`.

## Type scale

| Role | Font | Size | Weight |
|---|---|---|---|
| Headline figure | serif | 36–48px (clamp) | 400 |
| Page title (h1) | serif | 24px | 400 |
| Sheet title (h2) | sans | 16px | 600 |
| Sub-head (h3) | sans | 14px | 600 |
| Body | sans | 16px, `text-wrap: pretty`, max 60ch | 400 |
| Secondary value | sans | 16–20px | 500 |
| Label, caption, column head | sans | 13px muted | 400 (heads 500) |
| Status mark | sans | 14px | 500 |

## Components

- **Header (sticky):** brand, mode mark, "As of", quiet Refresh; nav below; status line collapses when empty.
- **Nav:** Overview, Holdings, Ledger, Setup. One row, never wrapping. Muted text; current tab ink with a 3px
  accent underline; links at least 44px tall.
- **Sheet** (replaces panel and tile): surface, 1px rule border, 2px radius; under 60ch edge to edge with top
  and bottom rules only.
- **Figure:** muted label, serif figure, muted qualifier. The pot has a double rule beneath, `fit-content`.
- **Facts rows:** label 13px muted, value 16px; numbers right-aligned; soft rule between rows; two columns
  from 70ch.
- **Tables:** caption 13px muted; heads 13/500 muted with a rule; soft row rules; numbers right-aligned.
  Sum row: ink rule above. Grand total: double rule below too. Under 70ch: two-line rows.
- **Holdings bar:** sunk track, accent fill, ink target tick taller than the track, `aria-hidden`.
- **Status marks:** inline text with a shape, no background. Positive = accent circle; ink = ring, diamond,
  square; muted = ring; warn = triangle; danger = square.
- **Notices:** full 1px border, 2px radius, no side stripe. Warn and danger in their tones; ink notice with a
  rule border.
- **Buttons:** one quiet style: transparent, 1px rule border, accent text, 500, at least 44px. No filled
  buttons except the skip link.
- **Command row:** `code`, quiet Copy button, polite status that clears after 2s.
- **Footer:** the caveat once, 13px muted, soft rule above.
- **Empty / loading:** one title and one sentence with the next step; static sunk blocks, no shimmer.

## Do

- Answer first: on Overview the pot, then the last buy, then this week's status, then the next buy.
- Name symbols and amounts in alerts. Mark lists that may be incomplete.
- Keep focus where the owner left it. Announce results once.

## Don't

- Rounded cards, pills, shadows, gradients, blue, more than one accent.
- Serif for UI text, labels or table cells. Uppercase or mono labels, eyebrows, decorative rules, emoji.
- Raw hex or px in `styles.css`. New fonts, scripts, requests or `style=` attributes.
- "Invested" or "filled". Null shown as $0 or idle. Claims the snapshot does not show.
- `#` links for in-page jumps (they hit the router); use buttons that move focus.
