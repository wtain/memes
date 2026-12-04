# A7a Android sign-in: final whole-branch review

Range: ba7fcf6e..d80b64f3 (branch feat/auth-a7-android), read from `review-ba7fcf6e..d80b64f3.diff` plus the current source
for the call sites outside the diff (EnvironmentRepository, EnvironmentViewModel, edge Caddy snippets). Reviewed in passes:
Android data layer, network/interceptor, UI/gate, backend, docs.

Verification run by the reviewer:
- `cd Backend && pytest -q`: 1455 passed.
- `pytest tests/docs/ -q`: 43 passed.
- `.\gradlew :app:testDebugUnitTest --no-daemon`: exit 0, 504 tests, 0 failures, 0 errors (test-results XML).

## Strengths

- Token confinement is enforced at the one point that sees the final URL: `bearerFor` (AuthInterceptor.kt) requires https and
  an exact `scheme://host:port` match with the origin stored in the record, after the base-URL rewrite. The id/URL switch skew
  documented on `UrlProvider` cannot leak a stored token, because the origin check is independent of which environment id was
  read. The preset `Authorization` of logout goes through the same rule (`checkPreset`), and both are pinned by real-TLS
  MockWebServer tests (`tokenNotSentAfterSwitchToOtherEnvironment`, `tokenNotSentWhenBaseUrlHostChanged`,
  `logoutTokenNotSentWhenBaseUrlHostChanged`, `presetTokenOverHttpIsStripped`).
- Stale 401s use `clearIfToken` with the token the request actually carried; a newer sign-in survives
  (`staleUnauthorizedDoesNotClearNewerToken`). Coil shares the client, so images follow the same rule.
- Storage: AES-256-GCM in AndroidKeyStore, the provider-generated 12-byte IV prepended, tag 128; a record that fails to decrypt,
  parse, has expired or sits under the wrong key reads as null and is deleted; a corrupt file is replaced by an empty one;
  `auth_sessions` is excluded from both cloud backup and device transfer. `SessionRecord.toString` and `IdTokenResult.Token`
  redact the secret.
- Logging: credential headers redacted, HEADERS level only in debug, upload client NONE in release, nothing in the auth code
  logs. The ID token and the session token travel only in bodies, which HEADERS never prints.
- Backend: the nonce is a clean stateless HMAC design (domain separation, ASCII-only regex, length cap,
  `compare_digest`, bounded skew), checked only after Google's signature and audience; `azp` list optional; outcome labels stay
  `invalid_token`/`other`; the nonce route shares the `auth` bucket without counting as a sign-in attempt; `ROUTE_POLICY` line,
  `backend_api.md`, prod/staging env examples and compose all updated; capabilities `auth` optional in the schema with a fixed dev
  answer.
- Gate logic: `NotRequired` unless capabilities say prod (dev is never gated); `browse` keeps the app usable with a Settings row;
  null `auth` on a prod backend shows "not set up" with no button and keeps the "Choose another server" exit.

## Issues

### Critical

None.

### Important

**I-1. Sign-in on an `http://` base URL sends the Google ID token in cleartext; the stored session is then never usable.**
- Where: `AuthRepository.kt:66` (`nonce()`), `AuthRepository.kt:70-74` (`exchange`, origin captured from `urlProvider.current()`
  with no scheme check), `SignInViewModel.kt:85` (`signInAvailable` ignores the scheme), `EnvironmentManagerScreen.kt:245` (the
  form accepts `http://`).
- Failure scenario: the owner adds a prod environment as `http://memes.example.com` (the form allows it; the built-in envs are
  http). Prod Caddy's automatic HTTPS answers with a redirect, OkHttp follows it for the GET capabilities call, so the app sees
  `stage: prod` and shows the gate. Sign-in then sends `POST /api/auth/token/google {idToken}` to port 80 in the clear (OkHttp
  only re-sends it to https after the 307/308). Anyone on the path (cafe Wi-Fi) holds a Google ID token with this environment's
  audience, a nonce still valid for 10 minutes and the right `azp`, and can replay it to the https token route to get a session
  as the owner (admin). Separately, the record is saved with origin `http://host:80`; `bearerFor` never sends a token over http,
  so the app shows "Signed in as ..." while every `user` route answers 401, and the 401 clears nothing (no token was sent):
  stuck until a manual Sign out. This violates the global constraint "only over https".
- Fix: treat sign-in as unavailable unless the selected base URL is `https`: `AuthRepository.nonce()`/`exchange()` refuse
  (return/throw Unavailable) for a non-https base URL before any request; `SignInUiState` gets a reason so the screen says e.g.
  "Sign-in needs an https address for this server." and shows no button. Combine with the I-3 interceptor check so the request
  that actually goes out is https to the captured origin. Test: `exchangeRefusesHttpBaseUrl` (MockWebServer receives nothing),
  a ViewModel case for the message.

**I-2. A Keystore or disk failure while saving the new session crashes the app.**
- Where: `AuthRepository.kt:87` `sessions.save(...)` is outside every try; `SessionStore.save` -> `encode` ->
  `KeystoreTokenCipher.encrypt` (`TokenCipher.kt:23-28`, `key()` at :39) and `dataStore.edit` can throw (KeyStoreException,
  ProviderException, IOException). `SignInViewModel.attempt` does not catch it and `signIn` (`SignInViewModel.kt:92-104`) only has
  `finally`, so the exception reaches `viewModelScope` with no handler: process crash. Same for `SettingsViewModel.signOut`
  (`SettingsViewModel.kt:76-78`) through `clearIfToken`'s DataStore edit.
- Failure scenario: a phone with a flaky Keystore (known on some OEM builds) or a full disk: every "Sign in with Google" ends in a
  crash after the server has already opened a session; Review Focus 2 asks for "does not crash" on Keystore trouble.
- Fix: in `exchange`, wrap the save (`catch CancellationException -> rethrow; catch Exception -> SignInResult.Unavailable`,
  optionally a best-effort logout of the just-issued token); in `SettingsViewModel.signOut` catch non-cancellation exceptions.
  Test with a `TokenCipher` whose `encrypt` throws: `exchangeWithFailingCipherIsUnavailable`.

**I-3. The deferred exchange/switch race is real (confirmed); fix it in this wave.**
- Where: `AuthRepository.kt:71-72` capture `environmentId` and `origin` before the call; the destination is decided later by
  `NetworkModule.baseUrlInterceptor` (`NetworkModule.kt:44-53`, `urlProvider.current()` read at send time, on an OkHttp thread);
  `AuthRepository.kt:87` saves `answer.sessionToken` under the captured id and origin without checking where the request went.
- Confirmation: between line 72 and the interceptor run there is a suspension and a dispatcher hop. The window is not only
  microseconds: Coil shares the client, so with `maxRequestsPerHost` (5) taken by image loads the exchange call can wait in the
  dispatcher's ready queue. "Choose another server" stays visible while `inProgress`, so a switch to B in that window is a normal
  UI action. The request then goes to B; if B accepts it (same Google web client id and the nonce secret, e.g. two environment
  entries pointing at one deployment through different origins, or a sibling stack sharing config), B's session token is saved as
  environment A with origin A, and `bearerFor` will later send B's token to A's host: exactly the leak the global constraint
  forbids. A 307/308 redirect by the server is the same shape (final URL differs from the captured origin). If B refuses, the
  result is only a misleading "not invited" message. Severity is bounded (needs B to accept), but the fix is small and the
  constraint is a hard one, so it goes in before the phone acceptance (P10).
- Fix (two parts, both needed):
  1. Pre-send: tag the nonce and exchange calls with the expected origin (Retrofit `@Tag expected: ExpectedOrigin`, captured
     together with the environment id). In `AuthInterceptor.intercept` (after the rewrite), when the tag is present and
     `originOf(request.url) != expected.origin` or the scheme is not https, throw `IOException("origin changed")` without
     proceeding; `exchange` maps it to `Unavailable`. The ID token then never leaves for an unintended host.
  2. Post-receive: make `AuthApi.exchange` return `Response<AuthToken>`; before saving, require
     `originOf(response.raw().request.url) == origin` (the final URL after redirects) and
     `urlProvider.environmentId.value == environmentId`; otherwise discard the token (optionally best-effort logout with it to
     that final URL is not worth it; it expires) and return `Unavailable`.
  Tests: a MockWebServer dispatcher that switches `UrlProvider` to a second server before answering is not enough (the rewrite
  already happened); instead switch inside a test interceptor placed before the rewrite, or call the interceptor with a tagged
  request whose URL differs from the tag -> no request reaches either server and nothing is saved
  (`exchangeDiscardedWhenDestinationChanged`), plus a 308-to-other-origin case for part 2.
  Same change: `SignInViewModel.signIn` captures `urlProvider.environmentId.value` at start and, in `finally`, sets the message
  only if the id is unchanged (the second half of the deferred line; the `drop(1)` collector clears it before the late `finally`
  re-sets it today, `SignInViewModel.kt:76` vs :100-101).

### Minor

**M-1. A record whose origin no longer matches the environment's base URL still reads as SignedIn.**
`AuthRepository.kt:54-60` maps any record to `SignedIn`. `EnvironmentRepository.updateEnvironment` keeps the id; after the edit
takes effect (reselect or restart via `restoreSelectedBaseUrl`) the token is correctly not sent (origin mismatch), but the UI says
"Signed in as ..." while a closed server answers 401 to everything, and nothing clears the record because no token was sent. The
workaround is Settings, Sign out. Fix (cheap, before merge, same wave as I-1): combine `urlProvider.baseUrl` into `state` and
read a record whose `origin != originOf(baseUrl)` as `SignedOut` (the gate then offers a fresh sign-in, which overwrites it).
Test: `recordForOtherOriginReadsAsSignedOut`.

**M-2. With `anonymous_access: browse`, a revoked or expired-server-side session is never noticed.** A revoked token is anonymous
on the next request and `browse` routes answer 200, so no 401 ever clears it; Settings keeps "Signed in as ...". Harmless today
(no route needs more than `user`); it matters once A4 contributor actions exist. Later, A7b: check `GET /api/auth/me` on app start
/ environment select and clear when it answers `user: null`.

**M-3. Deleting an environment leaves its encrypted session record** (`EnvironmentRepository.deleteEnvironment` does not call
`SessionStore.clear`). The ids are random UUIDs, so it is never reused or sent; it is dropped at expiry. Later (A7b) or now as a
one-liner.

**M-4. Generated `AuthToken`/`AuthTokenRequest` data classes print the session token / ID token in `toString`.** Nothing logs them
today; a future `Log.d(answer)` would. Later (A7b): keep it in mind, or wrap the call sites; not worth changing the generator now.

## Deferred-minor triage (ledger)

| Ledger line | Verdict |
|---|---|
| T2 signOut network-failure test (`catch` path unexercised) | Fix before merge (one test, with I-2's signOut catch). |
| T2 unparsable stored value test (not Base64 / not JSON / key mismatch) | Fix before merge (one test). |
| T2 `session()` no re-emit when `expiresAt` passes while collected | Later, A7b (closed servers recover through the 401; 30-day sessions). |
| T2 Keystore reloaded per operation | Accept (sign-in frequency); no phase. |
| T3 HEADERS logging in release | Closed by P8 (Task 5, verified: NONE in release for both clients). |
| T3 PageviewReporter off after 401 | Closed by P7 (`resume()` on sign-in, tested). |
| T3 album-sync upload client sends no bearer | Later, A7b (uploads to prod need A6). |
| T3 invalidate flicker (cache emptied before reload) | Accept. |
| T4 Back not intercepted while the gate shows | Later, A7b (pops the hidden stack, then leaves the app; no data effect). |
| T4 copy "Google sign-in did not work, try again." | Accept; owner to confirm at the Task 6 acceptance. |
| T4 M5 one-frame gate flash closed -> browse switch | Later, A7b. |
| T4 M6 "for invited users" text on a browse server | Later, A7b (one string). |
| T4 M7 split `notInvitedShowsCopy` | Accept. |
| T4 M8 Activity held across rotation during the sheet | Task 6 device check. |
| T4 exchange/switch race | Real; fix before merge (I-3). |
| T4 `signIn()` `finally` re-sets the message after a switch | Real; fix before merge with I-3. |
| T5 BuildConfigSecurityTest relies on manifest checks / working directory | Accept. |

## Declined to judge

- OkHttp disk cache and authenticated responses: the JSON routes send no validators, image files are `anon`; not this plan.
- Pre-existing `Log.d`/`Log.e` lines with image ids in `MemeRepository` and environment names in `BugReportUploader`: not auth
  data, outside the plan.
- AndroidClient README tech-stack table ("Retrofit 2 + OkHttp 3") is pre-existing drift, not introduced here.
- Stateless nonce replay inside 10 minutes: accepted by the plan and documented in `backend_api.md`.
- One sign-in costing two calls of the 10/min `auth` bucket: accepted in the ledger pre-flight.
- Behaviour of the generated Python/TS types beyond the schema diff: regenerated by the tools, CI checks the TS diff.

## Assessment

**Ready to merge: With fixes** (before the Task 6 phone acceptance, per P10).

Reasoning: the confinement core (origin + https check at send time, stale-401 handling, storage, redaction) is correct and well
tested. Three gaps remain around the sign-in call itself: the ID token can go out over http (I-1), a storage failure crashes
(I-2), and the confirmed exchange/switch race can file one server's token under another origin (I-3). All three are small,
local changes in `AuthRepository`/`AuthInterceptor`/`SignInViewModel`.

## Outcome (controller, 2026-12-04)

- Fixed in f22ddb74 (re-reviewed, all addressed): I-1 sign-in only over https, I-2 storage failures never crash, I-3 exchange
  confined to the captured origin and environment (request tag checked before sending, answer saved only from that origin and
  environment), M-1 a record for another origin reads as signed out and is cleared on a base-URL edit, plus the signOut
  network-failure and unparsable-value tests. Android unit tests: 529 passed.
- Carried to A7b: M-2 (browse mode never notices a revoked session), M-3 (deleting an environment keeps its session record),
  M-4 (generated AuthToken/AuthTokenRequest toString), session() not re-emitting on expiry, album-sync upload client without a
  bearer, Back while the gate shows, one-frame gate flash on a switch, "for invited users" text on browse servers, a 307/308
  redirect of the exchange re-sending the ID token body (ruling P11), SessionStore.remove keeping the disk record when the write
  fails, session()'s clearIfToken throwing on a disk failure, the "needs https" message when no environment is selected.
- Phone acceptance (Task 6) runs after this review, on the fixed build.

## Rulings made during execution (from the SDD ledger)

- Ruling P1: T2 adds `val capabilities: Flow<CapabilitiesResponse?>` to CapabilitiesRepository (the raw cached answer for the selected base URL, null until loaded/failed), and `AuthRepository.state` derives prod from it; T4's `auth` is derived from the same flow (`capabilities.map { it?.auth }`) — one fetch, one cache — cost if wrong: a flow rename.
- Ruling P2: T3's interceptor reads a synchronous snapshot: SessionStore keeps an in-memory `StateFlow<Map<String, SessionRecord>>` of decrypted, unexpired records (loaded once, updated on save/clear) and the selected environment id comes from a `StateFlow` kept by EnvironmentRepository/an app-scope holder; no runBlocking on DataStore per request. `bearerFor` still enforces origin + https — cost if wrong: one extra holder class.
- Ruling P3: T4 creates `SettingsViewModelTest` (none exists) — cost if wrong: none.
- Ruling P4: the tests/sync CRLF failure is environmental (worktree core.autocrlf=true checks sync/backup.py out as CRLF; index is LF; file untouched by the task) — not a task defect — cost if wrong: none.
- Ruling P5: capabilities `auth` becomes OPTIONAL in the schema (backend always sends it; generated Kotlin field nullable) so a newer app still decodes an older backend's capabilities instead of falling back to "show everything" — cost if wrong: one null check in the app (P1 derivation already null-safe).
- Ruling P6: capabilities fail-open (prod env reads NotRequired after a failed capabilities load) is closed in Task 3: a 401 response from the selected environment triggers a capabilities reload for that base URL (CapabilitiesRepository gains `fun invalidate(url)`/refresh), so the gate can appear — cost if wrong: one extra capabilities call after a 401.
- Ruling P7: PageviewReporter's stop after a 401 is reset by a successful sign-in (Task 4 wires it) — a person who signs in gets counted again in the same process — cost if wrong: a few extra beacons.
- Ruling P8: OkHttp HEADERS logging only in debug builds (release: Level.NONE), done in Task 5 with the debug/release config — defence in depth beyond redaction — cost if wrong: less release logcat detail.
- Ruling P9: cancelling the Google sheet shows no message (brief wins over the plan's Review Focus wording 'short message'): the person chose to cancel — cost if wrong: one string.
- Ruling P10: the final whole-branch review runs BEFORE Task 6 (code tasks are done; Task 6 is a manual phone acceptance waiting on owner prerequisites), so its single fix wave — including the deferred exchange/switch race — is in the build the phone tests — cost if wrong: none (acceptance still precedes merge).
- Ruling P11: the exchange redirect case is deferred to A7b — the redirect can only come from the server the person chose (already trusted with that ID token, whose audience is its own web client), and OkHttp drops Authorization on cross-host redirects — cost if wrong: a misconfigured/hostile chosen server could forward the ID token within its 10-minute nonce window.
- Owner, 2026-12-05: merge before the phone acceptance (supersedes P10's "acceptance precedes merge"); the acceptance runs on the CI build against staging.
