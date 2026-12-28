# Design system: Harbor Teal (light mode only)

Tokens live in `frontend/src/index.css` (`:root`). Fonts: Geist Variable. Icons: lucide-react.

| Token | Hex | Calculated contrast (WCAG 2.x) |
|---|---|---|
| foreground on background / card | `#0f172a` on `#f8fafc` / `#ffffff` | 17.06 / 17.85 |
| muted-foreground on card / background | `#475569` | 7.58 / 7.24 |
| primary-foreground on primary | `#ffffff` on `#0f766e` | 5.47 |
| primary on background (links, icons) | `#0f766e` on `#f8fafc` | 5.23 |
| primary-soft-foreground on primary-soft | `#115e59` on `#f0fdfa` | 7.27 |
| success on success-soft / white | `#3f6212` on `#ecfccb` / `#ffffff` | 6.52 / 7.08 (yellow-green, apart from teal) |
| warning on warning-soft | `#92400e` on `#fef3c7` | 6.37 |
| danger on danger-soft / white | `#b91c1c` on `#fee2e2` / `#ffffff` | 5.30 / 6.47 |
| border / input | `#e2e8f0` / `#cbd5e1` | non-text |

Ratios are computed from the hex values with the WCAG relative-luminance formula; all pass AA (4.5:1).

Rules: a status colour always comes with an icon or a text label (`StatusBadge`, the check icons
in approvals, the clock in "Awaiting review"). Radii 8 to 16 px, one subtle `shadow-xs`. Model and
customer text is rendered as React text, never HTML.

## Product pages (landing and login)

Added with the landing redesign. The app screens above are unchanged; these tokens only style the
public pages (`/app/` and `/app/login`). Tokens live in `frontend/src/index.css`.

| Token | Hex | Use | Contrast (WCAG 2.x) |
|---|---|---|---|
| `deep` | `#0b2e2b` | Large blocks: hero, login side panel, step numbers | background for the rows below |
| `deep-foreground` on `deep` | `#f0fdfa` | Headings and body on deep | 13.98 |
| `deep-muted` on `deep` | `#a9cdc7` | Secondary text on deep | 8.50 |
| `deep-accent` on `deep` | `#5eead4` | Step numbers, the logo's bubble | 9.86 |
| `deep-amber` on `deep` | `#fcd34d` | Reserved for "needs a person" on deep blocks | 10.11 |
| `mint` | `#e6f4f0` | Pale surface: problem section, "Example" tag, customer choice | |
| `deep` on `mint` | `#0b2e2b` | Headings on mint | 12.89 |
| `muted-foreground` on `mint` | `#475569` | Body on mint | 6.70 |
| `primary-soft-foreground` on `mint` | `#115e59` | Text on the Example tag | 6.70 |

Primary teal `#0f766e` is only 2.66:1 on `deep`, so it is never text there: the main button on deep
is `deep-foreground` with `deep` text (13.98), the second is an outline. Teal on mint is 4.84:1,
fine for icons and large text, so body text on mint uses `deep` or `muted-foreground`.

- **Amber** (the existing `warning` pair, `#92400e` on `#fef3c7`, 6.37) means one thing on these
  pages: something needs a person ("Needs your approval", "Passed to a person"). Success stays
  yellow-green and never teal.
- **Type:** headings and the wordmark use Bricolage Grotesque Variable (`font-display`, from
  `@fontsource-variable/bricolage-grotesque`, free, self-hosted). Body stays Geist. Scale for
  product pages: h1 48/60 px (`text-5xl`, `md:text-6xl`, leading 1.04), h2 36/48 px, h3 24 px, body
  16 to 18 px. Figures use `tabular-nums`.
- **Layout:** sections are `max-w-6xl`, 80 to 112 px of vertical space on desktop (`py-20`,
  `md:py-28`), 56 px on phones. Sections alternate surface: deep, mint, white.
- **Motion:** rows in the hero inbox fade and rise 6 px over 300 ms (`ease-out`). It loops,
  has a Pause button (a WCAG 2.2.2 requirement), starts paused on the finished picture under
  `prefers-reduced-motion`, and every row is always laid out (hidden, not removed), so nothing
  shifts. The animation clock is `hooks/usePlayback.ts`.
- **Patterns:** a product picture instead of a screenshot (the inbox), labelled "Example" because
  the data is illustrative; "portfolio demo" next to the demo button and in the footer; no
  testimonials, logos, statistics or integrations, because the project has none.

**Landing page order (stage 2):** hero (deep), problem (mint), what it does (white), how your
business uses it (mint), you stay in control (deep), under the hood (white, the only place for node
names, tool names and metrics), final call to action (mint). The logo mark lives in
`components/site/Logo.tsx` and is shared by the public header and the signed-in pages' header, whose
page heading also uses `font-display`.
