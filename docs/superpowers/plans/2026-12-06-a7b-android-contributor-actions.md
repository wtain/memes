# A7b Android contributor actions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **Draft status:** written 2026-12-06 before A3, A4 and A6 landed. Before Task 1, re-read `AndroidClient/CLAUDE.md`,
> `data/auth/`, `data/capabilities/`, `data/sync/SyncEngine.kt`, `data/repository/BatchUploader.kt`, `ui/NavGraph.kt`, `ui/drawer/AppDrawer.kt`, the A7a review
> (`docs/superpowers/reviews/2026-12-04-a7a-android-sign-in-review.md`) and the backend contracts in `backend_api.md` for capabilities
> (A3), contributions (A4, A5) and uploads (A6). Fix any name this plan uses that has moved.

**Goal:** A signed-in contributor on a prod environment suggests a note or a flag from the meme screen, follows them in "My suggestions",
and the album sync uploads to prod as contribution uploads. The A7a carry-over list is closed, and the account is visible in the drawer.

**Architecture:** Capabilities carry the role and role-aware feature flags (A3); `FeatureVisibility` mirrors the web entries. A Retrofit
`ContributionsApi` plus a repository feed three small screens or sheets. The sync uploader chooses `/api/contributions/uploads` when the
synced environment is prod. The carry-over fixes are small and listed as tasks 1 and 2.

**Tech Stack:** Kotlin, Hilt, Retrofit/OkHttp, Compose, DataStore, JUnit/MockK; DTOs generated from `shared/schemas/`.

**Spec:** `docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md` (6.4, 7, 11 Android). A7a plan:
`docs/superpowers/plans/2026-12-04-a7a-android-sign-in.md`.

## Global Constraints

- Bearer tokens go only to the host of the environment they were issued for and only over https (A7a); every new call goes through the same
  interceptor and API client. No token, ID token, nonce, email, note text or file name in any log line (logcat included) or metric.
- Built-in LAN environments (dev) never show sign in or contributor actions. A prod environment is one whose capabilities say
  `stage: "prod"`; `FeatureVisibility` shows a role-gated feature only when the capability flag is true (missing capabilities hide it).
- Contributor copy: "Suggest a note", "Suggest a flag", "My suggestions"; hints exactly as the web: "You already suggested a note. Sending again
  replaces it.", "It may already be under review.", "The meme will leave the site with a later update." (accepted flag).
- Upload to prod: files go to `POST /api/contributions/uploads` in batches of at most 50 (the existing batch setting 1..50) with the
  per-file `index` contract unchanged; 429 `daily_cap` is a terminal, non-retried state ("Daily upload limit reached. Try again tomorrow.").
- Android checks before each commit: `.\gradlew :app:testDebugUnitTest --no-daemon` and `.\gradlew assembleDebug` (JAVA_HOME = Android Studio JBR);
  if a ViewModel constructor changes, grep `src/test` and `src/androidTest` for its uses (AndroidClient/CLAUDE.md). DTOs regenerate with
  `python AndroidClient/scripts/generate_dtos.py`.

## Review Focus

1. The capabilities load fails on a non-built-in environment (the phone cannot reach it): the app shows "Can't reach the server" with a retry,
   **not** every screen (today `FeatureVisibility(null)` shows everything). Built-in dev environments keep the old behaviour. Pinned in Task 2.
2. A contributor is demoted or disabled on the server while the app holds a token: the next call returns 401, the token is cleared, the
   contributor actions disappear and sign in shows. Pinned in Task 3.
3. A note sent while offline or with a 5xx: the dialog keeps the text and shows a retry; nothing is queued silently. Pinned in Task 4.
4. Album sync pointed at a prod environment with a user (not contributor) session: the upload is refused with 404 from the server and the
   app shows "Your account cannot upload." not an endless retry. Pinned in Task 5.
5. The environment is deleted or its base URL edited: its session record is deleted too and no token is ever sent to the new host (A7a M-3).
   Pinned in Task 1.

---

### Task 1: A7a carry-over (small fixes)

**Files:**
- Modify: `data/auth/AuthRepository.kt`, `data/auth/SessionStore.kt`, `data/auth/AuthInterceptor.kt`, `data/repository/EnvironmentRepository.kt`,
  `ui/auth/` (gate and sign-in texts), `ui/NavGraph.kt`, `data/sync/` upload client wiring
- Test: the corresponding `src/test` files plus `ui/auth` tests

**Interfaces:** each item below is one behaviour with one test; the numbering is the A7a review's table.
- M-2: on app start and on environment switch, a `browse` environment with a stored token calls `GET /api/auth/me`; a `null` user clears the token.
- M-3: deleting an environment or changing its base URL deletes its session record (`SessionStore.clear(environmentId)`).
- T2: `AuthRepository.state` re-emits `SignedOut` when the stored `expiresAt` passes while collected (a timer on the nearest expiry).
- T3: the album-sync upload client sends the bearer for the synced environment's host (same host-scoped rule).
- T4: Back is intercepted while the sign-in gate shows (`BackHandler` that leaves the app, never pops the hidden stack).
- M5: no one-frame gate flash when capabilities switch from `closed` to `browse` (derive the gate from one state holder).
- M6: the "for invited users" text only shows when `anonymousAccess == closed`.
- P11: the token exchange rejects a redirect (OkHttp `followRedirects(false)` on the auth client) and treats it as a failure.

- [ ] **Step 1: Failing tests:** one per item above, named after it (`m2_browseModeRevokedSessionClearsToken`, ...).
- [ ] **Step 2: Run** `.\gradlew :app:testDebugUnitTest --no-daemon` - FAIL on the new tests.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.\gradlew :app:testDebugUnitTest --no-daemon` and `.\gradlew assembleDebug` - PASS.
- [ ] **Step 5: Commit** `fix(android): A7a carry-over (session refresh, cleanup, expiry, redirects, gate polish)`.

### Task 2: Capabilities with role, feature entries, unreachable screen, drawer account row

**Files:**
- Modify: `shared/` DTO regeneration (`CapabilitiesResponse.role`, `features.contribute`, `features.managePeople`, `features.uploads` per caller),
  `data/capabilities/CapabilitiesRepository.kt`, `data/capabilities/FeatureVisibility.kt`, `ui/drawer/AppDrawer.kt`, `ui/NavGraph.kt`
- Create: `ui/capabilities/UnreachableScreen.kt`, `ui/drawer/DrawerAccountRow.kt`
- Test: `FeatureVisibilityTest`, `CapabilitiesRepositoryTest`, `ui/drawer` tests, `UnreachableScreenTest`

**Interfaces:**
- `FeatureVisibility` gains `val contribute: Boolean` (prod and `features.contribute == true`) and `val uploadToProd: Boolean` (prod and
  `features.uploads == true`); `FeatureVisibility(null)` keeps showing everything **only for built-in dev environments**; for any other
  environment `CapabilitiesRepository.state` is `Loading | Ready(capabilities) | Failed`, and `Failed` renders `UnreachableScreen` ("Can't
  reach the server." + "Try again") in place of the app content.
- `DrawerAccountRow(auth: AuthState, onSignOut: () -> Unit, onSignIn: () -> Unit)` at the top of the drawer: "Signed in as <name> (<role>)" and
  "Sign out", or "Not signed in" and "Sign in"; hidden for built-in dev environments.

- [ ] **Step 1: Failing tests:** each flag per role (user: both false; contributor: both true when the capability says so); a missing
  `features.contribute` hides it; `Failed` on a custom environment shows the unreachable screen and retry reloads; a built-in dev environment never does;
  the drawer row for signed in, signed out and dev (Review Focus 1).
- [ ] **Step 2: Run** `.\gradlew :app:testDebugUnitTest --no-daemon` - FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.\gradlew :app:testDebugUnitTest --no-daemon` and `.\gradlew assembleDebug` - PASS.
- [ ] **Step 5: Commit** `feat(android): role-aware capabilities, unreachable screen, account row in the drawer`.

### Task 3: Contributions API and repository

**Files:**
- Create: `data/contributions/ContributionsApi.kt`, `data/contributions/ContributionsRepository.kt`, `di/ContributionsModule.kt`
- Test: `data/contributions/ContributionsRepositoryTest.kt`

**Interfaces:**
- `ContributionsApi` (Retrofit, DTOs from `shared/schemas/contributions.schema.json`): `postNote(NoteRequest)`, `postFlag(FlagRequest)`,
  `withdraw(id)`, `mine(kind, cursor, limit)`, `context(imageId)`.
- `ContributionsRepository`: `suspend fun suggestNote(imageId: String, text: String): Outcome`, `suggestFlag(imageId, reason, comment, duplicateOf):
  Outcome`, `withdraw(id): Outcome`, `mine(kind: Kind?): Flow<PagingData<Contribution>>` or a manual page loader (match the app's existing
  list style), `context(imageId): ContributionContext`. `Outcome` = `Ok(contribution) | Refused(code) | NetworkError | SignedOut`; a 401
  clears the environment's token through `AuthRepository` (Review Focus 2).

- [ ] **Step 1: Failing tests:** each call's request body and path; every server error code maps to its `Refused(code)`; 401 -> `SignedOut` and
  the token is cleared; 5xx and IOException -> `NetworkError`; no note text in a log (a `Log` shadow captures output).
- [ ] **Step 2: Run** `.\gradlew :app:testDebugUnitTest --no-daemon` - FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the unit tests and `assembleDebug` - PASS.
- [ ] **Step 5: Commit** `feat(android): contributions API and repository`.

### Task 4: Meme screen actions and "My suggestions"

**Files:**
- Create: `ui/detail/SuggestNoteSheet.kt`, `ui/detail/SuggestFlagSheet.kt`, `ui/suggestions/MySuggestionsScreen.kt`, `ui/suggestions/MySuggestionsViewModel.kt`
- Modify: `ui/detail/MemeDetailScreen.kt` and its ViewModel (the two actions when `contribute` is visible), `ui/NavGraph.kt` (route `suggestions`, whitelisted for
  nothing else), `ui/drawer/AppDrawer.kt` (entry "My suggestions" when `contribute`)
- Test: `ui/detail` and `ui/suggestions` ViewModel tests; Compose tests under `androidTest/` for the sheets

**Interfaces:**
- Note sheet: text field prefilled from `context.note`, counter, "Send suggestion", the replace hint when `pendingNote != null`; on `NetworkError` it keeps the text
  and shows "Couldn't send. Try again." (Review Focus 3). Flag sheet: the five reasons (same labels as the web), comment, and for "Duplicate" a field for the other meme's
  address or id (parse the id from a `/memes/<id>` link). My suggestions: list with state chips and text labels, "Withdraw" on waiting rows with its hint, and the
  accepted-flag hint. All server text is rendered as plain text.

- [ ] **Step 1: Failing tests:** ViewModels: state per outcome, hints per state, withdraw flow; the actions are absent when `contribute` is false; the duplicate id parser.
- [ ] **Step 2: Run** `.\gradlew :app:testDebugUnitTest --no-daemon` - FAIL.
- [ ] **Step 3: Implement**; add `@Preview`s next to the screens as the app does.
- [ ] **Step 4: Run** the unit tests, `assembleDebug`, and `.\gradlew compileDebugAndroidTestKotlin` - PASS.
- [ ] **Step 5: Commit** `feat(android): suggest a note or flag and My suggestions`.

### Task 5: Album sync uploads to prod

**Files:**
- Modify: `data/repository/BatchUploader.kt` (path chosen by the synced environment's capabilities), `data/sync/ResponseMapper.kt` and `SyncState.kt`
  (`SyncError.DAILY_CAP`, `SyncError.NOT_ALLOWED`), `data/sync/SyncNotificationMapper.kt`, `ui/sync/SyncMappers.kt` (texts), `AndroidClient/CLAUDE.md` (the sync section)
- Test: `data/sync` tests (engine with a fake uploader), `ui/sync/SyncMappersTest`

**Interfaces:**
- The uploader asks `CapabilitiesRepository` for the synced environment: `features.uploads == true` and `stage == "prod"` -> `/api/contributions/uploads`
  with that environment's bearer; otherwise the existing `/api/uploads`. A 404 from the prod route -> `Failed(NOT_ALLOWED)` ("Your account cannot upload."; not retried,
  Review Focus 4); 429 `daily_cap` -> `Failed(DAILY_CAP)` (not retried); 507 `inbox_full` -> `Failed(SERVER)`; 401 -> signed out and the run stops with `Failed(SIGNED_OUT)`.
  `duplicate` per file keeps meaning "already on the server".

- [ ] **Step 1: Failing tests:** path choice for dev, prod contributor and prod user; each error mapping and that none of the new ones is auto-retried; the per-file index contract
  unchanged; the notification text for each new state.
- [ ] **Step 2: Run** `.\gradlew :app:testDebugUnitTest --no-daemon` - FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the unit tests and `assembleDebug` - PASS.
- [ ] **Step 5: Commit** `feat(android): album sync uploads to prod as contributions`.

### Task 6: Acceptance on a phone against the staging stack (owner checklist)

**Files:**
- Create: `docs/superpowers/reviews/2026-12-06-a7b-android-contributor-acceptance.md`
- Modify: `docs/superpowers/specs/2026-12-03-auth-and-roles/tracker.md`, `owner-checklist.md`

- [ ] **Step 1:** debug build installed (the update channel offers it), staging up, the phone signed in as a contributor and, in a second run, as a plain user.
- [ ] **Step 2: Check and record:** the drawer shows the account row; contributor sees Suggest a note, Suggest a flag, My suggestions; user sees none;
  a note round trip and a flag round trip show in My suggestions and, after the dev review and promote (A5), as accepted/not accepted; withdraw works;
  airplane mode while sending keeps the text; switching the environment to a dev one hides all of it; sync of a test album to the staging environment
  uploads as contribution uploads (A6 pull then shows them) and a plain user's sync says "Your account cannot upload."; with the stack down a custom
  environment shows "Can't reach the server."; logcat holds no token, email or note text.
- [ ] **Step 3: Commit** `docs(auth): A7b acceptance on a phone`.
