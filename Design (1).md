# MeetFlow — Design.md

Source of truth for visual design and UX. Codex must follow this file and must not invent a competing design system. If something is not specified here, pick the option that is quieter, denser in information, and more consistent with existing components, then note the decision in PLAN.md.

---

## 1. Design intent

**One-line feel:** a calm, precise editorial workspace, like a well-run legal pad crossed with a modern code-review tool.

**What the product is, visually:** MeetFlow is a *review* tool. The user's job is to read evidence, judge it, and approve or reject. So the UI optimizes for **reading, comparing, and deciding**, not for dashboards or decoration.

**The signature idea: "Evidence first."**
Every claim MeetFlow makes (decision, task, possible change) is shown *next to the transcript quote that supports it*. Evidence is rendered in a serif quote style with a timestamp, and is the visual hero of the review screen. This is the thing that makes MeetFlow look and feel different from generic AI summarizers.

**Tone:** professional, plain, honest. It says "Not stated in transcript" instead of guessing. It says "Possible deadline change" instead of "Conflict detected!".

### Design principles
1. **Evidence beats ornament.** Space goes to quotes, owners, dates, and status, not hero art.
2. **Unknown is a first-class state.** Missing owner or deadline is shown as a deliberate, styled "Unassigned" / "No date stated" chip, never blank, never invented.
3. **One primary action per view.** The user always knows the next step.
4. **Human stays in control.** Nothing becomes a task without an explicit Approve click. The UI must make this visible (a clear Proposed → Approved state change).
5. **Uncertainty is shown, not hidden.** Possible changes carry a short uncertainty note.
6. **Fast to scan, safe to act.** Dense but breathable; destructive actions are reversible or confirmed.

---

## 2. Anti-AI-slop rules (hard constraints)

Codex must treat every item here as a failing review comment if violated.

**Banned visuals**
- No purple/blue-to-pink gradients, no gradient text, no glowing orbs, no aurora/mesh backgrounds.
- No glassmorphism or frosted blur cards.
- No emoji as icons or as decoration. No sparkle (✨) icons for "AI".
- No 3D blobs, abstract floating shapes, or stock illustrations of robots/brains.
- No dark-mode-with-neon look. Dark mode (if built) is a calm warm-dark theme, not neon.
- No identical rounded cards in a 3-column grid as the page's main structure.
- No giant centered hero with a gradient CTA on app screens.
- No fake testimonial strips, fake logos, fake metrics, or lorem ipsum anywhere.
- Don't mimic any third-party product's look (including any marketing site used for inspiration).

**Banned copy**
- No "Supercharge", "Unlock", "Seamless", "Effortless", "Revolutionize", "Leverage", "Empower", "Magic", "AI-powered insights".
- No exclamation marks in UI copy except genuine success confirmations (rare).
- No "Oops!" or cute error messages. Errors state what happened and what to do.
- No placeholder names like "John Doe" in shipped screens. Seed/demo data must be realistic and consistent (see §12).

**Banned code habits**
- No default Tailwind palette colors in components (e.g. `bg-blue-500`, `text-gray-600`). Use the tokens below via Tailwind theme extension / CSS variables.
- No `shadow-2xl`, no `rounded-3xl` on everything, no inconsistent radii.
- No unstyled browser defaults (focus rings, selects, scrollbars on key panes).
- No component library look-alikes copied wholesale (e.g. unmodified shadcn demo layouts). Using primitives (Radix) is fine if restyled to these tokens.
- No lucide icon used at random sizes; one size scale only (§6).

**Positive test:** if you removed the logo, a reviewer should still identify the product from the evidence-quote style, the status chips, and the review split layout.

---

## 3. Color tokens

Warm neutral "paper" base, one confident accent, semantic colors reserved for meaning. Define as CSS variables and map into `tailwind.config` (`theme.extend.colors`).

### Light theme (default)
| Token | Hex | Use |
|---|---|---|
| `--paper` | `#FAF8F4` | App background |
| `--surface` | `#FFFFFF` | Cards, panels |
| `--surface-sunken` | `#F3F0E9` | Inset areas, transcript background, table headers |
| `--line` | `#E4DFD4` | Borders, dividers |
| `--line-strong` | `#CFC8B8` | Input borders, emphasized dividers |
| `--ink` | `#1B1A17` | Primary text |
| `--ink-2` | `#4A473F` | Secondary text |
| `--ink-3` | `#767267` | Tertiary / captions (min 4.5:1 on paper; verify) |
| `--accent` | `#0F5C54` | Primary buttons, links, focus, active nav (deep teal) |
| `--accent-hover` | `#0B4741` | Hover/pressed |
| `--accent-soft` | `#E2F0EC` | Accent tint backgrounds, selected rows |
| `--change` | `#9A5B00` | "Possible change" text/icon (amber-brown) |
| `--change-soft` | `#FBF0DC` | Possible-change card tint |
| `--conflict` | `#A3321F` | Higher-severity "needs attention" |
| `--conflict-soft` | `#FBE9E5` | Conflict card tint |
| `--ok` | `#2F6B3A` | Approved / done |
| `--ok-soft` | `#E4F1E5` | Approved tint |
| `--unknown` | `#6B6558` | "Unassigned / No date stated" chip text |
| `--unknown-soft` | `#ECE8DD` | Unknown chip background |

### Rules
- Accent is used sparingly: primary button, links, focus ring, active nav, selected state. Never as large background fills.
- Amber = *possible change*. Red = *needs attention / likely conflict*. They are never used decoratively.
- Meaning is never carried by color alone: pair every status color with an icon and a text label.
- Dark theme is optional for MVP. If built, derive tokens (paper `#16150F`, surface `#1E1D17`, ink `#F1EEE6`, accent `#5CC2B3`) and re-verify all contrast. Do not ship a half-themed dark mode.

---

## 4. Typography

| Role | Font | Notes |
|---|---|---|
| UI / body | **Instrument Sans** (400, 500, 600) | Humanist, slightly characterful, readable at small sizes |
| Evidence quotes & meeting titles | **Newsreader** (400, 500, italic 400) | Serif signals "quoted source material" |
| Timestamps, IDs, dates in tables | **JetBrains Mono** (400, 500) | Tabular numerals, small |

- Load via `@fontsource` packages (self-hosted, no layout shift, no external request). Use `font-display: swap` and preload the two most-used weights.
- Fallbacks: `system-ui, sans-serif` / `Georgia, serif` / `ui-monospace, monospace`.
- Enable `font-variant-numeric: tabular-nums` for dates and counts.

### Scale (px / line-height)
| Token | Size | LH | Weight | Use |
|---|---|---|---|---|
| `display` | 32 | 38 | 600 (Instrument Sans) | Page title only, once per page |
| `title` | 22 | 28 | 600 | Section headings |
| `heading` | 16 | 24 | 600 | Card headings |
| `body` | 15 | 24 | 400 | Default text |
| `body-sm` | 13 | 20 | 400/500 | Metadata, table cells |
| `caption` | 12 | 16 | 500 | Chips, labels (uppercase only for tiny section labels, tracking +0.04em) |
| `quote` | 16 | 26 | 400 Newsreader | Transcript evidence |
| `mono-sm` | 12 | 16 | 400 | Timestamps |

- Max line length for prose: 68ch. Evidence quotes: 60ch.
- No more than 3 type sizes visible in one card.
- Sentence case everywhere. No Title Case Buttons. No ALL CAPS except tiny labels.

---

## 5. Spacing, layout, shape

- **Base unit:** 4px. Allowed spacing: 4, 8, 12, 16, 20, 24, 32, 48, 64.
- **Radius:** `--r-sm: 6px` (chips, inputs), `--r-md: 10px` (cards, buttons), `--r-lg: 14px` (modals, large panels). No pill buttons except status chips.
- **Borders over shadows.** Cards use a 1px `--line` border. Elevation (shadow) only for popovers/modals: `0 8px 24px rgba(27,26,23,0.10)`.
- **App shell:** left rail 232px (collapses to icon rail at <1024px, to bottom bar/drawer at <768px). Content max-width 1200px; reading panes max 720px.
- **Grid:** 12-col, 24px gutter at desktop, 16px on mobile.
- **Density:** comfortable by default. Table rows 48px; compact option not required for MVP.

---

## 6. Iconography

- One icon set: **Lucide**, stroke width 1.5, sizes 16 / 20 only (16 inline, 20 in buttons/nav).
- Icons always accompany a label in nav and status chips. Icon-only buttons need `aria-label` and a tooltip.
- Core icons: `FileText` (meeting), `ListChecks` (tasks), `Quote` (evidence), `GitCompareArrows` (possible change), `CircleCheck` (approved), `CircleHelp` (unknown), `TriangleAlert` (needs attention), `Pencil` (edit), `Trash2` (remove).
- No "sparkles", "wand", "brain", or "robot" icons.

---

## 7. Core components

Every component must implement: default, hover, focus-visible, active, disabled, loading, and error where applicable.

### Buttons
- **Primary:** accent fill, white text, 40px height, radius `--r-md`. One per view region.
- **Secondary:** surface fill, `--line-strong` border, ink text.
- **Quiet:** no border, ink-2 text, hover `--surface-sunken`.
- **Destructive:** secondary style with `--conflict` text; confirm step if irreversible.
- Loading state: spinner replaces the leading icon, label stays, button disabled, width fixed (no jump).
- Focus ring (all interactive elements): 2px `--accent` outline, 2px offset, never removed.

### Inputs
- 40px height, `--line-strong` border, `--surface` fill, radius `--r-sm`. Visible label above (never placeholder-only labels). Helper text below in `--ink-3`. Error: `--conflict` border + icon + message text.
- Transcript textarea: monospace-free, Instrument Sans 14px, min 14 rows, resizable, live character/word count, soft limit indicator (see §9).

### Status chips
Height 24, radius `--r-sm`, icon 16 + label, caption type.
| State | Style |
|---|---|
| Proposed | `--surface-sunken` bg, `--ink-2`, dashed border |
| Approved | `--ok-soft` bg, `--ok` text, `CircleCheck` |
| Edited | accent-soft bg, accent text, `Pencil` |
| Possible change | `--change-soft` bg, `--change` text, `GitCompareArrows` |
| Needs attention | `--conflict-soft` bg, `--conflict` text, `TriangleAlert` |
| Unassigned / No date stated | `--unknown-soft` bg, `--unknown` text, `CircleHelp`, dashed border |
| Task: To do / In progress / Done | neutral / accent-soft / ok-soft |

### Evidence quote (signature component)
- Left 3px accent bar, Newsreader 16/26, `--surface-sunken` background, radius `--r-sm`, padding 12/16.
- Footer line in mono-sm `--ink-3`: `Speaker · 00:14:32 · Meeting title, 12 Nov`.
- The matched phrase may be highlighted with a `--accent-soft` underline-offset mark (not a yellow highlighter).
- "View in transcript" quiet link scrolls/opens the transcript pane at that line.
- If no evidence exists, the quote slot shows: "No supporting quote found" in the unknown style and the item cannot be approved without the user acknowledging.

### Possible-change card (signature component)
Two-column comparison on desktop, stacked on mobile.
```
┌──────────────────────────────────────────────────────────┐
│ [GitCompareArrows] Possible deadline change    [amber chip]
│                                                           │
│  EARLIER                      │  NEW                      │
│  "Rahul will deliver the      │  "Rahul says the frontend │
│   frontend by Friday."        │   will be ready by Tuesday."
│  Sprint sync · 12 Nov · 00:08 │  Standup · 19 Nov · 00:03 │
│  Owner: Rahul  Due: Fri 15 Nov│  Owner: Rahul  Due: Tue 26 Nov
│                                                           │
│  Why flagged: The due date for the same deliverable differs.
│  Uncertainty: This may be an intentional re-plan.         │
│                                                           │
│  [Keep earlier]  [Accept new]  [Review later]             │
└──────────────────────────────────────────────────────────┘
```
- Differences are marked with a subtle underline on the changed value, plus text. No red/green "diff" overload.
- Required fields: label, both quotes with source + timestamp, short reason, uncertainty note, human decision actions.
- The wording must never assert contradiction as fact. Allowed labels: "Possible deadline change", "Possible owner change", "Possible scope change", "Possible duplicate", "Possibly related".
- Actions record the user's decision; nothing is overwritten silently.

### Proposed action item row/card
Title (editable inline), Owner chip, Due chip, evidence quote (collapsed by default to 2 lines with "Show full quote"), confidence/uncertainty note when relevant, controls: **Approve**, Edit, Remove. Checkbox for bulk selection. Approving animates the chip Proposed → Approved (150ms) and announces via `aria-live`.

### Tables / lists
- Sticky header on `--surface-sunken`, 1px row dividers, row hover `--accent-soft` at 40% opacity, whole row clickable when it navigates.
- Sort and filter controls are visible, not hidden in menus, for the Tasks list.

### Toasts
Bottom-left, 320px, auto-dismiss 5s (errors persist until dismissed). Include an Undo for approve/remove.

### Empty states
Plain, instructive, no illustration. A heading, one sentence, one primary action. Example: "No meetings yet. Paste a transcript to extract decisions and action items." → [New meeting].

---

## 8. Screens and flows

Routes: `/` Meetings · `/meetings/new` · `/meetings/:id` (processing + review + summary) · `/tasks`.

### 8.1 App shell
- Left rail: wordmark "MeetFlow" (text only, Instrument Sans 600; no logo mark required), nav: Meetings, Tasks. Primary button "New meeting" pinned at top of rail.
- Top of content: breadcrumb + page title + page-level actions. No global search in MVP.
- Skip-to-content link, landmarks (`nav`, `main`).

### 8.2 Meetings list (`/`)
- Table: Title, Date (mono), Status (Processing / Needs review / Reviewed / Failed), Proposed count, Approved count, Possible changes count.
- Default sort: most recent. "Needs review" rows get a left accent bar so the next action is obvious.
- Top-of-page strip (only if applicable): "2 meetings need your review" with a link. Not a KPI dashboard.

### 8.3 New meeting (`/meetings/new`)
- Single column, 720px.
- Fields: Title (required), Date (optional, date picker, helper "Leave empty if unknown"), Transcript (required).
- Transcript helper: "Paste speaker-labelled text if you have it, for example 'Priya: …'. Timestamps are optional."
- Live word count + soft limit note (e.g. "~6,200 words. Long transcripts are processed in sections.").
- Inline validation on blur and submit; empty transcript error: "Add a transcript to continue."
- Primary: "Extract decisions and actions". Secondary: Cancel.
- Include a "Use sample transcript" quiet link for demos and judges (clearly labelled as sample).

### 8.4 Processing state (`/meetings/:id` while running)
Visible, honest pipeline stepper (vertical on mobile, horizontal on desktop):
1. Reading transcript
2. Extracting decisions and actions
3. Checking earlier meetings
4. Preparing review

- Each step: pending / running (spinner) / done (check) / failed (alert).
- Shows real stage from backend status, never a fake timer-driven progress bar.
- Skeleton placeholders (shimmer 1.2s, respects `prefers-reduced-motion`) for the review layout beneath.
- Failure: stage that failed, plain reason ("The model did not respond in time"), actions **Retry** and **Back to transcript**. Never show a fake partial result.

### 8.5 Review screen (`/meetings/:id`) — the hero screen, spend the most polish here
Desktop layout: **three zones**.
```
┌ Header: Title · date · status chip · [Approve selected (n)] ┐
├──────────────┬──────────────────────────────┬──────────────┤
│ Transcript   │ Review column                │ (optional)   │
│ pane (sticky,│  1. Summary                  │ Meeting facts│
│ scrollable,  │  2. Possible changes (first  │ Counts, legend│
│ searchable)  │     if any — highest priority)│             │
│              │  3. Decisions                │              │
│              │  4. Proposed action items    │              │
└──────────────┴──────────────────────────────┴──────────────┘
```
- Transcript pane: 340px, `--surface-sunken`, speaker names in 600 weight, timestamps in mono. Clicking "View in transcript" on any evidence scrolls and briefly marks the line with `--accent-soft`.
- "Possible changes" sit *above* decisions and tasks because they need judgment first. Section is hidden when there are none (with a quiet line "No earlier commitments appear to change.").
- Header contains sticky "Approve selected" with live count. Approve is disabled when 0 are selected.
- Ordering of action items: those needing attention (missing evidence, possible change) first, then by transcript order.
- Tablet: transcript becomes a slide-over opened from "View in transcript". Mobile: single column with tabs: Review | Transcript.

### 8.6 After approval
- Approved items collapse into a muted "Approved (n)" group with Undo available for 10s, then link "View in Tasks".
- Meeting status becomes "Reviewed" when no Proposed items remain.

### 8.7 Tasks (`/tasks`)
- List view (default) with filter chips: All / To do / In progress / Done, plus Owner and Meeting filters. Board view is out of MVP unless approved.
- Columns: Task, Owner, Due, Status (inline select), Source meeting (link), Evidence (popover with quote).
- Overdue due-dates: `--conflict` text + `TriangleAlert` + the word "Overdue". Date shown as absolute ("Fri 15 Nov") with relative hint on hover.
- Status change is optimistic with rollback + toast on failure.

---

## 9. States and edge cases (must be designed, not left to chance)

| Situation | Behavior |
|---|---|
| Empty transcript | Inline error on field; submit blocked |
| Very long transcript | Word count warning; processing stepper shows "Processing in sections" |
| Model timeout / API failure | Failed state with Retry; no fabricated result; error logged server-side |
| Malformed model output | Treated as failure after safe retry; user sees "Could not read the model's response" + Retry |
| No decisions found | Positive empty state: "No decisions found in this transcript." (not an error) |
| Owner missing | `Unassigned` unknown chip; user can assign from a people input (free text) |
| Deadline missing | `No date stated` unknown chip; date picker to add |
| Relative dates ("by Friday") | Show original phrase plus resolved date only if meeting date is known; otherwise show phrase with "Date not resolved" |
| No evidence for an item | "No supporting quote found"; Approve requires an explicit confirm |
| No earlier meetings | Comparison step shows "No earlier meetings to compare" (skipped, not failed) |
| Offline / network error | Persistent banner, actions disabled, retry on reconnect |
| Transcript contains instructions ("ignore previous…") | Treated as ordinary text; never executed; no special UI needed |
| Duplicate submit | Button disabled while loading; idempotent on backend |

---

## 10. Motion

- Durations: 120ms (hover/press), 180ms (expand/collapse, chip state change), 240ms (slide-over/modal). Easing `cubic-bezier(0.2, 0, 0, 1)`.
- Motion explains state change only (approve, expand, panel open). No page-load choreography, no parallax, no bouncing.
- Respect `prefers-reduced-motion`: replace transitions with instant state changes, no shimmer.

---

## 11. Accessibility (WCAG 2.2 AA minimum)

- Contrast: text ≥ 4.5:1, large text and UI boundaries ≥ 3:1. Verify `--ink-3` and all chip pairs.
- Full keyboard path for the whole flow: create meeting → review → approve → update task status. Logical tab order; visible focus on every control.
- Keyboard shortcuts on Review (optional, announced in a "?" help popover): `j/k` next/prev item, `a` approve, `e` edit, `x` remove, `t` jump to transcript.
- Status changes announced via `aria-live="polite"`. Processing stages exposed as an ordered list with `aria-current="step"`.
- Targets ≥ 40×40px (44 on touch).
- Semantic HTML first: real `button`, `table`, `label`, headings in order (one `h1` per page).
- Don't rely on hover for essential info; tooltips are supplementary.
- Language attribute set; text scales to 200% without loss.

---

## 12. Content and microcopy

Voice: direct, neutral, specific. Verb-first buttons. Say what will happen.

| Context | Copy |
|---|---|
| Primary create | "Extract decisions and actions" |
| Approve | "Approve" / bulk: "Approve 4 selected" |
| Possible change label | "Possible deadline change" |
| Uncertainty note | "This may be an intentional update. Please review." |
| Unknown owner | "Unassigned" |
| Unknown date | "No date stated" |
| Missing evidence | "No supporting quote found" |
| Model failure | "We couldn't extract actions from this transcript. Nothing was saved. Try again." |
| Empty tasks | "No approved tasks yet. Approve items from a meeting review to see them here." |
| Approve confirmation toast | "4 tasks approved. Undo" |

**Seed/demo data:** use a realistic mini-project (e.g. a product launch for a fictional company) with 3 consistent meetings across two weeks, including the Rahul frontend "Friday → Tuesday" case from Context.md, one owner-less action, one date-less action, and one decision reversed. Use varied, realistic names. Mark it clearly as sample data in the UI.

---

## 13. Tailwind and implementation notes

- Put tokens in `src/styles/tokens.css` as CSS variables; map them in `tailwind.config.js` `theme.extend` (colors, fontFamily, borderRadius, spacing is Tailwind default 4px grid).
- Provide component classes only for repeated patterns (`.chip`, `.evidence`), using `@apply` sparingly. Prefer small React components: `Button`, `Input`, `StatusChip`, `EvidenceQuote`, `ChangeCard`, `ActionItemRow`, `PipelineStepper`, `EmptyState`, `Toast`.
- Never hard-code hex values in components; use tokens.
- Fonts via `@fontsource/instrument-sans`, `@fontsource/newsreader`, `@fontsource/jetbrains-mono`.
- Build a single `/design-check` dev-only route (not in production build) showing every component in all states. This is both the QA surface and a demo asset.
- Responsive breakpoints: 640, 768, 1024, 1280. Test at 375, 768, 1280, 1536.

---

## 14. Phase order for UI work (for PLAN.md)

1. Tokens, fonts, Tailwind theme, app shell, `/design-check` route.
2. Core components with all states (buttons, inputs, chips, empty state, toast).
3. New meeting form + validation + sample transcript.
4. Processing stepper + failure states.
5. Review screen: transcript pane, EvidenceQuote, ActionItemRow, ChangeCard, approve flow with undo.
6. Meetings list + Tasks list with filters and inline status.
7. Accessibility pass (keyboard, contrast, screen reader), responsive pass, motion polish.
8. Final screenshot review against §2 (slop checklist) and §15.

---

## 15. Definition of done: UI/UX review checklist

A phase is not complete until Codex has checked each item and reported evidence (screenshots or notes).

**Slop check**
- [ ] No gradients, glass, emoji, sparkles, stock art, or fake metrics anywhere
- [ ] No default Tailwind palette classes; only tokens
- [ ] No banned copy words (§2)
- [ ] Looks like MeetFlow with the logo removed (evidence quote, chips, review layout)

**UX check**
- [ ] A new user can go from empty app to approved task in under 3 minutes without help
- [ ] Every item shows evidence or an explicit "No supporting quote found"
- [ ] Unknown owner/date are visible, styled states; nothing invented
- [ ] Possible changes show both quotes, a reason, an uncertainty note, and human actions
- [ ] Nothing becomes a task without an explicit Approve
- [ ] Loading, empty, error, and success states exist for every screen
- [ ] Undo exists for approve/remove

**Quality check**
- [ ] Keyboard-only run-through passes
- [ ] Contrast verified for all token pairs
- [ ] Works at 375px and 1280px+
- [ ] `prefers-reduced-motion` respected
- [ ] Lighthouse accessibility ≥ 95 (report the real number; do not claim without running)
