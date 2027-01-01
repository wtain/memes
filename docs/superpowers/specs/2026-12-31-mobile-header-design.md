# One-row header on phones

Status: done

GitHub: #352. Related: `2026-11-18-ui-ux-audit.md` (header search and simpler navigation stay open).

## Problem

At 360 px the header took two rows for every role in both languages, three for a Russian admin. The nav and
the account block (language switch, name, role badge) need far more than the 328 px there are.

## Approaches

- **A. One menu button on narrow screens (chosen by the owner).** Fits every role and language and does not
  break when a label grows. One extra tap to reach a page.
- B. Keep the groups inline with smaller text. One tap, but a Russian admin had about 3 px to spare.
- C. Bottom navigation bar. A bigger change that overlaps the audit's navigation work.

## Design

Below 768 px (Tailwind `md`) the header is one row: Home, then at the right end Sign in (guest) or the
account initial (signed in), then the menu button.

- The menu holds every page group under its heading, About (guest) and the `EN | RU` switch. It scrolls when
  it is taller than the screen. It closes on Escape, an outside click and navigation.
  (Since [#356](https://github.com/wtain/memes/issues/356) the switch is one flag that opens a dropdown, upwards in this menu.)
- The account menu holds the display name, the role and Sign out.
- From 768 px up the header is as before. A long display name is truncated.
- The layout is chosen with `matchMedia`, so only one of the two is in the DOM.

768 px and not 640 px: the full Russian admin header needs about 720 px.

Not included: hiding the header on scroll, a bottom navigation bar.

## Tests

- `src/app/AppLayout.narrow.test.tsx`: behaviour of the narrow header (jsdom has no layout).
- `e2e/header.spec.ts` (Playwright, in Frontend CI): a real browser checks one row, no sideways scroll and
  menus inside the screen, for guest, user, contributor and admin, in both languages, at 360, 767 and 768 px.
