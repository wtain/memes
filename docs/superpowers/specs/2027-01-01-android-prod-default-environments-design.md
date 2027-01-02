# Android: default to the production servers (#354)

Status: implementation

## Intent

A fresh install of the release app points at production. The dev servers are for the owner: the debug app ships them.
An existing release install keeps the server it is on.

## Approaches

- **One `BuildConfig.DEBUG` branch over two lists (picked).** Both lists are plain values, so the JVM tests (which run
  on the debug variant only) can check the release one.
- **Per-build-type source sets** (`src/debug`, `src/release`). Keeps the dev address out of the release APK, but the
  release list is then not unit-testable, and the upgrade step below needs the old dev list in release anyway.

## Design

**Built-in lists** (`data/model/Environment.kt`)

| Build | Entries (first is selected) | Ids |
|---|---|---|
| release | General, IT, Metal at `https://<env>.ramiz.fyi` | `prod-general`, `prod-it`, `prod-metal` |
| debug | General, IT, Metal dev servers (unchanged) | `builtin-general`, `builtin-it`, `builtin-metal` |

`UrlProvider`'s initial address comes from the first built-in entry; the second hard-coded value goes.

**Upgrade (release only).** A one-time DataStore migration, so it runs before anything reads the environment list.

- An install is *existing* if a list or a selection is stored, or the app was first installed before 2027-01-03 and has
  been updated since (`firstInstallTime != lastUpdateTime`). The last check covers people who never edited or picked
  anything; the cutoff is needed because "Clear storage" keeps both times. This departs from the issue's "installs that
  never edited the list get the new defaults at once" (decision B).
- Fresh install: nothing to do, it gets the release defaults.
- Existing install: the stored list (or, if none was stored, the three old dev entries) is kept. The three prod entries
  are added in front. The selection stays; with none stored it is written as `builtin-general`.
- The old dev entries become ordinary entries: editable and deletable. They keep their names (the name is also the
  gallery folder for saved memes); the list tells them from the prod entries by the address.
- It runs once, recorded by a marker, so a deleted entry does not come back. Sessions and album-sync history are keyed
  by environment id and are untouched.

**Unreachable screen.** It stays hidden only for the dev ids in the debug app. Prod entries show it, and so do the old dev
entries on an upgraded release install, which are now ordinary entries.

**Tests and docs.** Unit tests for both lists, the upgrade cases and the unreachable screen; `AndroidClient/README.md`.
`EnvironmentRepositoryTest` and `EnvironmentManagerScreenTest` run on the debug list, which is unchanged.

## Not in scope

Guest access on prod, and the Google Android OAuth client for the release key (an operator step,
`deploy/prod/README.md`, "Google sign-in").
