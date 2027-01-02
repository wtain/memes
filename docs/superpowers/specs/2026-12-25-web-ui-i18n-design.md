# Web UI in English and Russian

Status: done

Decision record: `docs/adr/adr-2026-12-25-web-ui-translation.md`

## Intent

Ordinary users of the web app can use it in Russian or English, and switch in the page header. Contributor and admin
work stays in English.

## Goals

- Everything an ordinary user sees in the web UI exists in English and Russian, including Reply, Trends and Statistics.
- A language switch in the header, on dev and prod.
- The first visit follows the browser's language; an explicit choice is remembered.

## Non-goals

- Filtering memes by their language. Search and ranking do not change.
- Contributor and admin screens and controls.
- Translating content: tags, concept names, meme descriptions and OCR text, news headlines, Reply explanations,
  user input.
- Backend, schema, database or Android changes.
- A language setting stored on the account. A language in the URL.

## Anti-goals

- A Russian screen with English interface text left on it.
- Choosing a language changes which memes are shown, or resets the page, the search or the scroll position.

## What is translated

The rule: text is translated when a user with role `user` or lower can see it, or would see it once Reply, Trends or
Statistics are released to users.

| Translated | Stays in English |
|---|---|
| Header: Home, the Find and Library groups and their user entries, account menu, sign in and out, role names | Upload, My suggestions, the Cleanup and Admin groups |
| Home, Search (with facets and "I didn't find it"), Explore, Recommendations, Trending memes | The Upload button on Home |
| Meme page and pop-up: view, copy, share, download, tags, popularity, save and impression figures, similar memes | Curator controls (profile editor, description note and feedback, flag, set popularity), comics controls, note and flag suggestions |
| Concepts list, concept page and pop-up | |
| Reply, Trends (all three pages and the calendar), Statistics | |
| Sign-in page, unreachable-server screen, loading, empty and error states, toasts | |

Accessible names, `title` tooltips and `alt` text on translated screens are translated too. A component shared with an
admin screen (card, modal, button labels) follows the chosen language there as well. The product name "Memes" and the
browser tab title stay as they are.

Server-provided text:

- Reply's emotion, intent, topic and similar value labels use `labels.ru` from the taxonomy the backend already serves.
  Their definitions (hover text) exist only in English and stay so.
- Raw error messages shown today (Trends, Trend history, Statistics) are replaced by a translated fixed message.
- A rejected Reply request shows a translated fixed message, as before; the server's validation details are not shown.
- Values the UI maps to words (popularity source names, roles) are translated in the UI; an unknown value is
  shown as received.

## Approaches

1. **Own small module** (chosen): typed catalogs, a hook, `Intl` for language rules. No dependency; we maintain it.
2. `react-i18next`: more solved for us, two dependencies, extra setup to catch missing text.
3. Extraction tool (Lingui): English stays in the code, more build tooling.

The reasons and the conditions for switching to `react-i18next` are in the decision record.

## Design

### Module: `Frontend/memes-frontend/src/i18n/`

- `en.ts` is the source catalog: dotted keys grouped by screen. `ru.ts` is typed against it, so a missing or extra key
  fails `tsc -b`. A plural entry holds the forms of its language (`one`/`other`; `one`/`few`/`many`/`other`), and a
  missing form fails the type check too. Placeholders are `{name}`.
- A provider holds the language; a hook returns `t(key, params)`, `lang`, `setLang` and number and date formatters bound
  to the language. `params.count` selects the plural form.
- Without a provider the language is English, so existing tests keep their expectations.
- Text must be read through the hook during render, never through a module-level lookup: module constants that hold text
  today (menu entries, toast texts, option lists, statistics cells) hold keys instead. This also keeps the React
  Compiler's memoization correct.
- Keys used to identify things (menu open state, React keys, flashing statistics cells) must not be the translated text.

### Choosing the language

- Saved choice in `localStorage` wins. Otherwise Russian when the browser's first preferred language starts with `ru`,
  else English. Storage that throws or holds an unknown value counts as no choice.
- Only an explicit click saves. `<html lang>` follows the current language.

### Switch

> Changed by [#356](https://github.com/wtain/memes/issues/356): the control is now one flag (the current language) that opens a dropdown.

A two-option control, `EN | RU`, at the right end of the header, left of the account menu, on every page that has the
header. The current one is marked (`aria-pressed`). The sign-in and unreachable screens have no header, so they show the
same control in a corner. Switching re-renders in place.

```
Home   Find ▾   Library ▾                      EN | RU    Name ▾
```

### Formats

Dates, times and "updated N ago" follow the chosen language, not the browser locale. So do the numbers in statistics,
trend counts and similarity figures. Other small counts (popularity, saves, impressions, trending gain, Search and Reply facet
counts) are shown as plain digits. Trend dates shown as the server's `YYYY-MM-DD` stay as they are.

## Checks

- Unit tests: language choice (saved, browser, bad storage), plural forms for 1, 2, 5, 11, 21, placeholders.
- The switch changes the header and the page without remounting it, and survives a reload.
- One Russian render test per translated screen, with Cyrillic fixture data: no Latin words remain outside an allow list
  (product names, "OCR", "Google"). This catches text typed directly into a component, which the type check cannot.
- `tsc -b`, `eslint` with 0 warnings, `vitest run`.
- A live visual check of the main screens in Russian at desktop and narrow width, because Russian text is longer.

## Calls made while writing (check these)

- The Russian wording is written during implementation; the owner reviews `ru.ts`.
- The switch on the sign-in and unreachable screens.
- Error details handling under "Server-provided text".
- The exit-gate thresholds in the decision record.

## Left to the builder

Key names and catalog file layout, the split into tasks and pull requests, and the Latin-word allow list.

## Open items

Merged in PR #323. What was still open then:

### Before Trends is released to users

- Trend entity type labels are shown as received (for example `PERSON`).
- The calendar week starts on Sunday in Russian too.

### Russian wording to check (`ru.ts`)

- "Сойдёт" (`reply.rating.acceptable`) sounds colloquial.
- "Как я понял ваше сообщение" says "I"; the app says "we" elsewhere. Suggested: "Как мы поняли ваше сообщение".
- A cluster is "Кластер" on meme cards and "Группы" on Statistics.
- Other suggestions: "Позиция" -> "Отношение"; "+{n} ещё" -> "ещё {n}"; "Номер" (concept id) -> "ID";
  "Вернуть исходное прочтение" -> "Сбросить правки"; "Последний успешный запуск" -> "Последнее обновление".

### Accepted gaps

- A toast keeps the old language if the language is switched while it is visible.
- Tag source names (Ollama, OCR, ...) are shown as received. Mapping them is a small follow-up.
- `ChipGroup` and `ValuePicker` follow the chosen language inside the English curator profile editor: they are shared
  components. Forcing English would need a prop.
- `AXIS_LABELS` duplicates the `reply.axis.*` keys.
- Tests: no page test switches language mid-page; the Reply switch test edits no filter or reading; no Russian
  assertions for the Reply reading, unavailable, edited and rating-failure states.

### Older problems found on the way, not fixed

- `app/router.tsx` has no `errorElement`, so a crash or an unknown address shows React Router's English error screen.
- `MemesList` shows "Nothing to show" during the first load in dev (StrictMode).
- The Concepts pages have no load-error state.
- `act()` warnings in test stderr.
