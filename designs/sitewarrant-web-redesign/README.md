# SiteWarrant web redesign — three directions

**Accepted: Console (direction 2), implemented in PR #28 (`feat/web-console-redesign`).** The shell
(sidebar, top bar) and the shadcn primitives in `web/app/components/` grew from that artboard; the
other two directions are kept here as the record of what was considered and why not.

Three static mockups of the **stored report page** (`/audits/[id]`), drawn in OpenPencil.
The report page was chosen as the canvas because it is the page the interface spends its time on
and the one that has to read well: header, summary, grouped findings, evidence.

All three use shadcn/ui conventions — Inter, zinc neutrals (`#18181b` / `#71717a` / `#e4e4e7`),
8–12 px radii, hairline borders, soft severity badges — and differ in structure, density and
navigation, not in palette. Each is a direction for the whole app, not a one-page skin.

| # | File | Direction | Structure |
| --- | --- | --- | --- |
| 1 | `01-air.png` | **Air** | Top navigation, one 1140 px column, KPI cards, tabs, one card per root cause |
| 2 | `02-console.png` | **Console** | Left app sidebar (green accent), KPI grid, findings + sticky run panel on the right |
| 3 | `03-reading.png` | **Reading** | Minimal top bar, summary rail on the left, 700 px article with hairline-separated findings |

## 1 · Air — the card ledger

Shadcn surface: `Card` (KPI, root cause), `Badge` (severity, category, rule), `Tabs` (category
filter), `Button` (outline + primary), `Separator`, `Breadcrumb`, `Input` (search in the top bar).

Reads top-down, one idea per card, the calmest of the three. The KPI row answers "how bad is it"
before the first finding, and every finding repeats the same block (title + rule chip, summary,
fix, collapsed evidence), so scanning a report is pattern matching rather than reading.
Cost: the simplest to build — the existing page already has this hierarchy, only the visuals move.

## 2 · Console — the operations view

Shadcn surface: `Sidebar`, `Card`, `Badge`, `Button`, `Progress` (severity and score bars),
`Checkbox` (category filter), `Separator`, `Breadcrumb`, `Avatar`.

Puts the run's facts next to the findings: severity, direction scores, tokens, cost, agent hash
stay visible while the report scrolls, and the category filter is a control rather than a row of
links. Densest of the three and the best fit for repeated triage; it needs a sidebar shell that the
other pages (sites, runs, dashboard) then share.

## 3 · Reading — the document

Shadcn surface: `Card` only for the summary rail, `Badge` for rule ids, `Button`, `Separator`,
`Breadcrumb`; the findings themselves are typography, not cards.

The rail holds the verdict (14 findings, severity, root causes, scores, run facts) and the article
holds the report. Findings are separated by hairlines instead of card borders, body text is 13.5 px
with a 22 px line height, and the measure is capped at 700 px. The quietest and the fastest to read
top to bottom; the rail does the work a dashboard would, without a second column of cards.

## Content

The numbers come from the fixture report (`evals/audits/2026-11-15-fixture.json`) and the rule
catalogue: 14 findings, 1 blocker / 6 major / 5 minor / 2 info, 3 root causes, 5 duplicates merged,
direction scores a11y 30, SEO 82, UI 74, UX 68. Findings are shown for `docs.python.org` so the
mockups look like a real run rather than a template.

## Files

- `sitewarrant-web-redesign.fig` — the OpenPencil document with the three artboards (x = 0, 1560, 3120).
- `01-air.png`, `02-console.png`, `03-reading.png` — 2304 px wide exports (1440 px at 1.6×).

The generator (`build.py`, its `args-*.json` and `blank.html`) is not part of this archive: it needs
the OpenPencil CLI to run and is a one-off tool, not a reproducible build of the app.

The screenshots are static: nothing is interactive, and the sticky rail in Console/Reading is drawn
as if at the top of the scroll.
