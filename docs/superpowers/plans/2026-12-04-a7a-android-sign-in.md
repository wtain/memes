# A7a Android sign-in Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Android app signs in to a prod environment with Google (Credential Manager), keeps one session token per
environment encrypted with the Android Keystore, sends it only to that environment's host over HTTPS, and shows sign in when
the environment needs it.

**Architecture:** A small backend step first (Task 1): capabilities tell the app the environment's Google **web** client id and
its anonymous-access mode, and the token exchange gains a server nonce and an `azp` check (A1 review M-3). The app then gets a
token store (Task 2), an OkHttp interceptor (Task 3) and the sign-in UI (Task 4); Task 5 adds the debug-only trust of
user-installed CAs for staging and the docs; Task 6 is the owner's acceptance on the staging stack with a real phone.

**Tech Stack:** FastAPI + PyJWT (backend); Kotlin, Hilt, OkHttp 5, Retrofit 3, DataStore, Compose, AndroidX Credential Manager
with `com.google.android.libraries.identity.googleid` (Sign in with Google), Android Keystore AES-GCM.

**Spec:** `docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md` (6.4 Android login, 11
Android, the staging Android item in A0's section). A1 contract: `backend_api.md`, "Authentication and roles". A1 review
items carried here: `docs/superpowers/reviews/2026-12-03-a1-identity-core-review.md` M-3 (nonce, `azp`) and the T2 item
(PageviewReporter keeps beaconing on 401).

**Scope:** sign-in only. Contributor actions on the meme screen, My suggestions and uploads to prod are **A7b**, planned after A4
(their routes do not exist yet). `FeatureVisibility.kt` gets no new entries here (A3 defines the web ones it mirrors).

## Global Constraints

- The app asks Google for an ID token whose audience is the environment's **web** client id (spec 6.4); the Android OAuth client
  itself has no secret and is registered in the Google project (package `com.memebrowser.app` + signing SHA-1).
- `Authorization: Bearer <token>` goes only to the host of the environment it was issued for (spec 6.4: "must not leak it to
  another environment's host"), and only over `https`.
- Tokens are stored per environment, encrypted with the Android Keystore; a 401 clears the token and shows sign in (spec 6.4).
- Built-in LAN environments (dev) never show sign in; an environment is prod when its capabilities say `stage: "prod"` (spec 6.4).
- Debug builds trust user-installed CAs (network security config, **debug only**); release builds do not (spec, staging item).
- Privacy: no token, ID token, nonce or email in a log line (app logcat included) or a metric label (`docs/observability.md`).
  The OkHttp logging interceptor must redact `Authorization`.
- Backend: every new route gets one `ROUTE_POLICY` line; `backend_api.md` documents every change; shared schema changes are
  regenerated into TypeScript (`Frontend/generate-types.sh`), Kotlin (`python AndroidClient/scripts/generate_dtos.py`) and Python
  (`documents/generation.md`) in the same task.
- Android checks before each commit: `.\gradlew :app:testDebugUnitTest --no-daemon` and `.\gradlew assembleDebug` (JAVA_HOME =
  Android Studio JBR, CLAUDE.md). New dependencies: the latest **stable** versions on Google Maven at implementation time,
  through `gradle/libs.versions.toml`.
- Sign-in refusal copy (any 401 from the token route): "This account is not invited." (the backend's generic message; the app
  shows it, never a reason).

## Review Focus

1. Switching from environment A to B (or editing A's base URL to another host) while signed in to A: A's token is never sent to
   B's host. Pinned in Task 3 (`tokenNotSentAfterSwitchToOtherEnvironment`, `tokenNotSentWhenBaseUrlHostChanged`).
2. The Keystore key is gone or the ciphertext does not decrypt (app data restored to a new phone, key invalidated): the app is
   signed out for that environment and does not crash; the session store is excluded from Android backup. Pinned in Task 2
   (`undecryptableRecordReadsAsSignedOutAndIsDeleted`) and Task 5 (backup rules).
3. A 401 from a request sent with an **older** token arrives after the person signed in again: it must not clear the new token.
   Pinned in Task 3 (`staleUnauthorizedDoesNotClearNewerToken`).
4. The person cancels the Google sheet, or the phone has no Google account: the sign-in screen stays, with a short message, no
   crash, no token request. Pinned in Task 4 (`cancelledCredentialLeavesSignedOutWithoutExchange`).
5. A stored token whose `expiresAt` has passed is not sent and reads as signed out. Pinned in Task 2
   (`expiredRecordReadsAsSignedOut`) and Task 3.

---

### Task 1: Backend: capabilities `auth`, server nonce, `azp` check

**Files:**
- Modify: `shared/schemas/capabilitiesresponse.schema.json`; Create: `shared/schemas/capabilitiesauth.schema.json`,
  `shared/schemas/auth-nonce.schema.json`; regenerate the three type trees.
- Modify: `Backend/app/api/diagnostics.py` (capabilities), `Backend/app/api/auth.py` (nonce route, token route),
  `Backend/app/auth/google.py` (`GoogleIdentity` gains `nonce`, `azp`), Create: `Backend/app/auth/android_nonce.py`.
- Modify: `Backend/app/stage_policy.py` (one line: `("GET", "/api/auth/nonce") -> ANON`), `backend_api.md`,
  `deploy/prod/README.md` ("Google sign-in": the Android client ids variable), `deploy/prod/env/*.prod.env.example`,
  `deploy/staging/env/staging.env.example`, `deploy/prod/compose.yaml` + `deploy/staging/compose.staging.yaml` (pass the new
  optional variable).
- Test: `Backend/tests/test_auth_android_nonce.py`, extend `Backend/tests/test_auth_endpoints.py`,
  `Backend/tests/test_route_roles.py` (the ANON set), the capabilities test.

**Interfaces:**
- Produces (HTTP): `GET /api/diagnostics/capabilities` gains a required `auth` object:
  `{"googleWebClientId": string | null, "anonymousAccess": "closed" | "browse"}`. On prod: the configured web client id (null
  when unset or the placeholder `not-configured`) and `auth.anonymous_access`. On dev: `{"googleWebClientId": null,
  "anonymousAccess": "browse"}` (dev enforces nothing).
- Produces (HTTP): `GET /api/auth/nonce` (anon, the `auth` rate limit, `Cache-Control: no-store`) -> `200 {"nonce": "<string>"}`.
- Changes (HTTP): `POST /api/auth/token/google` now refuses (`401 "This account is not invited."`, outcome `invalid_token`) an ID
  token whose `nonce` claim is missing or not a valid nonce, and, when `GOOGLE_OAUTH_ANDROID_CLIENT_IDS` is non-empty, one whose
  `azp` is not in that comma-separated list. Unset/empty list = `azp` not checked.
- Produces (Python): `issue_nonce(secret: str, now: float) -> str`, `nonce_valid(value: str | None, secret: str, now: float) -> bool`
  in `android_nonce.py`.

- [ ] **Step 1: Write the failing tests**

`test_auth_android_nonce.py`: `test_issued_nonce_is_valid` (issue at t, valid at t+1); `test_nonce_expires_after_600_seconds`
(valid at t+600, invalid at t+601); `test_future_nonce_beyond_60s_is_invalid`; `test_tampered_nonce_is_invalid` (flip one
character of each of the three parts); `test_nonce_from_other_secret_is_invalid`; `test_none_and_garbage_are_invalid` (`None`,
`""`, `"a.b"`, 2000 characters). Nonce format: `<unix seconds>.<16 random bytes, base64url no padding>.<HMAC-SHA256 base64url no
padding>` with HMAC key `AUTH_STATE_SECRET` over `b"memes-android-nonce|" + ts + b"|" + rand`; comparison with
`hmac.compare_digest`.

`test_auth_endpoints.py`: `test_nonce_route_returns_no_store_nonce`; `test_token_route_refuses_missing_nonce`;
`test_token_route_refuses_expired_nonce`; `test_token_route_accepts_valid_nonce` (the existing happy path, now with a nonce);
`test_token_route_refuses_unknown_azp_when_list_set`; `test_token_route_ignores_azp_when_list_empty`;
`test_nonce_route_is_rate_limited` (11th call in a minute is 429). Capabilities: `test_capabilities_auth_on_prod`
(client id, `closed`), `test_capabilities_auth_placeholder_is_null`, `test_capabilities_auth_on_dev`.

- [ ] **Step 2: Run them to see them fail**

Run: `cd Backend && pytest -q tests/test_auth_android_nonce.py tests/test_auth_endpoints.py` — Expected: FAIL (module / route missing).

- [ ] **Step 3: Implement**

`verify_id_token` keeps its signature; `GoogleIdentity` gains `nonce: str | None` and `azp: str | None` from the claims, and the
token route calls it with `nonce=None` and checks `nonce_valid(identity.nonce, ...)` and the `azp` list itself. The nonce is
stateless (no table): replay inside its 10 minutes is bounded by the ID token's own lifetime and the audience check; say so in
`backend_api.md`. Capabilities reuse `web_flow.client_id()` (placeholder -> empty -> null).

- [ ] **Step 4: Regenerate types and run the backend suites**

Run: `bash Frontend/generate-types.sh`, `python AndroidClient/scripts/generate_dtos.py`, the Python generation command from
`documents/generation.md`; then `cd Backend && pytest -q` and `pytest tests/docs/ -q`. Expected: all pass; `git diff` shows the
three generated trees changed.

- [ ] **Step 5: Commit** — `feat(auth): capabilities auth block, Android sign-in nonce and azp check`

### Task 2: Android session store and auth repository

**Files:**
- Create: `data/auth/SessionRecord.kt`, `data/auth/TokenCipher.kt` (interface + `KeystoreTokenCipher`), `data/auth/SessionStore.kt`,
  `data/auth/AuthApi.kt` (Retrofit), `data/auth/AuthRepository.kt`, `di/AuthModule.kt`
  (all under `AndroidClient/app/src/main/java/com/memebrowser/app/`).
- Test: `AndroidClient/app/src/test/java/com/memebrowser/app/data/auth/SessionStoreTest.kt`, `AuthRepositoryTest.kt`.

**Interfaces:**
- Consumes: Task 1 HTTP (`/api/auth/nonce`, `/api/auth/token/google`, `/api/auth/me`, `/api/auth/logout`), generated `AuthToken`,
  `AuthMe`, `AuthUser`, `AuthTokenRequest`, `AuthNonce` from `Models.kt`.
- Produces:
  - `data class SessionRecord(val environmentId: String, val origin: String, val token: String, val expiresAt: Instant, val displayName: String, val role: String)` — `origin` is `scheme://host:port` of the environment's base URL when signed in.
  - `interface TokenCipher { fun encrypt(plain: ByteArray): ByteArray; fun decrypt(cipher: ByteArray): ByteArray }`;
    `KeystoreTokenCipher` uses an AES-256-GCM key in `AndroidKeyStore` under alias `memes_session_v1` (12-byte IV prepended).
  - `class SessionStore(dataStore, cipher, clock)`: `fun session(environmentId: String): Flow<SessionRecord?>`,
    `suspend fun current(environmentId: String): SessionRecord?`, `suspend fun save(record: SessionRecord)`,
    `suspend fun clear(environmentId: String)`, `suspend fun clearIfToken(environmentId: String, token: String)` (clears only
    when the stored token is that one). A record whose `expiresAt` is past, or that fails to decrypt or parse, reads as `null`
    and is deleted. Own DataStore file `auth_sessions` (not the `settings` one).
  - `sealed interface AuthState { object NotRequired; object SignedOut; data class SignedIn(val displayName: String, val role: String) }`
  - `class AuthRepository`: `val state: Flow<AuthState>` for the selected environment (`NotRequired` unless capabilities say
    `stage == "prod"`); `suspend fun nonce(): String`; `suspend fun exchange(idToken: String): SignInResult`;
    `suspend fun signOut()` (best-effort `POST /api/auth/logout`, then local clear, local clear even when the call fails).
    `sealed interface SignInResult { object Ok; object NotInvited; object RateLimited; object Unavailable }` (401 / 429 / other).

- [ ] **Step 1: Write the failing tests** (JVM, `FakeTokenCipher` = XOR or identity with a marker, a fixed `Clock`, an in-memory
  DataStore via `PreferenceDataStoreFactory.create` on a temp file, MockWebServer for the API):
  `saveThenCurrentReturnsRecord`; `recordsAreSeparatePerEnvironment`; `expiredRecordReadsAsSignedOut`;
  `undecryptableRecordReadsAsSignedOutAndIsDeleted` (cipher throws); `clearIfTokenKeepsNewerToken`;
  `storedBytesDoNotContainPlainToken` (raw DataStore value does not contain the token string);
  `exchangeSavesSessionForSelectedEnvironmentWithItsOrigin`; `exchange401IsNotInvitedAndSavesNothing`;
  `exchange429IsRateLimited`; `signOutClearsLocallyEvenWhenLogoutFails`; `devEnvironmentStateIsNotRequired`.
- [ ] **Step 2: Run** `.\gradlew :app:testDebugUnitTest --no-daemon --tests "*auth*"` — Expected: FAIL (classes missing).
- [ ] **Step 3: Implement** the interfaces above; `KeystoreTokenCipher` is the only class that touches `AndroidKeyStore` (not
  unit-tested on the JVM; Task 6 covers it on a phone).
- [ ] **Step 4: Run** the same command — Expected: PASS; then `.\gradlew assembleDebug`.
- [ ] **Step 5: Commit** — `feat(android): per-environment encrypted session store and auth repository`

### Task 3: Bearer interceptor, 401 handling, log redaction

**Files:**
- Create: `data/auth/AuthInterceptor.kt`; Modify: `di/NetworkModule.kt`, `data/telemetry/PageviewReporter.kt`.
- Test: `app/src/test/java/com/memebrowser/app/data/auth/AuthInterceptorTest.kt`, extend the PageviewReporter test.

**Interfaces:**
- Consumes: `SessionStore`, the selected environment id (from `EnvironmentStore`), `UrlProvider`.
- Produces: `fun bearerFor(requestUrl: HttpUrl, record: SessionRecord?, now: Instant): String?` (pure: the token only when the
  record exists, is unexpired, `requestUrl.scheme == "https"` and `scheme://host:port` of `requestUrl` equals `record.origin`);
  `class AuthInterceptor : Interceptor`, added **after** the base-URL rewrite interceptor and **before** the logging interceptor.
  On a `401` to a request that carried a token it calls `clearIfToken(environmentId, thatToken)`.

- [ ] **Step 1: Write the failing tests:** pure `bearerFor` cases: `sentForMatchingHttpsOrigin`, `notSentOverHttp`,
  `notSentForOtherHost`, `notSentForOtherPort`, `notSentWhenExpired`. Interceptor with MockWebServer over TLS (add test
  dependency `com.squareup.okhttp3:okhttp-tls` at the okhttp version; `HeldCertificate` + `HandshakeCertificates`):
  `tokenNotSentAfterSwitchToOtherEnvironment`, `tokenNotSentWhenBaseUrlHostChanged`, `unauthorizedClearsTheTokenItSent`,
  `staleUnauthorizedDoesNotClearNewerToken`, `authorizationHeaderIsRedactedInLogs` (the logging interceptor's output does not
  contain the token). PageviewReporter: `stopsBeaconingAfter401` (mirrors the existing 404 rule).
- [ ] **Step 2: Run** `.\gradlew :app:testDebugUnitTest --no-daemon --tests "*AuthInterceptor*" --tests "*Pageview*"` — FAIL.
- [ ] **Step 3: Implement.** In `NetworkModule`: `HttpLoggingInterceptor().apply { redactHeader("Authorization"); redactHeader("Cookie"); redactHeader("Set-Cookie") }`.
  Coil shares this `OkHttpClient` (`MemeBrowserApp.newImageLoader`), so image requests follow the same rule.
- [ ] **Step 4: Run** the full unit suite and `assembleDebug` — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(android): bearer only to its own https origin, 401 signs out, redact auth headers`

### Task 4: Sign in with Google and the UI

**Files:**
- Create: `data/auth/GoogleIdTokenProvider.kt` (interface + Credential Manager implementation), `ui/auth/SignInViewModel.kt`,
  `ui/auth/SignInScreen.kt`; Modify: `ui/NavGraph.kt` (sign-in gate), `ui/settings/SettingsScreen.kt` + `SettingsViewModel.kt`
  (account row), `gradle/libs.versions.toml`, `app/build.gradle.kts` (`androidx.credentials:credentials`,
  `androidx.credentials:credentials-play-services-auth`, `com.google.android.libraries.identity.googleid:googleid`).
- Test: `app/src/test/java/com/memebrowser/app/ui/auth/SignInViewModelTest.kt`, extend `SettingsViewModelTest`.

**Interfaces:**
- Consumes: `AuthRepository` (Task 2), capabilities `auth` (Task 1, via `CapabilitiesRepository`, which now also exposes
  `val auth: Flow<CapabilitiesAuth?>` for the selected backend).
- Produces: `interface GoogleIdTokenProvider { suspend fun idToken(activity: Activity, webClientId: String, nonce: String): IdTokenResult }`,
  `sealed interface IdTokenResult { data class Token(val idToken: String); object Cancelled; object NoAccount; data class Failed(val kind: String) }`.
  The implementation uses `GetGoogleIdOption.Builder().setServerClientId(webClientId).setNonce(nonce).setFilterByAuthorizedAccounts(false).setAutoSelectEnabled(false)`.
- UI rules: the gate (full screen `SignInScreen`) shows when the selected environment is prod, `anonymousAccess == "closed"` and
  the state is `SignedOut`; with `browse` the app stays usable and Settings shows a "Sign in" row. Settings, when signed in:
  "Signed in as <displayName> (<role>)" and "Sign out". When `googleWebClientId` is null the screen says "Sign-in is not set up
  for this server." and offers no button. Messages: not invited -> "This account is not invited."; rate limited -> "Too many
  attempts, try again in a minute."; unavailable -> "Could not reach the server."; cancelled -> no message; no account ->
  "Add a Google account to this phone to sign in."

- [ ] **Step 1: Write the failing tests** (fake provider, fake repository): `signInSuccessMovesToSignedIn`;
  `cancelledCredentialLeavesSignedOutWithoutExchange`; `noAccountShowsAddAccountMessage`; `notInvitedShowsCopy`;
  `missingClientIdDisablesSignIn`; `gateShownOnlyForClosedProdSignedOut` (dev -> no gate, browse -> no gate, closed+signed in ->
  no gate); Settings: `accountRowShowsNameRoleAndSignOut`.
- [ ] **Step 2: Run** `.\gradlew :app:testDebugUnitTest --no-daemon --tests "*SignIn*" --tests "*Settings*"` — FAIL.
- [ ] **Step 3: Implement**; the Credential Manager call runs on the activity passed in (never stored in the ViewModel).
- [ ] **Step 4: Run** the full unit suite and `assembleDebug` — PASS.
- [ ] **Step 5: Commit** — `feat(android): Sign in with Google, sign-in gate and account row`

### Task 5: Debug-only CA trust, backup exclusion, docs

**Files:**
- Create: `AndroidClient/app/src/debug/res/xml/network_security_config.xml` (base config: `system` + `user` trust anchors,
  cleartext permitted as today) and the debug manifest attribute `android:networkSecurityConfig` (debug source set only; release
  keeps system anchors). Modify: `app/src/main/res/xml/backup_rules.xml` and `data_extraction_rules.xml` (exclude the
  `auth_sessions` DataStore file, `datastore/auth_sessions.preferences_pb`, from cloud backup and device transfer: the Keystore
  key does not travel, so a restored copy could never decrypt).
- Docs: `deploy/staging/README.md` (Android on staging: install `state/caddy-root.crt` on the phone as a user CA, debug build,
  the LAN address given at `init`, add the environment in the app with `https://<lan ip>:18443`), `deploy/prod/README.md`
  (Android client per signing key; `GOOGLE_OAUTH_ANDROID_CLIENT_IDS`), `backend_api.md` (already from Task 1, check),
  `AndroidClient` docs if a README exists, the tracker row A7 (A7a/A7b split).
- Test: a unit test reading the merged debug/release manifests is not available on the JVM; instead
  `.\gradlew :app:processReleaseMainManifest` and a test in `app/src/test/.../BuildConfigSecurityTest.kt` that asserts
  `src/release` has no network security config and `src/debug/res/xml/network_security_config.xml` contains `<certificates src="user"`.

- [ ] **Step 1: Write the failing test** `BuildConfigSecurityTest` (file checks relative to the module dir).
- [ ] **Step 2: Run** it — FAIL. **Step 3:** add the files. **Step 4:** run the full unit suite, `assembleDebug`, `assembleRelease`
  (release with the CI keystore variables if present, else `assembleRelease` may be skipped and said so) — PASS.
- [ ] **Step 5: Commit** — `feat(android): debug builds trust user CAs for staging; session store not backed up; docs`

### Task 6: Staging acceptance with a phone (controller + owner)

Owner prerequisites: an **Android** OAuth client in the same Google project (package `com.memebrowser.app`, SHA-1 of
`AndroidClient/app/debug.keystore`), its client id in `GOOGLE_OAUTH_ANDROID_CLIENT_IDS` of `deploy/staging/env/staging.env`;
staging reachable from the phone on the LAN address (`python -m tools.staging init --lan-ip <workstation LAN ip>` in the main
checkout, which keeps every existing value, then `up`).

- [ ] Rebuild staging at the branch head. The stack's state lives in the main checkout and `staging.env` holds absolute paths
  to it, so: copy `deploy/staging/env/staging.env` from the main checkout into the worktree (restrict it to the owner with
  `icacls /inheritance:r /grant:r <user>:F`), run `python -m tools.staging up` **from the worktree** (images built from the
  branch, same volumes and state), set `memes.revision` to the branch head. Delete the copy after acceptance; after the merge,
  `up` again from the main checkout.
- [ ] Phone, debug build: add environment `https://<lan ip>:18443`; the gate shows; sign in as the owner -> admin; browse works.
- [ ] Sign out -> gate again; sign in with the uninvited account -> "This account is not invited."; with the invited `user`
  account -> user.
- [ ] Switch to a built-in dev environment -> no gate, and the staging backend log shows no bearer request from the dev
  environment (privacy check script: no token, no email in logs/metrics).
- [ ] Record `docs/superpowers/reviews/2026-12-04-a7a-android-sign-in-acceptance.md`, tracker row.
