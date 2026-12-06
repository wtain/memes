# A3 Web sign-in UX Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On a prod build the web app shows a sign-in page to a signed-out visitor (when `auth.anonymous_access` is `closed`), an account
menu with sign out to a signed-in one, and hides or shows role-gated features from what the backend says the caller may do.

**Architecture:** The backend's capabilities answer becomes per caller (`role`, and feature flags that already account for the
caller's role). The web app gets one `AuthProvider` (state from `GET /api/auth/me`, 401 watcher), a `/signin` page, a gate around the
layout and an account menu. `features/visibility.ts` learns two role-gated features (`contribute`, `people`) that stay hidden until
the capabilities answer says otherwise.

**Tech Stack:** FastAPI (capabilities), React 19 + React Router, Vitest + Testing Library, the generated types (`shared/schemas/`).

**Spec:** `docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md` (sections 5, 6.3, 11 Web). A1 contract:
`backend_api.md`, "Authentication and roles". Order: **A3 runs before A2 and A4** (their pages use `useAuth` and the new features).

## Global Constraints

- The sign-in refusal text is the backend's generic one, shown as "This account is not invited." and never anything about whether an
  email exists. `GET /api/auth/me` returns display name and role only, never the email.
- A feature shows only when the build flag AND the capability agree (`visibility.ts`); a capability can only reduce. **New rule:** a
  role-gated feature (`contribute`, `people`) is hidden on prod while the capabilities answer is missing.
- A dev build (no `VITE_STAGE=prod`) never calls `/api/auth/*`, never shows sign in and treats the caller as admin (spec 9).
- `next` is a same-origin relative path only (one leading `/`, no `//`, no `\`, no scheme, at most 512 characters), checked on the way
  in (`/signin?next=`) and again before navigating.
- Web checks before each commit, from `Frontend/memes-frontend`: `tsc -b`, `eslint src/ --max-warnings 0`, `vitest run`. If
  `shared/schemas/` changes: `bash ../generate-types.sh` and the Kotlin and Python trees (CLAUDE.md, "Type generation"). Effects must
  survive the StrictMode double mount; refs are touched only in handlers and effects (CLAUDE.md, Frontend).
- Backend: no route is added here, so `ROUTE_POLICY` is unchanged; `backend_api.md` documents the capabilities change.

## Review Focus

1. Open redirect through `next` (`//evil.example`, `/\evil.example`, `https://evil.example`, `javascript:alert(1)`, a 600-character
   path): every one lands on `/`. Pinned in Task 3 (`safeNext`).
2. A redirect loop or a flash of private content: anonymous on a closed server goes to `/signin` once and stays; while the state is
   loading nothing from the app renders; `/signin` itself is never gated. Pinned in Task 4.
3. The capabilities call fails (server down, 5xx): the prod build shows "Can't reach the server" with a retry button, **not** the app
   with everything visible (this replaces today's "build flag alone decides"). Pinned in Task 4.
4. The session ends while the page is open (a 401 from any call): the person is taken to sign in with the current page as `next`, and
   after signing in lands back on it. Pinned in Task 3 and Task 4.
5. Sign out then the browser's Back button: no private page from memory is shown to the signed-out person (full page navigation to
   `/signin`, not a client-side route change). Pinned in Task 5.

---

### Task 1: Backend: capabilities per caller

**Files:**
- Modify: `shared/schemas/capabilitiesresponse.schema.json` (new required `role`; two new required booleans in `CapabilitiesFeatures`:
  `contribute`, `managePeople`); regenerate TypeScript, Kotlin and Python.
- Modify: `Backend/app/api/diagnostics.py` (`capabilities` resolves the caller with `Depends(current_caller)`; `_feature_served(routes,
  caller)`), `backend_api.md`.
- Test: `Backend/tests/test_capabilities.py` (extend), `Backend/tests/test_route_roles.py` (capabilities stays `ANON`).

**Interfaces:**
- Produces (HTTP): `GET /api/diagnostics/capabilities` -> `{stage, environment, features, auth, role}` with `role` one of
  `"anonymous" | "user" | "contributor" | "admin"` (dev: `"admin"`). Response header `Cache-Control: private, no-store` (it now varies
  with the cookie).
- `_feature_served(routes, caller) -> bool`: dev: true; prod: every route has a verdict, none is `DEV_ONLY`, and
  `caller.role >= MIN_ROLE[effective_verdict(verdict)]` for each. This also makes the existing flags per caller (an anonymous visitor of a
  closed server sees `memeFromText: false`, which is harmless because the gate shows nothing to them anyway).
- New `_FEATURE_ROUTES` entries: `"contribute": (("POST", "/api/contributions/notes"),)` and `"managePeople": (("GET",
  "/api/people/users"),)`. Those routes do not exist yet (A4, A2), and a route without a verdict counts as not served, so both flags are
  `false` until the phase that adds the route; no change is needed here when they land.

- [ ] **Step 1: Failing tests:** `test_capabilities_role_per_caller` (the probe with a patched resolver per role: the `role` field);
  `test_capabilities_dev_is_admin`; `test_feature_flags_follow_the_callers_role` (patch `ROUTE_POLICY` with a temporary
  `("GET", "/api/people/users"): ADMIN` and `("POST", "/api/contributions/notes"): CONTRIBUTOR`; `managePeople` true only for admin,
  `contribute` true for contributor and admin, both false for user and anonymous); `test_capabilities_not_cacheable` (the header);
  the response validates against the schema.
- [ ] **Step 2: Run** `cd Backend && pytest tests/test_capabilities.py -v` - FAIL.
- [ ] **Step 3: Implement**; regenerate the three type trees (`git diff Frontend/memes-frontend/src/types/generated/` shows only the new
  fields); update `backend_api.md` (the capabilities section and the 200 example).
- [ ] **Step 4: Run** `cd Backend && pytest` (whole Backend root) - PASS.
- [ ] **Step 5: Commit** `feat(auth): capabilities carry the caller's role and role-aware feature flags`.

### Task 2: Visibility with roles

**Files:**
- Modify: `Frontend/memes-frontend/src/features/visibility.ts`, `features/capabilities.ts`, `features/FeaturesProvider.tsx`,
  `features/useFeature.ts`
- Test: `features/visibility.test.ts`, `features/FeaturesProvider.test.tsx`

**Interfaces:**
- `Feature` gains `"contribute"` (note and flag suggestion controls on the meme page, "My suggestions") and `"people"` (`/admin/people`).
  `CAPABILITY.contribute = "contribute"`, `CAPABILITY.people = "managePeople"`; both are in `SHOWN_ON_PROD`.
- `isFeatureVisible(feature, stage, capabilities)` keeps its signature. New rule inside: for `contribute` and `people` on a prod build, a
  `null` capabilities answer hides the feature (fail closed); every other feature keeps "null leaves the build flag alone" **only until
  Task 4 replaces that case with the unreachable screen**.
- `ROUTE_FEATURES` gets `["/admin/people", "people"]` **before** `["/admin", "admin"]` and `["/my-suggestions", "contribute"]`.
  `featureForPath` returns the first matching prefix (verified in the code), so the order of the table matters and the specific entry goes first.
- `fetchCapabilities(baseUrl, signal)` now returns `CapabilitiesSnapshot | null` where `type CapabilitiesSnapshot = { features:
  CapabilitiesFeatures; role: Role; auth: CapabilitiesAuth }` and `type Role = "anonymous" | "user" | "contributor" | "admin"`. The
  context value becomes `{stage, capabilities: CapabilitiesFeatures | null, role: Role | null, auth: CapabilitiesAuth | null, status:
  "loading" | "ready" | "failed", reload(): void}`. `useFeature` keeps returning a boolean.

- [ ] **Step 1: Failing tests:** `featureForPath("/admin/people")` is `people` and `featureForPath("/admin/batches")` is still `admin`;
  `contribute` and `people` are hidden on prod with `capabilities === null`, hidden with the flag false, shown with it true; dev shows
  both whatever the capabilities say; provider test: a failed load sets `status: "failed"`, `reload()` loads again.
- [ ] **Step 2: Run** `vitest run src/features` - FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tsc -b`, `eslint src/ --max-warnings 0`, `vitest run` - PASS.
- [ ] **Step 5: Commit** `feat(web): role-gated features and the capabilities snapshot`.

### Task 3: Auth state, the 401 watcher and `safeNext`

**Files:**
- Create: `src/auth/AuthProvider.tsx`, `src/auth/useAuth.ts`, `src/auth/authFetch.ts`, `src/auth/safeNext.ts`
- Modify: `src/api/http/HttpMemesApi.ts` (every `fetch(` becomes `authFetch(`; a mechanical change), `src/main.tsx` (provider order:
  `FeaturesProvider` > `AuthProvider`)
- Test: `src/auth/AuthProvider.test.tsx`, `src/auth/authFetch.test.ts`, `src/auth/safeNext.test.ts`

**Interfaces:**
- `safeNext(value: string | null | undefined): string`: the value when it is a single-slash relative path within the limits, else `"/"`.
- `authFetch(input, init?) -> Promise<Response>`: `fetch` that, on a 401 from a same-origin `/api/` URL (prod builds only), dispatches
  `window.dispatchEvent(new Event("memes:unauthorized"))` once per second at most and returns the response unchanged.
- `useAuth(): { status: "loading" | "anonymous" | "signedIn" | "unavailable"; user: { displayName: string; role: Role } | null;
  signIn(next?: string): void; signOut(): Promise<void>; refresh(): Promise<void> }`. `signIn` sets `window.location` to
  `/api/auth/login/google?next=<encoded safeNext>`; `signOut` POSTs `/api/auth/logout` (same-origin; the browser sends the Origin header)
  and then `window.location.replace("/signin")` (a full navigation). On a dev build `status` is `"signedIn"` with `{displayName:
  "Local admin", role: "admin"}` and nothing is fetched. A `memes:unauthorized` event on prod sets `anonymous` and refetches `me` once.
  `/api/auth/me` failing (network, 5xx) sets `unavailable`.

- [ ] **Step 1: Failing tests:** `safeNext` for the five hostile values and a normal `/memes/abc?x=1`; `authFetch` dispatches once for two
  401s within a second and not for a 500, a cross-origin 401 or a dev build; provider: signed-in and anonymous answers of `me`, event ->
  anonymous, `me` 500 -> `unavailable`, dev build makes no request, StrictMode double mount makes one `me` request.
- [ ] **Step 2: Run** `vitest run src/auth` - FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tsc -b`, `eslint src/ --max-warnings 0`, `vitest run` - PASS (the existing `HttpMemesApi.*.test.ts` files mock the
  global `fetch` and must pass unchanged).
- [ ] **Step 5: Commit** `feat(web): auth state, 401 watcher, safe next path`.

### Task 4: Sign-in page and the gate

**Files:**
- Create: `src/pages/SignInPage.tsx`, `src/auth/AuthGate.tsx`, `src/auth/UnreachableScreen.tsx`
- Modify: `src/app/router.tsx` (`/signin` route outside the gate; the layout wrapped in `AuthGate`)
- Test: `src/pages/SignInPage.test.tsx`, `src/auth/AuthGate.test.tsx`

**Interfaces:**
- `SignInPage`: heading "Sign in", one button "Sign in with Google" (`data-testid="signin_google"`) calling `signIn(next)` with
  `safeNext(searchParams.get("next"))`; `?error=not_invited` shows "This account is not invited."; any other `error` value shows "Sign-in
  failed. Try again." Already signed in: `<Navigate to={safeNext(next)} replace />`. Invite-only hint text: "Access is by invitation."
- `AuthGate({children})`: dev build or `auth.anonymousAccess === "browse"`: renders children. Prod, `closed`: `loading` (either the
  capabilities or `me`): a neutral full-page spinner; capabilities `failed` or `me` `unavailable`: `UnreachableScreen` ("Can't reach the
  server." and a "Try again" button that calls `reload()` and `refresh()`); `anonymous`: `<Navigate to={"/signin?next=" +
  encodeURIComponent(path + search)} replace />`; `signedIn`: children. On a `browse` prod server with capabilities failed the same
  `UnreachableScreen` shows.

- [ ] **Step 1: Failing tests:** each gate state above (including `/signin` rendering for an anonymous visitor without a loop and the
  `next` carrying path and query); the sign-in page for each `error` value; `signin_google` calls the auth function with the sanitised
  next; signed-in visitor on `/signin?next=//evil.example` goes to `/`.
- [ ] **Step 2: Run** `vitest run src/auth src/pages/SignInPage.test.tsx` - FAIL.
- [ ] **Step 3: Implement.** Retire the "null capabilities leaves the build flag alone" behaviour for prod builds: `FeatureRouteGuard`
  renders nothing private while `status` is not `ready`.
- [ ] **Step 4: Run** `tsc -b`, `eslint src/ --max-warnings 0`, `vitest run` - PASS.
- [ ] **Step 5: Commit** `feat(web): sign-in page and the gate`.

### Task 5: Account menu and docs

**Files:**
- Create: `src/auth/AccountMenu.tsx`
- Modify: `src/app/AppLayout.tsx` (right end of the main nav), `docs/` (nothing new; `backend_api.md` done in Task 1), `deploy/staging/README.md` (one
  line: the web sign-in is at `https://<lan-ip>:18443/signin`)
- Test: `src/auth/AccountMenu.test.tsx`, `src/app/AppLayout.test.tsx` (extend)

**Interfaces:**
- `AccountMenu`: renders nothing on a dev build. Signed in: a button with the display name and the role label ("Admin", "Contributor",
  "User") opening a menu with "Sign out" (`data-testid="signout"`). Anonymous on a `browse` server: a "Sign in" link to
  `/signin?next=<current path>`. The role label is text, never colour alone.

- [ ] **Step 1: Failing tests:** names and role labels for the three roles; sign out calls `signOut` and, in the mocked window, ends in
  `location.replace("/signin")`; nothing on a dev build; the menu is keyboard operable (Enter opens, Escape closes).
- [ ] **Step 2: Run** `vitest run src/auth src/app` - FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tsc -b`, `eslint src/ --max-warnings 0`, `vitest run`; build with `VITE_STAGE=prod pnpm build` and confirm it succeeds - PASS.
- [ ] **Step 5: Commit** `feat(web): account menu with sign out`.

### Task 6: Acceptance on the staging stack (owner checklist)

**Files:**
- Create: `docs/superpowers/reviews/2026-12-06-a3-web-sign-in-ux-acceptance.md`
- Modify: `docs/superpowers/specs/2026-12-03-auth-and-roles/tracker.md`, `docs/superpowers/specs/2026-12-03-auth-and-roles/owner-checklist.md`

- [ ] **Step 1: Rebuild staging** (`python -m tools.staging up`), open `https://<lan-ip>:18443/` in a private window.
- [ ] **Step 2: Check and record:** signed out: redirected to `/signin`, no app content flashes; a deep link
  `/memes/<id>` signs in and returns to it; an uninvited Google account shows "This account is not invited."; the invited account lands
  in the app, the menu shows its name and role; Sign out ends on `/signin` and Back shows no private page; with the stack stopped the page
  says "Can't reach the server" and "Try again" works after `up`; `auth.anonymous_access: browse` (set in the staging override) shows the
  app with a "Sign in" link; a shared meme link still opens the image-only page.
- [ ] **Step 3: Commit** `docs(auth): A3 acceptance on staging`.
