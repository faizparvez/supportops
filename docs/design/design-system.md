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
