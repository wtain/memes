# Review: Web UI in English and Russian

Spec: `docs/superpowers/specs/2026-12-25-web-ui-i18n-design.md`

## What was reviewed

Branch `worktree-web-i18n`, all 8 tasks of the plan: a review per task (Task 8 by the final review), then a final review
of the whole branch. Verdict: ready to merge, no Critical or Important issues.

A live check against a stub backend covered home, statistics, the meme page, trending, trends and Reply in Russian at
desktop width, and home, Reply, the meme page and statistics at 375px.

## Fixed

- Per-task review findings, in the task or carried into the next one (placeholder parity and plural `{count}` checks,
  Russian tests awaiting loaded text, Russian wording, the description heading).
- The meme page tab row overflowed by 4px in Russian at 375px with the dev-only Curate tab: the Info tab is now "Инфо".
- The spec no longer lists run states among the translated values (no user screen shows them as words), and says which
  numbers follow the chosen language.
- The unused `common.memeCount` key is removed; the plural tests use `reply.found`.
- The spec's claim that Reply shows server validation details was wrong. The UI never did; the spec was corrected.
- A test name in `browsePages.russian.test` claimed more than it checked ("keeps its state"): renamed.
- Reply's "Show more" reused `trending.showMore`: both pages now use `common.showMore`.
- `stats.avgTags` dropped "average" in Russian: it now says "В среднем ...".
- The Reply degraded title "Упрощённое понимание." is now "Сообщение понято не полностью.".

## Not fixed, and why

- A toast keeps the old language if the language is switched while it is visible (2.5 to 6 s). Accepted.
- Popularity, saves, impressions, trending gain and facet counts are plain digits. They are small numbers.
- Tag source names (Ollama, OCR, ...) are shown as received: identifiers from data. Mapping them is a small follow-up.
- `ChipGroup` and `ValuePicker` follow the chosen language inside the English curator profile editor: they are shared
  components. Forcing English would need a prop.
- Test gaps: no page test switches language mid-page; the Reply switch test edits no filter or reading; no Russian
  assertions for the Reply reading, unavailable, edited and rating-failure states.
- Catalog tidiness and wording for the owner's `ru.ts` review: `AXIS_LABELS` duplicates `reply.axis.*`; the wording
  "Сойдёт".

## Intentionally ignored (pre-existing)

- `app/router.tsx` has no `errorElement`, so a crash shows React Router's English error screen.
- `MemesList` shows "Nothing to show" during the first load in dev (StrictMode).
- The Concepts pages have no load-error state.
- `act()` warnings in test stderr.

## Before Trends is released to users

- Trend entity type labels are shown as received (for example `PERSON`).
- The calendar week starts on Sunday in Russian too.
