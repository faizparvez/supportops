# UI research: SupportOps polish

Scope: login, chat, admin approvals, orders, shared header. Light mode only, no landing page.

**Limit of this research.** The fetch tool returns page text, not screenshots. The pages below gave workflow and tone cues, but no usable colours or pixel layouts. The palettes in the Directions are my own choices, checked for contrast. They are not measured from these sites. Nothing was copied.

## References

| Name | Link | Does well | Pattern to borrow |
|---|---|---|---|
| Intercom Fin | https://fin.ai/ | Hands off to a human with the full context kept | A distinct "handed to a human / awaiting review" state in the thread, not a plain message |
| Plain | https://www.plain.com/ | One queue with the customer record beside the thread. AI drafts are reviewed before they go live | Approvals as a review queue. Show the customer and order facts next to the decision |
| Help Scout | https://www.helpscout.com/ | Calm "one clean space" inbox with automatic assignment | Quiet neutral surfaces. One accent colour, used only for actions and status |
| Crisp | https://crisp.chat/ | Channel labels (chat, email and so on) in a shared inbox. Its marketing site uses a blue icon set | Small labelled tags for source and channel, which map to the source chips |

## Patterns for these screens

- **Login:** Two large demo cards are the primary actions. Each has an icon, a title and one line on what you can do. The Admin form sits below a divider, smaller but with visible labels.
- **Chat:**
  - The message list scrolls, and the composer is pinned at the bottom.
  - Auto-scroll only when the user is already near the bottom. Otherwise show a "New messages" jump button.
  - Customer bubbles are right-aligned and filled with the brand colour. Assistant bubbles are left-aligned, on a neutral surface with a border.
  - Source chips are small pills with a file icon. Tooltips use `max-width: min(20rem, calc(100vw - 2rem))` and wrap, so they fit at 360 px.
  - "Awaiting review" is a full-width status card with a warning tint, a clock icon and a text label. It never relies on colour alone.
- **Approvals:**
  - Refunds come first, as cards. The amount is prominent, with the reason below it and a checks list (check icon for pass, x icon for fail, each with a text label).
  - Approve is a solid success-coloured button. Reject is an outlined danger button. They are separated and have different icons.
  - Role and Company become one small muted line in the header area.
- **Orders:** Status badges are tinted pills, each with an icon and text. The "Chat about this order" link is styled as a button.
- **Header:** A slim bar with the wordmark text, a nav with an active state, and a muted role/company line with Sign out at the right. It wraps at 360 px.
- **Tokens:** Space on a 4 px scale. Radius 8 px for controls and 12 px for cards. A 1 px neutral border with one soft shadow. Visible focus rings.

## Directions

### A. Harbor Teal (Recommended)
- **Vibe:** Calm, clinical and trustworthy. It looks like a quiet tool for a small operations team.
- **Palette** (contrast is on white, or on the stated surface):

| Role | Hex | Contrast note |
|---|---|---|
| Primary | `#0F766E` | 5.5:1 on white. White text on it passes AA |
| Primary hover | `#115E59` | 7.6:1 |
| Primary tint (surface) | `#F0FDFA` | Used with a `#115E59` text |
| Text | `#0F172A` | 17:1 |
| Muted text | `#475569` | 7.6:1 |
| Border | `#E2E8F0` | Non-text only |
| Page background | `#F8FAFC` | Cards are `#FFFFFF` |
| Success | text `#166534` on `#DCFCE7` | 6.5:1 |
| Warning | text `#92400E` on `#FEF3C7` | 6.4:1 |
| Danger | `#B91C1C` on `#FEE2E2` | 5.1:1. A solid danger button with white text is 6.5:1 |

- **Reference:** Help Scout's calm inbox and Plain's review queue.
- **Why it fits:** Teal is far from the red/amber/green status colours, so success and danger badges stay distinct from the brand colour. It reads as steady and technical without the blue most chat tools use.

### B. Signal Indigo
- **Vibe:** Friendlier and more product-like. It has more energy and a stronger brand feel.
- **Palette:**

| Role | Hex | Contrast note |
|---|---|---|
| Primary | `#4F46E5` | 6.3:1 on white. White text passes AA |
| Primary hover | `#4338CA` | 8.3:1 |
| Primary tint | `#EEF2FF` | Used with a `#3730A3` text |
| Text | `#111827` | 17.7:1 |
| Muted text | `#4B5563` | 7.6:1 |
| Border | `#E5E7EB` | Non-text only |
| Page background | `#F9FAFB` | Cards are `#FFFFFF` |
| Success | text `#15803D` on `#DCFCE7` | 4.8:1 |
| Warning | text `#92400E` on `#FEF3C7` | 6.4:1 |
| Danger | `#B91C1C` on `#FEE2E2` | 5.1:1 |

- **Reference:** Intercom and Crisp, which both lean on a saturated accent for customer bubbles.
- **Why it fits:** The strong accent makes the two demo buttons and the customer bubbles stand out. The trade-off is that indigo is closer to a generic SaaS look, and its tint sits near the "info" colour used for statuses.

## Sources (pages opened)
- https://www.intercom.com/fin (redirected to https://fin.ai/)
- https://fin.ai/
- https://www.plain.com/
- https://crisp.chat/
- https://www.helpscout.com/

The contrast ratios are my estimates from the standard formula. Re-check them in the browser when the tokens go into `frontend/src/index.css`.
