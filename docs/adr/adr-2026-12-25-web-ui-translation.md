# ADR 2026-12-25: The web UI is translated by our own small module, not by a library

STATUS: PROPOSED

Related: `docs/superpowers/specs/2026-12-25-web-ui-i18n-design.md` (the design this records the key trade-off of).

## Context

The web UI gets a second language, Russian, next to English. Only the screens an ordinary user sees are translated.
There is no translation setup today: English text is written directly into the components. The need is narrow: two
languages, translations written and reviewed in this repository, plurals, placeholders and date and number formats.

## Decision

Write a small module in `Frontend/memes-frontend/src/i18n/`, with no new dependency: one typed message catalog per
language, a `t(key, params)` function from a React hook, and `Intl.PluralRules`, `Intl.NumberFormat` and
`Intl.DateTimeFormat` for language rules. The Russian catalog is typed against the English one, so a missing or extra
key fails `tsc -b`.

## Alternatives considered

1. **`react-i18next`**: plurals, placeholders, rich text, namespaces and lazy loading already solved, and translator
   tooling works with its JSON files. It adds two dependencies, and catching a missing translation takes extra setup.
   Rejected for now: none of what it adds beyond our need is used yet. This is the fallback (see the exit gate).
2. **An extraction tool (Lingui or similar)**: English stays in the components and a tool builds the catalogs. It adds a
   build step next to the React Compiler's Babel pass and more tooling. Rejected: hard to justify for two languages.

## Consequences

- We own the code for lookup, placeholders and plural selection.
- Text typed directly into a component is not caught by the type check. A render test of the translated screens covers
  this (see the design).
- To keep leaving cheap, the call shape is the one `react-i18next` uses (`t("search.placeholder")`, `count` for
  plurals), with dotted string keys. A migration replaces the module and converts the catalogs; call sites stay close to
  unchanged.

## Exit gate: when to reconsider in favor of `react-i18next`

Reconsider, and write a follow-up ADR with the outcome, when **any one** of these happens:

1. A third UI language is asked for (Spanish is the likely one: the taxonomy already has Spanish labels).
2. Someone who does not edit this code needs to edit translations, or a translation service needs standard files.
3. The module needs a feature the library already has: plurals that depend on two numbers, gender or context variants,
   markup inside a translated string that splitting the message into parts cannot express, or loading a catalog on demand.
4. The module's own code (catalogs and tests excluded) grows past about 200 lines.
5. A bug in our plural, placeholder or fallback handling reaches users a second time.

Not a trigger on its own: more keys in the two existing languages, for example when contributor or admin screens are
translated later.
