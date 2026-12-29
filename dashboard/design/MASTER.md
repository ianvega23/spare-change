> Superseded as the visual source of truth by `dashboard/DESIGN.md` (ADR 0010, private-bank ledger). Kept as a provenance record.

# Design master: the Spare Change dashboard

Private, local, read-only dashboard. Calm, data-dense, light and dark, accessible, no network assets.
Tokens live in `web/tokens.css`; every stylesheet uses only those custom properties.

## Provenance (what is from the skill, what is not)

Produced by `skills/ui-ux-pro-max/scripts/search.py` with
`"private personal finance dashboard calm data-dense light dark accessible local-only" --design-system --persist --tokens css --density 8 --motion 2 --variance 2`,
plus one `--domain color` and one `--domain ux` query. The script wrote `MASTER.md`, `tokens.json` and
`tokens.css` under `design-system/the Spare Change dashboard/` (into a scratch folder, not into this repo; only this
MASTER.md and `web/tokens.css` are kept). Nothing was sent anywhere; no keys set.

Taken from the skill: category "Analytics Dashboard"; style Minimalism and Swiss; pattern "App Shell"
(KPI/status strip above a primary data area); dense spacing scale (density 8); subtle motion (200 ms);
the checklist (4.5:1 contrast, visible focus, reduced motion, 375/768/1024/1440 responsive, no emoji icons).

Improvised, because the skill's output does not fit the constraints:
- Palette. The skill returned trust-blue plus amber (`#1E40AF`, `#D97706`), the templated fintech look the
  brief rejects. I chose a warm paper neutral with a deep green accent and computed every text pair for
  contrast (all at least 5.8:1; ratios are in `tokens.css`). Dark values are my own, not the skill's.
- Fonts. The skill chose Fira Code and Fira Sans via a Google Fonts `@import`. That breaks
  `default-src 'self'` and the no-network rule, so the system font stack is used.
- Card hover lift (`translateY`) and GSAP scroll reveal were dropped: no layout-shifting hover, no
  JavaScript animation library. Motion is opacity and colour only, 120 to 200 ms.
- Shadows reduced to two soft values; surfaces are separated by borders first.
- Skill ships no light/dark pair for one palette; the dark scheme follows `prefers-color-scheme` only.

## Principles

1. Quiet by default: numbers are the content. One accent colour, used for state and links only.
2. Meaning never by colour alone: mode, stale and blocker chips carry text (and an icon shape in SVG).
3. Data density with room: 4px base spacing, `--tap-min` 44px for anything pressable.
4. Honest states: unknown shows "Unknown", not zero; stale shows its age; the accounting caveat
   ("Totals are recorded round-ups and committed orders, not verified fills.") is on every screen.
5. No inline styles or `style=` attributes anywhere (CSP `default-src 'self'` blocks them); SVG uses
   classes and `currentColor`.
6. Numbers use tabular figures (`font-variant-numeric: tabular-nums`); money is formatted from integer cents.

## Tokens

| Group | Tokens |
|---|---|
| Colour | `--color-bg`, `-surface`, `-surface-sunk`, `-text`, `-text-muted`, `-border`, `-border-strong`, `-accent`, `-on-accent`, `-accent-soft`, `-warn-text/-bg`, `-danger-text/-bg`, `-info-text/-bg`, `-focus`, `-skeleton` |
| Type | `--font-sans`, `--font-mono`, `--text-xs` .. `--text-3xl` (13px to 36px, base 16px), `--leading-*`, `--weight-*` |
| Space | `--space-1` .. `--space-8` (2px to 48px), `--tap-min`, `--content-max` |
| Shape | `--radius-sm/md/lg/pill`, `--border-width`, `--focus-width` |
| Depth | `--shadow-sm`, `--shadow-md` |
| Motion | `--duration-fast/base` (0 under reduced motion), `--ease-out` |

Status colours are paired text-on-background tokens, not raw hues, so chips stay at 5.9:1 or better in both schemes.

## Layout

Mobile first. One column under 40rem; bottom or top tab bar of 4 (Overview, Holdings, Activity, Health);
at 48rem and up a two-to-three column KPI strip over the data area. Content width capped at `--content-max`.
Sticky header holds the mode badge, "as of" and refresh. No horizontal scroll at 320px; tables become
stacked rows on small screens.

## Components (to build in W2/W3)

Mode badge, stale banner, caveat line, KPI tile, blocker chip, data table with stacked mobile form, alert list,
empty and error panels, skeleton. Charts are inline SVG with text alternatives and patterns as well as colour.

## Accessibility checklist

Skip link; landmarks; hash route changes move focus to the page heading and update `document.title`;
`role="status"` for refresh results; visible `:focus-visible` ring (3px, accent); no hover-only content;
`prefers-reduced-motion` honoured; zoom never disabled; text at least 16px body.

## Anti-patterns

Emoji icons, raw hex in components, gradients and glass, blue-purple "fintech" hero, count-up animations on
money, red/green as the only gain/loss signal, any font or script from a CDN.
