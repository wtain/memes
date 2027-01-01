# Review: Android production default environments (#354)

Spec: `../specs/2027-01-01-android-prod-default-environments-design.md`. Self-review by the implementer, no independent reviewer.

## Checked

- Lists, ids, initial base URL and unreachable screen match the spec.
- The migration is a DataStore `DataMigration`, so it precedes every read, including `restoreSelectedBaseUrl` at startup.
- No main code outside `Environment.kt` and `UnreachableScreen.kt` depends on the `builtin-*` ids.
- `testDebugUnitTest` (717 passed), `assembleDebug`, `assembleRelease`, `compileDebugAndroidTestKotlin`.
- The three prod hosts answer `/api/diagnostics/capabilities` with `stage: prod`.

## Deviations

- `EnvironmentRepositoryTest` and `EnvironmentManagerScreenTest` needed no change: they run on the debug variant, whose
  list is unchanged.

## Open

- Not run on a device or emulator (no system image on the workstation): the upgrade of an installed release app, and
  Google sign-in against prod from the release build.
