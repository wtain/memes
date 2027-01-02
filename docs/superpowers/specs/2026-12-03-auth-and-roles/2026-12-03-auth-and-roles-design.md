# Authentication, authorisation and roles (invite-only)

Status: implementation
Plan: `tracker.md` (one plan per phase: `docs/superpowers/plans/2026-12-03-a0-staging-stack.md`, `docs/superpowers/plans/2026-12-03-a1-identity-core.md`, later phases to write)
Originates from: `board/todo/135-no-auth-authz-on-api.md` (P0), `docs/security/admin-permissions-todo.md`,
open question 7 ("public exposure") of `docs/superpowers/specs/2026-11-12-environment-data-sync/2026-11-12-s5-prod-topology-and-roles.md`
Follow-ups: `docs/superpowers/specs/2026-12-29-guest-access-design.md`

## 1. Intent

The production backend on the VPS (`APP_STAGE=prod`) is open to anyone today. Access is controlled only by which routes
exist there: `Backend/app/stage_policy.py` serves 30 routes marked `READER` and answers 404 to the rest. The owner wants to open
prod to **friends they invite**, with **a few of those friends helping to curate**. Curation on prod is limited to three
contributions, **description notes, flag suggestions and image uploads**, and the owner reviews each one on dev before it has
any effect.

Success: only invited people can sign in. Each person has exactly one role. Every write a contributor makes is attributed to
them and stays a proposal until the owner accepts it. No password is stored anywhere. The web app and the Android app use the
same accounts.

## 2. Goals, non-goals, anti-goals

Goals
- Four roles, ordered: `anonymous` < `user` < `contributor` < `admin`. A route declares the minimum role it needs.
- Invite-only registration. An invite is an email address plus a role. A person registers by signing in with an identity
  provider (Google first) whose **verified** email matches an open invite.
- Contributors can, on prod: suggest or edit a description note for an image, suggest flagging an image (with a reason),
  and upload images. They can see their own suggestions and the status of each.
- The owner reviews contributions on dev (accept / reject; for a note, edit the text before accepting). The result reaches
  prod through the existing dev-to-prod sync.
- Admin on prod manages people: invite, change a role, disable a user, revoke their sessions. Changes take effect immediately.
- Web (cookie session) and Android (bearer token) use the same accounts.

Non-goals
- Public self sign-up, password login, account recovery flows, email sending infrastructure (an invite is shared out of band:
  the owner tells the friend "sign in with this Google account at <url>").
- Moving any other curation (batch jobs, ingestion review, profiles, duplicates, recut, comics) to prod. Admin curation stays
  on dev, as it is today.
- Authentication on dev. The workstation keeps running without a login (section 9).
- Linking reader activity (searches, saves, impressions, ratings) to user accounts. Activity stays anonymous in v1 (section 10).
- Per-user personalisation (history page, favourites).

Anti-goals (a failure even if everything "works")
- Any user's email, name, provider subject, session token or role appearing in a log line, a metric label or value, or a
  Caddy log (`docs/observability.md`, "Privacy rules").
- A contributor's write changing live data on prod or dev without the owner's decision.
- A route reachable at a lower role than intended because it was forgotten: the role policy must stay default deny, like
  the stage policy is today.
- Storing third-party passwords, or session tokens in a readable form in the database.

## 3. Constraints from the existing system

- **Stage policy** (`Backend/app/stage_policy.py`): one verdict per `(method, full path)`, enforced in the route handler (not
  a middleware), and default deny on prod (a route without a verdict makes the import fail). This design extends that
  table. It does not add a second mechanism.
- **Dev/prod sync** (`sync/registry.py`, `docs/sync-registry.md`): class D tables are dev-origin and overwritten on prod by a
  promote. Class P tables are prod-origin and copied to dev by a pull with `mirror_replace`, so dev's copy is replaced on every
  pull and decisions made on dev cannot be stored in a P table. Class X tables are dev-only. A new table needs a registry entry,
  and `tests/sync/` fails without one.
- **Decision 9** of the sync epic (README decisions log): `POST /api/uploads` is disabled on prod, so prod has no inbox
  and P4 pulls no inbox files. Contributor uploads on prod **reverse decision 9** (section 7.3).
- **Decision 27** (removals deferred): nothing is removed from prod yet. An accepted flag suggestion flags the image on dev,
  but the image **stays visible on prod until the removals phase ships** (section 7.2; accepted for v1, section 16).
- **Caddy edge** (`deploy/prod/edge/Caddyfile`): it answers 404 to PUT, PATCH and DELETE under `/api/*`, and it already deletes
  `Cookie`, `Authorization`, `Referer`, the URI and client addresses from both logs.
- **Rate limiter** (`Backend/app/services/rate_limit.py`) is per process, and prod runs four gunicorn workers (board item 139).
- **Three environments** (metal, general, it) are three separate prod stacks with three databases and three hostnames.
- `GET /api/diagnostics/capabilities` plus `Frontend/memes-frontend/src/features/visibility.ts` and Android's
  `FeatureVisibility.kt` already decide what the clients show. A feature shows only when the build flag and the capability
  agree.
- Prod roles in Postgres: the backend connects as `backend_app`, which writes only P tables (`deploy/prod/sql/roles.<env>.sql`,
  generated by `python -m sync.roles`).

## 4. Approaches considered

1. **Backend-owned login (chosen by the owner).** FastAPI runs the OIDC flow with Google itself (a standard library such as
   Authlib, or Google's token verification library for the Android ID token). Users, invites and sessions live in the prod
   database. The web app gets an httpOnly session cookie, and Android exchanges a Google ID token for a session token. Roles
   live in our database, and the route policy gains a minimum role per route. No new service runs on the VPS.
2. **Login at the proxy** (oauth2-proxy, Authelia or Pocket ID behind Caddy, with the backend trusting a user header).
   Rejected: Android would have to carry proxy cookies through a browser-style flow, roles would be split between the proxy and
   the app, and it adds another internet-facing container to secure.
3. **A hosted identity service** (Auth0, Clerk, Firebase Auth). Rejected: friends' emails would sit with a third party, it adds
   a vendor dependency, and a users table for roles and authorship is still needed.

## 5. Roles and the route policy

| Role | Who | Can do on prod |
|---|---|---|
| `anonymous` | not signed in | `auth.anonymous_access` = `closed` (default): health, capabilities, the login routes, and the share page plus the image bytes of a shared meme (`/api/share/{id}`, `/api/images/{id}`). **Owner decision:** an anonymous visitor of a share link gets an image-only page (the meme picture, its OG tags, and a "sign in for more" link to the meme page) instead of today's redirect to the SPA; a signed-in visitor is redirected as today. Only `share.py` changes; no meme-page route becomes `ANON`. `browse`: everything a reader can do today |
| `user` | invited friend | every current `READER` route: search, browse, meme-from-text, saves, telemetry, bug reports |
| `contributor` | invited curator | `user` + the contribution routes (section 7), including `POST /api/contributions/uploads` |
| `admin` | the owner (one or more) | `contributor` + the people routes (section 8). No batch, ingestion or other curation routes: those stay `DEV_ONLY` |

`ROUTE_POLICY` changes from `READER | DEV_ONLY` to a minimum role or `DEV_ONLY`:

```
("GET", "/api/images"): USER,
("GET", "/api/share/{image_id}"): ANON,
("POST", "/api/contributions"): CONTRIBUTOR,
("POST", "/api/people/invites"): ADMIN,
("POST", "/api/admin/batches/{batch_name}/run"): DEV_ONLY,
```

- On prod the route handler resolves the caller (section 6), and answers **401** when the caller is anonymous and the route
  needs more, **404** when a signed-in caller's role is too low (no advertising, as today), and **404** for `DEV_ONLY`.
- `auth.anonymous_access: browse` lowers every `USER` route to `ANON` at startup (a single switch, not per-route lines).
- Default deny: a route without a verdict still fails the prod import and `Backend/tests/test_stage_policy.py`.
- On dev nothing is enforced and the caller is a synthetic admin (section 9).
- The current `READER` constant is replaced, not kept as an alias. Every existing `READER` line becomes `USER`, except the
  `ANON` ones listed above.

### Addendum 2026-12-29: guest access replaces `browse`

`auth.anonymous_access` is now `closed` or `guest`; `browse` is removed. `guest` opens the routes marked `GUEST` in
`ROUTE_POLICY` (view and search) to signed-out visitors, under their own limits; every other route keeps its verdict.
The statements about `browse` in this spec no longer apply. Design: `../2026-12-29-guest-access-design.md`.

## 6. Identity, registration and sessions

### 6.1 Data (all in each environment's prod database)

| Table | Columns (essentials) | Notes |
|---|---|---|
| `users` | id uuid, email (lower-cased, unique), display_name, role, status `active`/`disabled`, created_at, last_login_at | one row per person per environment |
| `user_identities` | provider (`google`), subject (the provider's stable `sub`), user_id, linked_at; unique (provider, subject) | the account link; email can change at the provider, `sub` cannot |
| `invites` | id, email, role, created_by user_id, created_at, expires_at (default 14 days), claimed_at, claimed_by user_id, revoked_at | one open invite per email |
| `auth_sessions` | id, token_hash (sha256 of a 32-byte random token), user_id, client `web`/`android`, created_at, last_seen_at, expires_at, revoked_at | the token itself is never stored |

Sync classes: `users` is **P** (pulled to dev so the review queue can show who contributed). `user_identities`, `invites` and
`auth_sessions` are **prod-only and never pulled**. The registry has no class for that today: add one (for example `Q`,
"prod-only, never synced", prod writer `backend_app`), with its rendering in `docs/sync-registry.md`, its grants in
`roles.<env>.sql`, and its exclusion from backups if appropriate (session rows are worthless after a restore). The builder
picks the name.

### 6.2 Registration = claiming an invite

1. Admin creates an invite (email, role) on prod (section 8). The owner tells the friend out of band.
2. The friend signs in with Google. The backend verifies the ID token (issuer, audience = this environment's client id,
   expiry, signature via Google's JWKS) and requires `email_verified = true`.
3. If `(google, sub)` is already linked, that user is signed in (when `active`).
4. Otherwise, if an open, unexpired invite matches the verified email: create the `users` row with the invite's role, link the
   identity, mark the invite claimed, and sign in.
5. Otherwise refuse with one generic message ("this account is not invited"). Never say whether the email exists.
   Amended by [#329](https://github.com/wtain/memes/issues/329): only an account refusal (not invited, disabled) says so;
   every other refusal says "Sign-in was refused" (`backend_api.md`, "Authentication and roles").

Bootstrap: on startup, when `users` has no `admin`, the backend creates an admin invite for `AUTH_BOOTSTRAP_ADMIN_EMAIL`
(secret env, `.env.<env>` on the VPS), if one is set. Nothing else creates the first admin.

Further providers (GitHub, Apple, email magic link) slot in as additional `provider` values under the same invite rule.
They are out of scope for v1.

### 6.3 Web login (authorization code flow, PKCE)

- `GET /api/auth/login/google?next=<path>` sets a short-lived signed `state`+PKCE cookie and redirects to Google.
  `next` must be a same-origin relative path.
- `GET /api/auth/callback/google` validates state, exchanges the code, runs 6.2, sets the session cookie and redirects to `next`.
- Cookie: `__Host-memes_session`, `Secure`, `HttpOnly`, `SameSite=Lax`, `Path=/`, lifetime 30 days sliding (renewed when
  older than 1 day; `last_seen_at` updated at most once per hour per session to avoid a write per request).
- CSRF: every non-GET route on prod requires the `Origin` header to equal the environment's own origin when the request
  carries a cookie (bearer requests are exempt). With `SameSite=Lax` this is enough.
- `POST /api/auth/logout` revokes the session. `GET /api/auth/me` returns `{user: {displayName, role} | null}` (no email).
- This needs a same-origin setup (SPA and API on one host behind Caddy). The prod web build already uses the edge host, so
  `cors.allow_credentials` stays false.

### 6.4 Android login

- Google sign-in through Android Credential Manager (Sign in with Google), requesting an ID token for this environment's
  **web** client id (the audience the backend checks).
- `POST /api/auth/token/google {idToken}` runs 6.2 and returns `{sessionToken, expiresAt, user}`. The app sends
  `Authorization: Bearer <token>` only to the host of the environment it signed in to (the OkHttp interceptor in
  `NetworkModule` must not leak it to another environment's host).
- Tokens are stored per environment, encrypted with the Android Keystore. A 401 clears the token and shows sign in.
- Built-in LAN environments (dev) never show sign in. Prod environments are those whose capabilities say `stage: prod`.

### 6.5 Rate limits and abuse

The login, callback and token routes get a per-IP limit. Because of board item 139 the per-process limiter is acceptable for an
invite-only audience (the effective limit is 4x). The design does not depend on fixing 139, and it does not fix it. Failed
sign-ins count as a bounded-label metric (`reason` ∈ {not_invited, disabled, invalid_token, unverified_email, other}).

## 7. Contributions

All contribution writes use **POST** (the edge refuses PUT/PATCH/DELETE under `/api/*`, and this keeps that rule intact).

### 7.1 Data

| Table | Class | Columns (essentials) |
|---|---|---|
| `contributions` | P | id uuid, user_id, kind `note`/`flag`/`upload`, image_id (null for upload), payload (note text; flag reason from a fixed list + optional comment; upload: file name, sha256, size), payload_sha256, status `pending`/`withdrawn`/`superseded`, superseded_by (nullable id), created_at, status_changed_at |
| `contribution_decisions` | D | contribution_id, decision `accepted`/`rejected`, comment (optional, shown to the contributor), decided_at |

The decision lives in a separate D table because P tables are mirror-replaced on dev at every pull. There is no foreign key
from `contribution_decisions` to `contributions` (different origins; a mirror-replace would otherwise cascade or fail).

Rules (my calls, made to close the races between prod edits and dev review):
- **A payload is immutable.** Re-submitting creates a new row and marks the previous pending row `superseded` with
  `superseded_by` set. Withdrawing sets `withdrawn`. Rows are never deleted on prod in v1.
- A decision records the `payload_sha256` it was made on. Prod ignores a decision whose hash does not match the row.
- The dev review only offers accept/reject for rows pulled as `pending`. Withdrawn or superseded rows are shown greyed out
  and cannot be decided.
- Race: a contributor withdraws after a pull, before the owner decides. **The owner's decision wins**: the note or flag is
  applied on dev, and prod shows the decision. The withdraw is a request, not a veto. The contributor UI says so ("may already
  be under review").
- Status shown on prod: the matching decision if there is one, else the row's own status.

### 7.2 Behaviour

- **Note**: a contributor proposes full replacement text for the image's description note (prefilled in the UI with the
  current note). On dev the review shows the current note, the proposal and a diff. Accepting opens the text for editing and
  writes it as the image's `description_notes` row through the existing note route logic. The next promote ships it, and the
  next `description_pipeline` run on dev rebuilds note lemmas, embeddings and tags as for any owner edit.
- **Flag suggestion**: reason from the existing flag reasons that make sense for a reader (duplicate of an image (with
  `duplicateOf`), not a meme, offensive, broken image, other + comment). Accepting runs the normal dev flag
  (`mark_flagged`), including the popularity absorption when `duplicateOf` is given. Because of decision 27 the image is no
  longer promoted but **stays on prod** until removals ship (accepted, section 16).
- **Withdraw**: a contributor can withdraw their own pending contribution (`POST /api/contributions/{id}/withdraw`), see the rules in 7.1.
- **Limits**: at most one pending note and one pending flag per (user, image). Re-submitting supersedes the pending one (7.1).
  Maximum note length = the existing note limit. Per-user daily caps (setting `contributions.daily_cap`, default 200).
- **Visibility**: a contributor sees only their own contributions (`GET /api/contributions/mine`). Other users never see
  pending suggestions. The live note shown to everyone is the promoted one.

### 7.3 Uploads on prod (reverses decision 9)

- A new route `POST /api/contributions/uploads` (`CONTRIBUTOR`) shares the upload service with `POST /api/uploads`, which stays `DEV_ONLY` (and blocked at the edge as `/api/uploads*`). It writes into a prod inbox directory (a new path outside `BASE_PATH`,
  like `BUG_REPORTS_PATH`), with the same validation as today, and records one `contributions` row of kind `upload`.
- The pull fetches prod inbox files the same way it fetches bug reports (the gate's `pull-list`/`pull-tar`, sha256 check, age
  threshold, size caps) and drops them into dev's `PATH_INGESTION_SOURCE`. Each pulled file is deleted on prod only after dev
  confirms its sha256 (the builder designs the acknowledgement within the gate's existing model). Until then nothing is ever
  removed from prod.
- On dev the files go through the normal ingestion bulks. The owner marks the upload contributions accepted or rejected in
  the same review queue. Automatic linking of an upload to the image it became is out of scope for v1.
- Update the sync epic's decisions log (decision 9 superseded) and `docs/sync/pull.md`.

### 7.4 Review on dev

A dev-only page `/admin/contributions` (and its routes under `/api/admin/contributions`, `DEV_ONLY`): a queue of pulled
contributions with no decision, filterable by kind and contributor (display name from the pulled `users`), showing the image
and current state, with accept, reject and comment. Decisions are written to `contribution_decisions` on dev and reach prod
with the next promote. The contributor's status therefore changes on prod after a pull, a review and a promote.

## 8. People management on prod (admin)

The one admin surface on prod. Routes under `/api/people/*` (`ADMIN`; deliberately not under `/api/admin*`, which the edge keeps refusing as a whole, see 12), page `/admin/people` (prod and dev builds;
on dev it lists the pulled users read-only):

- list users (display name, email, role, status, last login), list invites (open, claimed, expired, revoked)
- create an invite (email, role), revoke an invite
- change a user's role, disable or re-enable a user (disable revokes all their sessions at once), revoke all sessions of a user
- an admin cannot demote or disable themselves (avoids locking the last admin out)

Every people action writes a row to an `auth_audit` table (prod-only class, like the sessions): actor, action from a fixed
set, target user id, time. No emails are stored in the audit row.

## 9. Dev stage

Dev keeps no login: `APP_STAGE` unset or `dev` resolves every caller to a synthetic `admin` (no row in `users`). The
`/admin/contributions` review and every existing dev route keep working without change. Phone sync to dev LAN backends is
unaffected. Securing dev (LAN exposure) is a separate decision, not part of this epic.

## 10. Privacy

- Reader activity stays unlinked to accounts in v1 (owner decision 6): `search_history`, `meme_saves`, `meme_impressions`, `meme_text_ratings`
  get no user column.
- Emails are visible only to admins (people page) and on dev through the pulled `users`. `GET /api/auth/me` and the
  contributions API return display names only.
- No email, user id, session id or provider subject in logs or metrics. The existing layered privacy tests
  (`docs/observability.md`) get a case with a distinctive email and token.
- `users` on dev holds friends' emails: the same handling rules as `search_history` (no agent gets the main
  `DATABASE_URL`). Note this in `docs/security/admin-permissions-todo.md`.

## 11. Clients

Web (`Frontend/memes-frontend`):
- Sign-in page and account menu (display name, role, sign out). With `anonymous_access: closed`, an anonymous visitor on
  prod sees the sign-in page except on share links.
- Capabilities (`GET /api/diagnostics/capabilities`) gain `role` and the features it unlocks (`contribute`, `upload`,
  `managePeople`). New entries in `features/visibility.ts`.
- Meme page: "Suggest a note" and "Suggest flag" for contributors. "My suggestions" page. The upload page on prod for
  contributors. The people page for admins. On dev, the contributions review page.

Android:
- Sign in per prod environment (6.4), account row in settings, sign out.
- Contributor actions on the meme screen (note, flag), My suggestions, and upload from the existing sync code pointed at a
  prod environment. `FeatureVisibility.kt` entries mirror the web ones.

Shared types: new schemas in `shared/schemas/` for `me`, contributions, invites and people, regenerated into TypeScript,
Kotlin and Python (CLAUDE.md, "Type generation"). Update `backend_api.md`.

## 12. Configuration and deployment

- `.env.<env>` on the VPS (secrets): `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `AUTH_STATE_SECRET`,
  `AUTH_BOOTSTRAP_ADMIN_EMAIL`. One Google OAuth web client per environment hostname (redirect URI
  `https://<host>/api/auth/callback/google`); the Android app's package and signing SHA-1 registered as an Android client in
  the same Google project (the stable debug key from commit 20f8c201 and the release key).
- Tracked settings: `auth.anonymous_access` (`closed`|`browse`), `auth.session_days` (30), `auth.invite_days` (14),
  `contributions.daily_cap` (200).
- Caddy: the `@unmounted` block (`/api/admin*`, `/api/uploads*`, ...) stays as it is; the new prod routes live under `/api/auth/*`, `/api/people/*` and `/api/contributions/*` for that reason (my call: keeps the P5 defence in depth intact). Add those prefixes to the Caddyfile tests that check what passes, and confirm the log filter already covers cookies and the callback's `code`/`state` query string (it deletes the URI).
- Prod Postgres grants: `backend_app` gets write on the new P and prod-only tables; `sync_writer` on
  `contribution_decisions`; regenerated by `python -m sync.roles`.
- Each environment is independent: a person invited on `general` has no account on `metal`.

## 13. Testing and the local staging stack

Dev runs without login (section 9), so the dev environments cannot show any of this working. The prod stack has also never run
end to end anywhere: the sync epic's P2 to P5 were tested with containers and fakes only (its tracker: "no real VPS"). This
epic therefore adds a **local staging stack**: the real prod configuration running in Docker on the workstation.

Three layers, cheapest first:

1. **API tests (mocked DB, `Backend/tests/`)**: a role matrix test that walks every route in `ROUTE_POLICY` and asserts the
   status for each caller (anonymous, user, contributor, admin, disabled, expired session, revoked session) with
   `APP_STAGE=prod`, plus `anonymous_access: browse`. A **fake identity provider** in the tests (a generated RSA key, a JWKS
   served by a stub, ID tokens signed with it) covers the web callback and the Android token exchange: invited, not invited,
   unverified email, wrong audience, expired, replayed nonce, already linked, disabled. The privacy tests get a distinctive
   email and token and assert neither appears in logs or `/metrics`.
2. **Integration tests (`ocrdb_test`)**: migrations, the invite claim under concurrency (two workers claiming the same invite),
   contributions and the supersede/withdraw rules, and the grants: the new tables used through the `backend_app` role
   generated by `python -m sync.roles` (the existing write-set test pattern). The sync parts (registry class, pull of
   `contributions`/`users`, promote of `contribution_decisions`, inbox file pull) extend `tests/integration/sync/`.
3. **Local staging stack (manual and end-to-end)**: `deploy/staging/`, reusing `deploy/prod/compose.yaml` and the edge
   Caddyfile through a staging overlay, not a fork, so it tests what ships:
   - one environment only (my call: a clone of `it`, the smallest), backend with `APP_STAGE=prod`, its own Postgres,
     provisioned with `postgres/provision.sh` and the generated roles, and Caddy with `tls internal` on
     `https://localhost:<port>`. The `__Host-` cookie needs HTTPS, and Google accepts `localhost` redirect URIs.
   - a real Google OAuth client for staging (redirect `https://localhost:<port>/api/auth/callback/google`) so the owner can
     try the real sign-in with their own account and a second test account. Optional: a mock OIDC container for scripted
     end-to-end runs, enabled by a staging-only setting `auth.test_provider`. The backend refuses to start with it when the
     host is not loopback, and `sync.release verify` fails if it is set on the VPS.
   - the sync runs between a **dev-side clone database** (not the live `it` dev database: a pull mirror-replaces dev's P
     tables) and the staging Postgres, through the existing tunnel and gate code pointed at local ports, so promote, pull,
     the contributions round trip and the inbox file pull are rehearsed for real.
   - Android: the phone reaches the stack on the workstation's LAN address. Debug builds trust user-installed CAs (network
     security config, debug only) so Caddy's internal CA can be installed on the test phone; release builds do not.
   - Ports: picked free at build time and recorded in `environments/Environments.md` as a staging row (no clash with the
     always-on dev ports, the tunnel ports or the observability ports).
   - Commands: `up`, `seed` (promote from the clone), `down`, `reset`; documented in `deploy/staging/README.md`. Secrets in
     an untracked `deploy/staging/env/*.env`, like prod.

   The staging stack is also the place to rehearse every later prod release, which is why it gets its own phase rather than
   being a test fixture.

## 14. Suggested phases (for the plan)

0. **A0 Local staging stack** (section 13, layer 3), first, so every later phase can be tried on it. It is useful even before
   auth exists: it is the first end-to-end run of the prod stack and the sync.
1. **A1 Identity core**: tables + migration, registry entries (with the new prod-only class), role policy replacing
   READER, session resolution, Google web flow, `me`/logout, bootstrap admin, `anonymous_access`, privacy tests.
2. **A2 People management**: admin routes, audit, `/admin/people` page.
3. **A3 Web sign-in UX**: sign-in page, account menu, capabilities with role, visibility.
4. **A4 Contributions on prod**: API + web UI for notes and flags, My suggestions.
5. **A5 Review on dev and sync**: `contribution_decisions` (D), pull of `contributions`/`users`, promote of decisions,
   `/admin/contributions`.
6. **A6 Uploads on prod**: prod inbox, gate pull of inbox files, attribution, decision 9 superseded.
7. **A7 Android**: Credential Manager sign-in, token storage and interceptor, contributor actions.
8. **A8 Rollout**: Google client setup per environment, runbook in `deploy/prod/README.md`, docs updates
   (`backend_api.md`, `admin-permissions-todo.md` rewritten around the real model, board item 135 closed).

A0 comes first. A1 to A3 make prod safe to share with friends on their own. A4 to A6 add curation. A7 can follow A3 at any
point. Each phase is accepted on the staging stack, not only by its tests.

## 15. Left to the builder

- Library choice for OIDC and JWT verification, as long as it verifies the signature, issuer, audience, expiry and nonce.
- Name of the prod-only sync class and how the registry, render and roles generators express it.
- The exact flag reason list (subset of the existing reasons plus `other`).
- The acknowledgement mechanism for deleting pulled inbox files on prod, within the gate's existing model.
- UI layout of the new pages, within the existing design system.
- How the sync tool is pointed at the staging pair (settings overlay, ssh config entries for a local sshd container, or both),
  as long as it can never reach the three live dev databases or the VPS by accident.

## 16. Owner decisions (2026-12-03)

1. Registration: invite by email, login through an identity provider (Google first); the verified email claims the invite.
2. Contributors curate on prod through three proposal kinds only (notes, flag suggestions, uploads), reviewed by the owner on dev.
3. Approach 1, backend-owned login.
4. Accepted flag suggestions do not hide an image on prod until the removals phase of the sync epic (decision 27) ships:
   **accepted for v1**. The contributor UI shows "accepted" with a hint that the meme leaves the site with a later update.
5. Share links for anonymous visitors: **image-only page** (section 5).
6. Reader activity stays **anonymous** in v1 (section 10); only contributions are attributed.
7. Testing: a local staging stack with the prod configuration (section 13), as phase A0.

## 17. Follow-ups (not in this epic)

Recorded at the owner's request (2026-12-03). Each becomes its own spec; the v1 design above keeps the door open for them.

1. **Self registration.** Let people sign up without an invite (for example with an approval queue, a waitlist or an invite
   code). v1 keeps it possible: `users` and `user_identities` do not depend on an invite existing, and the claim step is the
   only place that requires one. Needs abuse handling v1 skips (rate limits that work across workers, board item 139; CAPTCHA
   or approval), terms and privacy text, and account deletion.
2. **Move administration processes to prod.** Run curation (ingestion review, duplicates, profiles, batch triggers) on prod
   instead of the workstation. This changes the sync model at its root (class D tables become prod-written), the Caddy
   `@unmounted` block, the `backend_app` grants and the batch infrastructure on the VPS (models, GPU, Ollama). Needs its own
   design, starting from the sync epic's decisions.
3. **Trusted power users.** A new role between `contributor` and `admin` (working name `curator` or `moderator`) for trusted
   friends, with some admin permissions: for example decide contributions directly on prod, accept their own notes without
   review, invite people. v1's ordered roles and minimum-role route policy take a new role as one enum value plus route lines.
   Deciding on prod depends on follow-up 2 (or a narrow version of it for contribution decisions).
