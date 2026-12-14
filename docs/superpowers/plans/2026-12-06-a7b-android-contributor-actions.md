# A7b Android contributor actions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **Draft status:** written 2026-12-06 before A3, A4 and A6 landed. Before Task 1, re-read `AndroidClient/CLAUDE.md`,
> `data/auth/`, `data/capabilities/`, `data/sync/SyncEngine.kt`, `data/repository/BatchUploader.kt`, `ui/NavGraph.kt`, `ui/drawer/AppDrawer.kt`, the A7a review
> (`docs/superpowers/reviews/2026-12-04-a7a-android-sign-in-review.md`) and the backend contracts in `backend_api.md` for capabilities
> (A3), contributions (A4, A5) and uploads (A6). Fix any name this plan uses that has moved.
> **Revalidated 2026-12-07 after A6** (head `444ee0a8`): see "Revalidation" below; its rulings supersede the task text where they differ.

## Revalidation (2026-12-07, after A6)

Checked against head `444ee0a8` (A1-A6 merged). Read-only; no code changed. Paths under `AndroidClient/app/src/main/java/com/memebrowser/app/`
are written without that prefix. Where a task text must change, the replacement is stated here and "supersedes Task N". The rulings below
win over the Global Constraints, the Review Focus and the tasks.

### (a) Names, signatures and conventions

| # | What the plan names | Verified current form | Correction |
|---|---|---|---|
| 1 | Task 2 "DTO regeneration (`CapabilitiesResponse.role`, `features.contribute`, `features.managePeople`, `features.uploads`)" | Already generated: `data/model/Models.kt:978-984` `CapabilitiesResponse(stage, environment, features, auth?, role: String? = null)`; `:76-88` `CapabilitiesFeatures(..., uploads: Boolean, ..., contribute: Boolean? = null, managePeople: Boolean? = null)`. Backend `Backend/app/api/diagnostics.py:119-133, 163-175`: features per caller, `role` = caller role (`anonymous\|user\|contributor\|admin`), dev answers every flag true and role `admin`, `Cache-Control: private, no-store` | No capabilities regeneration. Feature names are `contribute`, `uploads`, `managePeople` (not `people`) |
| 2 | `shared/schemas/contributions.schema.json` | No such file. One file per type: `contribution`, `contribution-context`, `contribution-note-request`, `contribution-flag-request`, `contribution-page` (`.schema.json`). Kotlin: `ContributionNoteRequest` (`Models.kt:204`), `ContributionFlagRequest` (196), `Contribution` (231-241), `ContributionPage` (790), `ContributionContext` (987-991); `UploadedFile.contribution_id` (714) | Use these; `Contribution.payload` and `.decision` are `JsonObject` (D13). Models.kt was last regenerated in `4ff5738a`, the newest schema commit: expect no diff (D22) |
| 3 | `FeatureVisibility` "~17, 26" | `data/capabilities/FeatureVisibility.kt:17` `shown(flag) = !prod && flag != false`, `:26` `showAlbumSync`, `:30` `ALL = FeatureVisibility(null)` | D2 |
| 4 | `CapabilitiesRepository.state` `Loading \| Ready \| Failed` | Does not exist. `data/capabilities/CapabilitiesRepository.kt`: cache per base URL for the process (33-36), `visibility` emits `ALL` then the answer (77-86), `capabilities: Flow<CapabilitiesResponse?>` (93-101), `auth` (104); a failure returns `ALL` and caches nothing (114-119), a 404 caches `ALL` (115); `invalidate(url)` (59-73) is a no-op once the cached answer says prod (60) and throttled to one per 10 s (131); its only caller is the 401 path (`di/NetworkModule.kt:86`) | D1, D3 |
| 5 | `ui/drawer/AppDrawer.kt`, `DrawerAccountRow(auth: AuthState, ...)` | The composable is `DrawerContent` in `ui/drawer/AppDrawer.kt` (called from `ui/search/SearchScreen.kt:133` and `ui/sync/SyncScreen.kt`); the account row of A7a lives in Settings: `AccountSection` (`ui/settings/SettingsScreen.kt:126`) over `AccountRow` (`ui/settings/SettingsViewModel.kt:27-34`) | D17 |
| 6 | A7a carry-over list (Task 1) | Current status per item in D16 (file:line there); M-1 (base-URL edit) already fixed in `data/repository/EnvironmentRepository.kt:73-88` | D16 |
| 7 | "the album-sync upload client sends the bearer" | `di/SyncModule.kt:95-115`: own OkHttp client per synced environment, no auth interceptor; `AuthInterceptor` reads the SELECTED environment id (`data/auth/AuthInterceptor.kt:57, 68`) | D6 |
| 8 | Upload path | `data/api/MemeApiService.kt:72-74` `@POST("api/uploads") uploadImages(...)`; parts streamed chunked (`data/repository/BatchUploader.kt:88-91, 126-152`); `detailOf` falls back to the raw body (154-165) | D5, D8 |
| 9 | Engine error handling | `data/sync/SyncEngine.kt:317-322` (429 -> `rateLimitWait`, 500 -> `isolate`/`rejectPoison`), 361-370 (wait 60 s, `MAX_CONSECUTIVE_429 = 10`, 519), 377-411 (a lone file failing 500 is rejected `server_error`), 444-454 (503 `INBOX_FULL_OR_UNWRITABLE`, 507 `DISK_LOW`, other 5xx retryable, every other 4xx incl. 401/404/413/422 `UNEXPECTED`) | D8 |
| 10 | "batches of at most 50" | Batch size is the tracker setting 1..50 (`data/tracker/TrackerSettingsStore.kt:52-55, 80`), read before every batch (`SyncEngine.kt:293-294`); tracked rows carry `sizeBytes` (`data/tracker/TrackedFileEntity.kt:23`). Prod: 10 files, 45 MiB = 47,185,920 bytes (`environments/settings.prod.yaml:54-58`, `Backend/app/contributions/constants.py:35-42`), edge `max_size 45MiB` with a bare 413 (`deploy/prod/edge/snippets.caddy:97-102`) | D7 |
| 11 | Contributions errors | `Backend/app/api/contributions.py:48-52` `STATUS_BY_CODE`; dev 409 `contributions_are_made_on_prod` (63-66); role refusal before validation: anonymous 401 `Not authenticated`, signed-in user 404 `Not Found` (`backend_api.md:137`); a malformed body/id is a 422 whose `detail` is a **list** (`Backend/app/error_handlers.py:26`); `mine`: `kind` note\|flag\|upload, `limit` 1..100 default 50 (`contributions.py:155-157`) | D4, D14 |
| 12 | Web texts to mirror | `Frontend/memes-frontend/src/contributions/messages.ts:7-48`, `SuggestNoteDialog.tsx:16-19, 39-41`, `SuggestFlagDialog.tsx:19, 57-61, 73`, `ContributeBar.tsx:44-46`, `pages/MySuggestionsPage.tsx:13-20, 72-100`, `contributions/parseMemeId.ts:1-10`, `upload/messages.ts:38-57`, `upload/batches.ts:5-35` | D10, D12, D15 |
| 13 | Manual upload screen | Route `upload` opened from the sync screen (`ui/NavGraph.kt:161, 167`) posts to the dev-only `/api/uploads`; `ui/upload/UploadViewModel.kt:101` logs a file name | D11 |
| 14 | `/memes/<id>` links | No deep link: the manifest has only MAIN/LAUNCHER (`AndroidManifest.xml:31-34`); `EXTERNAL_ROUTES = setOf("sync")` (`ui/NavGraph.kt:48`). The parser is for the flag sheet's duplicate field only | D15 |
| 15 | "a `Log` shadow captures output" | No Robolectric; `unitTests.isReturnDefaultValues = true` (`app/build.gradle.kts:102-104`) | `mockkStatic(android.util.Log::class)` with argument capture |
| 16 | Gradle env | The worktree has no `AndroidClient/local.properties` (git-ignored) | D20 |
| 17 | "debug build installed (the update channel offers it)" | `.github/workflows/android-release.yml:3-9, 36-46, 90-97`: tag bump and the `android-debug-v` pre-release only on push to `main`; version from the tag (`app/build.gradle.kts:25-26`), never bumped by hand | D21 |

### (b) Carry-over lessons from A2-A6

- A6 D1 (load-bearing for Android): a `failed[]` entry is only a permanent problem of that file; every transient or per-caller refusal is a
  request-level status with a fixed code. The engine must never turn a request-level answer into a per-file rejection (D8).
- A5 final fix (`548c63b0`): a row with a non-null `decision` is settled although its `status` stays `pending` on prod; it is neither
  replaced (no "replaces it" hint) nor withdrawable, and an identical suggestion after a decision is a new row, not `no_change` (D12).
- A6 D4/D19: uploads cannot be withdrawn (`409 not_withdrawable`); "My suggestions" shows them as "Upload" with file name and size, no
  Withdraw, no image (D12).
- Privacy (A4/A6): fixed codes only, never the server's free text on screen; no note text, comment, file name, sha256 or contribution id
  in a log line; server text (notes, comments, `fileName`) is untrusted and rendered as plain `Text`, never as links or HTML.
- Capabilities vary per caller (A3): any cache must be keyed by who asked (D1). The web reloads its features on sign-in; Android did not
  need to before A7b because no Android feature was role-gated.
- Hardcoded shapes break quietly: tests that construct a ViewModel in `src/androidTest` (`ui/detail/MemeDetailScreenTest.kt`) compile only
  with `compileDebugAndroidTestKotlin`; exhaustive `when` over `SyncError` (`ui/sync/SyncMappers.kt:128-145`) forces a text per new value.
- Generated types: commit only changed generated files; no schema change is expected in A7b (D22).
- Anything on a phone or the staging stack is the owner's (Task 6); agents never run `tools.staging` or `sync.*`, never read
  `environments/.env.*` or `deploy/staging/env/staging.env`, never bind a dev port.

### (c) Plan defects and rulings

Load-bearing (wrong = a feature that never shows, files lost or wrongly rejected, or a token or text leak): **D1, D8, D5, D6, D4, D7, D12,
D3**. The rest is correctness of edges, wording and docs.

- **D1 Capabilities are per caller; the cache is per base URL (supersedes Task 2 Interfaces).** The repository keeps the first answer for
  the process (`CapabilitiesRepository.kt:33-36, 109`) and `invalidate` does nothing once it says prod (60). The first load can even run
  before `SessionStore` has loaded (`peek` returns nothing), so a signed-in contributor gets the anonymous answer (`contribute: false`)
  until the app restarts, and a demoted one keeps `true`. Ruling: the cache key is `(baseUrl, session fingerprint)` where the fingerprint
  is an in-memory, non-secret identity of the selected environment's record (e.g. `expiresAt` plus `token.hashCode()`, never persisted or
  logged); `selectedUrl` combines `urlProvider.baseUrl`, `sessions.snapshot` and `reloads`, and `load` calls `sessions.ensureLoaded()`
  first. New `refresh(url)` (no prod early return, no throttle) is called after sign-in, sign-out and a role refusal (D4); the 401 path
  keeps `invalidate` with its throttle. Cost if wrong: contributors never see their actions after signing in (or see them after demotion).
- **D2 Visibility entries fail closed (supersedes Task 2 Interfaces, Global Constraints "missing capabilities hide it").**
  `val contribute = prod && features?.contribute == true` (dev answers `true` but every dev POST is 409, so dev never shows it);
  `val showMySuggestions = contribute`; `val showAlbumSync = if (prod) features?.uploads == true else features?.uploads != false`;
  `val showUploadFiles = !prod && features?.uploads != false` (D11). Drop the plan's `uploadToProd` from `FeatureVisibility`: the uploader
  decides per synced environment (D5). `ALL` keeps every dev entry and no contributor entry. Cost if wrong: actions on dev that always
  fail, or album sync hidden from contributors.
- **D3 Unreachable screen (supersedes Review Focus 1 and Task 2's `state`).** Keep `visibility`/`capabilities` as they are and add
  `status: Flow<CapabilitiesStatus>` (`Loading | Ready | Failed`) for the selected URL; a 404 (old backend) is `Ready`, only a network or
  other error is `Failed`. `NavGraph` shows `UnreachableScreen` ("Can't reach the server." + "Try again" -> `refresh(url)`) over the app
  only when `Failed` **and** the selected environment is not built in (`Environment.isBuiltIn`), and never on the routes `environments`,
  `settings`, `about` (same exception idea as the gate, `NavGraph.kt:84-85`), so the person can always switch servers. Built-in dev
  environments keep today's behaviour. Cost if wrong: a trap with no exit, or a custom prod environment showing dev entries.
- **D4 Demotion is a 404, not a 401 (supersedes Review Focus 2).** A revoked or expired token makes the caller anonymous: contributor
  routes answer 401 (the interceptor already clears that token with `clearIfToken`, `AuthInterceptor.kt:71-75`; the repository must not
  clear again). A signed-in caller below `contributor` gets `404 {"detail": "Not Found"}`, the same status as the code `not_found`.
  Ruling: `Outcome = Ok | Refused(code) | NotAllowed | SignedOut | NetworkError`; a 404 whose `detail` is exactly `not_found` is
  `Refused("not_found")` (meme gone), any other 404 is `NotAllowed` and calls `CapabilitiesRepository.refresh` so the actions disappear.
  Cost if wrong: a demoted contributor sees "meme not found" on every meme and the actions never leave.
- **D5 Route choice per synced environment (supersedes Task 5 Interfaces).** `CapabilitiesRepository` only knows the SELECTED
  environment and calls with the main client. Ruling: at the start of each run attempt the uploader fetches
  `GET api/diagnostics/capabilities` through the synced environment's upload client (with that environment's bearer, D6): stage `dev` or a
  404 (old backend) -> `/api/uploads` with today's batching; stage `prod` and `features.uploads == true` -> `/api/contributions/uploads`
  (new `@Multipart @POST("api/contributions/uploads")` method); stage `prod` and false -> no file is sent: role `anonymous` ->
  `Failed(SIGNED_OUT)`, otherwise `Failed(NOT_ALLOWED)`; the fetch failing -> `Failed(NETWORK)` (retryable). Never guess a route: the dev
  route on prod is refused at the edge. Cost if wrong: uploads to the wrong route, or a plain user's sync retried forever.
- **D6 Bearer for the synced environment (Task 1 T3, moved to Task 5).** New `SyncAuthInterceptor` in the upload client: the environment
  id is fixed per Retrofit instance (built in `apiFor`), the token is `bearerFor(request.url, sessions.peek(envId), now)` after
  `ensureLoaded()` (same https + exact origin rule); a 401 calls `clearIfToken(envId, sentToken)`. Never reuse `AuthInterceptor` (it reads
  the selected id). It sits before the upload logging interceptor (`SyncModule.kt:79-81`, BASIC in debug: no headers, no file names).
  Cost if wrong: every prod upload 401, or a token sent with the wrong environment's identity.
- **D7 Prod batching (supersedes Global Constraints "batches of at most 50").** On the prod route a batch is the longest prefix of
  `nextPending(env, min(batchSize, 10))` whose estimate stays within 47,185,920 bytes: 1,024 per request + per file `sizeBytes` + 512 +
  4 x `displayName.length` (the web's `upload/batches.ts` rule). A 413 (`too_large` or the edge's bare 413) resends that batch one file at a
  time without rejecting anything; a lone file still 413 -> `Failed(UNEXPECTED)`, file pending (cannot happen at <= 20 MB).
  `422 too_many_files` -> `Failed(UNEXPECTED)`, not retried (a client bug). Dev keeps 1..50 and no byte bound. The settings screen keeps
  one batch-size value and says "at most 10 per request on a public server". Cost if wrong: every prod request over 10 files or 45 MiB
  refused.
- **D8 Request-level answers of the prod route (supersedes Task 5 mappings).** Never `isolate`/`rejectPoison` on the prod route; a code is
  the exact `detail` string of a JSON object, anything else is status-only:
  401 -> `Failed(SIGNED_OUT)`; 404 -> `Failed(NOT_ALLOWED)`; 409 `contributions_are_made_on_prod` -> `Failed(UNEXPECTED)`; 413/422 -> D7;
  429 `daily_cap` -> `Failed(DAILY_CAP)` at once (D9); other 429 -> today's `rateLimitWait`; 503 `inbox_unavailable` ->
  `Failed(UPLOADS_UNAVAILABLE)` not retried, 503 `duplicate_check_unavailable` -> the same state but retryable (lock timeout); 507 ->
  `Failed(INBOX_FULL)` not retried; 500 `inbox_write_failed` and any other 5xx -> `Failed(SERVER)` retryable, files pending. None of
  SIGNED_OUT, NOT_ALLOWED, DAILY_CAP, INBOX_FULL is auto-retried. Dev route behaviour is unchanged. Cost if wrong: a lone file rejected
  forever as `server_error` on a prod hiccup, or a daily cap that waits 10 minutes per attempt through 8 retries.
- **D9 Daily cap.** The cap is 200 stored files per user and UTC day, separate from notes and flags; a request whose new files exceed
  what is left is refused whole. Terminal for the run; the next manual "Sync now" tries once more (cheap). Accepted cost: up to one
  batch of allowance unused that day.
- **D10 Texts (supersedes Global Constraints and Review Focus 4 wording).** Mirror the web `upload/messages.ts`: SIGNED_OUT "Please sign
  in again.", NOT_ALLOWED "Uploads are not available for your account." (not "Your account cannot upload."), DAILY_CAP "Daily upload
  limit reached. Try again tomorrow.", INBOX_FULL "The upload inbox is full. Try again later.", UPLOADS_UNAVAILABLE "Uploads are not
  available right now. Try again later.", SERVER on the prod route "The files could not be stored. Try again later." The owner-facing
  dev texts ("run ingestion", "free some space on the server") stay for the dev route. Notification and screen share `syncErrorMessage`.
- **D11 Manual upload screen on prod.** The "Upload individual files..." link and the `upload` route are dev only (`showUploadFiles`); on
  prod the web Upload page covers it. Remove the file name from `UploadViewModel.kt:101`. Cost if wrong: a button that always 404s.
- **D12 Sheets and "My suggestions" (supersedes Task 4 Interfaces).** Note sheet: `open = pendingNote` only when its `decision == null`;
  prefill `open.payload.text ?: context.note`; "You already suggested a note. Sending again replaces it." only for `open`; "Your last
  suggestion was reviewed. A new one will be reviewed separately." when `pendingNote` is decided; counter to 1000. Flag sheet: the same
  rule with "You already suggested a flag. Sending again replaces it.", reasons and labels of `messages.ts:7-13`, "Other meme (page
  address or id)", comment up to 300 (required for Other). Buttons "Suggest a note"/"Suggest a flag", "Send suggestion", "Suggestion
  sent.". Errors: any 429 "Daily limit reached.", codes of `messages.ts:31-40`, else "Something went wrong."; `NetworkError` keeps the text
  and shows "Couldn't send. Try again." List: kind labels Note/Flag/Upload; state "Accepted" / "Not accepted" (decision wins), "Withdrawn",
  "Replaced by a newer suggestion", "Waiting"; "Comment from the reviewer:" + comment; "The meme will leave the site with a later
  update." only for an accepted flag; Withdraw with "It may already be under review." only when `status == pending`, `decision == null`
  and kind is not `upload`; upload rows show `fileName` and the size text (digits only, 1..12, "less than 0.1 MB" or one decimal "x.y MB",
  else "unknown size"), no image. "Show more" with `nextCursor` (manual pages like `SearchViewModel.loadMore`, no Paging library). Cost if
  wrong: settled rows offered for withdraw or "replace", and the A4 "Flag: undefined" class of bug.
- **D13 Typed decision.** `Contribution.decision` and `.payload` are `JsonObject` (`Models.kt:236, 240`; the generator does not emit
  nested classes). A pure hand-written mapper in `data/contributions/` gives `ContributionView(kind, payload strings, decision:
  Decision(result, comment, decidedAt)?)`; an unknown `result` reads as no decision. No schema or generator change.
- **D14 Error parsing and destination.** A code is `detail` only when it is a JSON string; a list (validation 422) or a non-JSON body is
  "no code" (generic text). The three contribution POSTs carry the `ExpectedOrigin` tag (`AuthInterceptor.kt:29, 58-65`), so switching
  environments mid-send never posts a note to another host; `OriginChangedException` -> `NetworkError`. `ContributionsApi` returns
  `Response<T>` like `AuthApi.exchange`, provided from the main Retrofit in a Hilt module like `di/AuthModule.kt:41`.
- **D15 Duplicate id parser.** Mirror `parseMemeId.ts`: trim; if the text contains `/memes/<segment>` take the segment (up to `/ ? #` or
  whitespace), else the whole text; it must fully match the 8-4-4-4-12 hex UUID (case-insensitive) and is lowercased; otherwise "That meme
  address is not valid." and nothing is sent. Tests: a UUID with trailing characters, a prefix, another path, query and fragment.
- **D16 A7a carry-over, current status (supersedes Task 1).** Open and in A7b: M-2 (no `/me` call anywhere; ruling: with D1, a load
  whose fingerprint matches a stored record and answers `role: "anonymous"` calls `clearIfToken` for that token: no extra request; moves to
  Task 2); M-3 (`EnvironmentRepository.kt:90-93` deletes without `sessions.clear(id)`; clear it, swallowing storage errors like 79-86);
  T2 (`SessionStore.session`, 73-88, re-checks expiry only when the snapshot changes: add a timer on the record's `expiresAt`); T3 (D6, moves
  to Task 5); T4 (`SignInScreen.kt:42` has `BackHandler` only when `onClose != null`: in gate mode Back finishes the activity); M5
  (`SignInViewModel.kt:85-94` combines `auth.state` and `capsAuth`, two flows of one answer: derive both from one `capabilities` snapshot);
  M6 (`SignInScreen.kt:66` always shows "This server is for invited users...": only when `anonymousAccess == closed`); P11 (`AuthApi`
  uses the main client, `di/AuthModule.kt:41`, which follows redirects: give it `newBuilder().followRedirects(false)
  .followSslRedirects(false)` and treat a 3xx as `Unavailable`; the post-receive origin check `AuthRepository.kt:118` stays); session()'s
  `clearIfToken` throwing on a disk failure (`SessionStore.kt:79`): catch and read as null. Accepted, no change: M-4 (generated
  `AuthToken` `toString`; nothing logs it, a test greps that no new code logs a model), `SessionStore.remove` keeping the disk record on a
  failed write (memory is forgotten, 123-129; the record expires). Already fixed: M-1 (row 6).
- **D17 Account row.** Spec 11 says "account row in settings", which A7a built. The drawer row reuses `AccountRow` and is a new
  parameter of `DrawerContent` passed from `SearchScreen.kt:133` and `SyncScreen`; its role label comes from capabilities `role` (fresh,
  D1), not the stored record's sign-in-time role. Hidden when `AccountRow.Hidden` (dev).
- **D18 Contributor flows use the selected environment.** Note, flag, My suggestions and context go to the selected environment through
  the main client; the detail screen fetches `context/{imageId}` only when `contribute` is true (a 404 `not_found` hides the actions for that
  meme). On dev nothing is fetched.
- **D19 Privacy checks.** No `Log` call in `data/contributions/`, `ui/suggestions/` or the new sync code; unit tests capture `Log` with
  `mockkStatic` and assert no note text, comment, file name or token appears. No new DataStore; if one is added it is excluded in both
  `res/xml/backup_rules.xml` and `data_extraction_rules.xml`. Engine messages that contain a display name (`SyncEngine.kt:423`) stay off
  logs and off screen (the UI shows `syncErrorMessage` only).
- **D20 Commands.** `$env:JAVA_HOME = "C:\Program Files\Android\Android Studio\jbr"` and `$env:ANDROID_HOME = "$env:LOCALAPPDATA\Android\Sdk"`
  (the worktree has no `local.properties`; do not copy one in), then `.\gradlew :app:testDebugUnitTest --no-daemon`,
  `.\gradlew assembleDebug`, and `.\gradlew compileDebugAndroidTestKotlin` after any ViewModel constructor change (Task 4 changes
  `MemeDetailViewModel`, used by `androidTest/.../ui/detail/MemeDetailScreenTest.kt`; Task 2/5 may change `SyncViewModel`,
  `SignInViewModel`, `SettingsViewModel`: grep `src/test` and `src/androidTest`). Compose tests run only on a device (CI's API 31 emulator).
  The known flake `EnvironmentViewModelTest > checkHealth sets Offline on failure` is re-run once, not fixed here.
- **D21 Task 6 feasibility.** A debug build reaches the update channel only after a push to `main`. Precedent (owner, 2026-12-05): merge,
  then the phone acceptance on the CI build; before that, the owner may install a local `assembleDebug` APK with `adb install -r`.
  Staging: the debug app's custom environment `https://<lan ip>:18443` with Caddy's root CA installed as a user CA (debug-only trust,
  `app/src/debug/res/xml/network_security_config.xml`), firewall open (`deploy/staging/README.md:94-109`). The A6 pull that shows the
  uploaded files on dev is the owner's (`sync.pull --profile staging`). The A7a phone acceptance (owner-checklist section 1) is still open
  and runs first in the same session. Add the logcat check as an owner step (`adb logcat` filtered by the app's package).
- **D22 DTOs.** Task 3 Step 0 runs `python AndroidClient/scripts/generate_dtos.py` and expects no diff in `Models.kt`; if there is one,
  commit only that file in a separate commit.
- **D23 Task order.** M-2 depends on D1 and T3 on D5/D6: M-2 moves to Task 2, T3 to Task 5; Task 1 keeps M-3, T2, T4, M5, M6, P11 and the
  `session()` catch. Order 1 -> 2 -> 3 -> 4 -> 5 -> 6 stands.
- **D24 Rate limit.** Prod allows 30 contribution POSTs per minute per client, shared by notes, flags and uploads; the engine's own pacing
  (9 per 60 s) stays and is enough.
- **D25 "Move synced photos to the trash" on prod.** On prod an UPLOADED row only means the file reached the prod inbox (or was a
  duplicate there). No code change; the acceptance notes that the owner may still reject the upload in review.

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
