---
name: ui-designer
description: Designs and builds a modern, SaaS-quality landing page or app UI for this project. First researches current landing pages and live competitor sites on the web, proposes design directions and a color theme that fit the product, records a design system, then implements it in the project's own frontend stack. Use when asked to design, build, redesign or polish any page, screen, component, landing page or the look of the app.
when_to_use: 'Requests like: design the landing page, make the UI look modern, redesign the dashboard, build the pricing section, pick a color theme, the frontend looks bland.'
argument-hint: '<what to design, e.g. "landing page" or "dashboard redesign">'
allowed-tools: Read Glob Grep Write Edit WebSearch WebFetch
---

Request: $ARGUMENTS

Goal: UI that looks like a polished, modern SaaS product built for THIS project, not a generic template. Research first, decide with the author, then build.

## 1. Understand the product and the stack (read, don't ask)
- `docs/00-product-brief.md` (or the README): what the product does, for whom, the tone (playful, serious, technical, premium).
- `CLAUDE.md` and the frontend ADRs: framework, styling approach (for example Tailwind, CSS modules, plain CSS), component library, icon set.
- Existing frontend: global styles, CSS variables or theme, existing components. If `docs/design/design-system.md` exists, **follow it** and skip to step 5, unless the author asked for a redesign.

## 2. Research (in a subagent, to keep this session small)
Use a **general-purpose** subagent with WebSearch and WebFetch, with the task in [research.md](research.md) filled in for this product. It writes `docs/design/ui-research.md` and returns a short summary. Read only that file's "Directions" section.

## 3. Choose a direction with the author
Ask with AskUserQuestion (one call): which of the 2-3 directions from the research (each: a name, the vibe in one line, the palette, the typography, a reference site it takes cues from), and whether to support dark mode. Mark the best fit (Recommended).

## 4. Record the design system
Write `docs/design/design-system.md`:
- **Color tokens**: background, surface, border, text primary and secondary, primary, primary-foreground, accent, success, warning, danger, plus dark-mode values if chosen. Give hex values and check **text contrast meets WCAG AA (4.5:1 for body text, 3:1 for large text)**. Adjust until it does, and record the ratios.
- **Typography**: font families (free fonts only, for example Google Fonts or the system stack), a type scale (for example 12/14/16/20/24/32/48/60), weights, line heights; tabular numbers for figures.
- **Spacing** on a 4 or 8 px grid; radii; shadows (subtle); borders; motion (durations, easing; respect `prefers-reduced-motion`).
- **Components**: buttons (primary, secondary, ghost), inputs, cards, badges, navbar, tables, modals, toasts, with their states (hover, focus-visible, disabled, error, loading).
- **Patterns** learned from research that this product will use.
Implement the tokens in the stack's way (CSS variables, a Tailwind theme, a theme file), once, in one place.

## 5. Build
- Landing page sections, in the order the research found works best for this kind of product. Usually: navbar → hero (clear value proposition, one primary call to action, product visual) → social proof or credibility → features or benefits (3-6, with icons) → how it works → a product screenshot or demo → FAQ → final call to action → footer. Use pricing or testimonials only if the product has them; never invent fake testimonials, customer logos or metrics.
- App screens: reuse the design-system components; consistent layout, empty states, loading and error states.
- Use the project's framework and styling. Don't add a UI library unless the ADRs allow it; if one would help a lot, propose it first.
- Responsive from 360 px up; keyboard accessible; visible focus; semantic HTML; images with alt text; lazy-load heavy media.
- Copy: short, specific, about the user's outcome.

## 6. Check
- Run the frontend's lint, typecheck and build commands from CLAUDE.md.
- Start the dev server and check the page at a mobile and a desktop width. If browser tools are available, take screenshots and compare them against the research references and the design system. Otherwise ask the author to look and report.
- Fix spacing, contrast or alignment problems before reporting.

## Rules
- Learn patterns from references; never copy their text, logos, images, illustrations or distinctive designs. Everything shipped is original to this project.
- One primary color plus neutrals and semantic colors. Restraint reads as quality.
- Free assets only (free fonts, open-source icon sets), in line with the project's cost rules.

Report in at most 6 lines: the files changed, the direction chosen, and how to view it (the dev server command and URL).
