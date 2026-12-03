# A1 Identity Core Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On prod, only invited people who signed in with Google can use the app, each with one role (`user`, `contributor`, `admin`), enforced per route by the existing route policy; dev behaves as today.

**Architecture:** A new package `Backend/app/auth/` (roles, tokens, sessions, Google verification, invite claim, caller resolution, bootstrap) and a router `Backend/app/api/auth.py`. `ROUTE_POLICY` verdicts become a minimum role or `DEV_ONLY`; `StageRoute` resolves the caller from the session cookie or bearer token and answers 401/404. Four new tables: `users` (sync class P) and `user_identities`, `invites`, `auth_sessions` (new sync class Q, prod-only).

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic, PyJWT[crypto] (`PyJWKClient`), stdlib `hmac`/`hashlib`/`secrets`/`urllib`, pytest (mocked DB + `prod_app_probe.py` subprocess), integration tests on `ocrdb_test`.

**Spec:** `docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md` (sections 5, 6, 9, 10, 12, 13 layers 1-2) and `tracker.md` (decisions made while planning).

## Global Constraints

- Roles, ordered: `anonymous` < `user` < `contributor` < `admin`. Verdict values: `ANON`, `USER`, `CONTRIBUTOR`, `ADMIN`, `DEV_ONLY`. `READER` is removed, not aliased.
- On prod: anonymous caller on a route needing more → **401** `{"detail": "Not authenticated"}`; signed-in caller with too low a role → **404** `{"detail": "Not Found"}`; `DEV_ONLY` → 404. Default deny (route without verdict fails the prod import) stays.
- `auth.anonymous_access`: `closed` (default) | `browse`; `browse` lowers every `USER` verdict to `ANON` at startup.
- `ANON` routes in `closed` mode: `GET /health`, `GET /api/diagnostics/health`, `GET /api/diagnostics/capabilities`, `GET /api/share/{image_id}`, `GET /api/images/{image_id}`, and the auth routes `GET /api/auth/login/google`, `GET /api/auth/callback/google`, `POST /api/auth/token/google`, `POST /api/auth/logout`, `GET /api/auth/me`. Every other former `READER` route becomes `USER`.
- Dev (`APP_STAGE` unset/`dev`): no enforcement; every caller is the synthetic `Caller(user_id=None, role="admin", display_name="dev")`; `GET /api/auth/me` returns it.
- Session token: 32 random bytes, `secrets.token_urlsafe(32)`; stored only as hex sha256. Cookie `__Host-memes_session`, `Secure`, `HttpOnly`, `SameSite=Lax`, `Path=/`, `Max-Age` = `auth.session_days` (30) days; renewed when older than `auth.session_renew_after_hours` (24); `last_seen_at` written at most every `auth.last_seen_write_minutes` (60).
- CSRF: on prod, a non-GET/HEAD request authenticated by cookie must carry `Origin` equal to one of `cors.origins`; otherwise **403** `{"detail": "Bad origin"}`. Bearer requests are exempt.
- Invites: email stored `strip().lower()`; default lifetime `auth.invite_days` (14); one open invite per email (partial unique index where `claimed_at IS NULL AND revoked_at IS NULL`).
- Google ID token: verify signature (JWKS `https://www.googleapis.com/oauth2/v3/certs`), `iss` ∈ {`https://accounts.google.com`, `accounts.google.com`}, `aud` == `GOOGLE_OAUTH_CLIENT_ID`, `exp`, and `nonce` when the web flow set one; require `email_verified is True`.
- Refusal for not invited / disabled / unverified / invalid token: one generic message `"This account is not invited."` (401 on the token route, a redirect to `/signin?error=not_invited` on the web callback). Never reveal which case.
- Secrets (env only, `.env.<env>` / compose env): `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `AUTH_STATE_SECRET` (≥ 32 chars), `AUTH_BOOTSTRAP_ADMIN_EMAIL` (optional). On prod, startup fails if the first three are missing.
- Privacy (`docs/observability.md`): no email, display name, user id, session id, token, provider subject, `code` or `state` in any log line, metric label or value. New metric `auth_signin_total{outcome}` with `outcome` ∈ {`ok`, `not_invited`, `disabled`, `invalid_token`, `unverified_email`, `rate_limited`, `other`}.
- Rate limit: new abuse scope `auth`, setting `abuse.auth_per_min: 10`, on the three sign-in routes.
- Contract rule from CLAUDE.md: every new route gets a `ROUTE_POLICY` line and is made with `make_router(...)`; `backend_api.md` updated; new schemas in `shared/schemas/` regenerated into TypeScript, Kotlin and Python; a new table gets its `sync/registry.py` entry and `python -m sync.render --write`, `python -m sync.roles --env <env>` for all three, `python -m sync.backup --write`.
- `Backend/requirements-backend.txt` is a full closure: add `PyJWT[crypto]` and its closure (`cryptography`, `cffi`, `pycparser`) pinned from a clean-venv `pip freeze`; add `PyJWT[crypto]` to root `requirements.txt`. Give any pip install a long explicit timeout (CLAUDE.md venv gotcha).

## Review Focus

- **Invite typed with different case or spaces** (`" Friend@Gmail.com "`) vs Google's `friend@gmail.com`: must claim. Test in Task 4 (`test_claim_matches_normalised_email`).
- **A disabled user (or revoked session) keeps a valid cookie**: next request is anonymous immediately (401 on `USER` routes, `me` → `null`), not 404 and not served. Test in Task 3 (`test_disabled_user_is_anonymous_immediately`).
- **Open redirect through `next`**: `//evil.example`, `/\evil.example`, `https://evil.example`, `javascript:`, empty and over-long values all fall back to `/`. Test in Task 5 (`test_next_is_same_origin_relative_only`).
- **Cross-site POST with the cookie** (no `Origin`, `Origin: null`, another origin): 403 before the handler runs; same request with a bearer token passes. Test in Task 3 (`test_cookie_write_needs_own_origin`).
- **Two first sign-ins for the same invite at once** (double click, two devices): exactly one user row, both requests end signed in as that user or the second gets the generic refusal, never a 500. Test in Task 4 (integration, `test_concurrent_claim_creates_one_user`).

---

### Task 1: Tables, migration and the prod-only sync class Q

**Files:**
- Modify: `Storage/models.py` (classes `User`, `UserIdentity`, `Invite`, `AuthSession`)
- Create: `Storage/alembic/versions/c5e8a1f3d920_auth_identity_tables.py` (down_revision `b7d2e9a4c316`)
- Modify: `sync/model.py` (`Klass.Q = "Q"`, prod-only never synced), `sync/registry.py` (`_q(name, notes, backup=True)`; entries), `sync/render.py` (section "Class Q: prod-only, never synced"), `sync/roles.py` (Q tables: `backend_app` SELECT/INSERT/UPDATE/DELETE, no grant to sync roles or `ro`), `sync/backup.py` (Q tables with `backup=True` included)
- Regenerate: `docs/sync-registry.md`, `deploy/prod/sql/roles.{metal,general,it}.sql`, `deploy/prod/backup.tables`
- Modify: `docs/image-derived-data.md` only if `tests/docs/` requires it (these tables do not hang off images)
- Test: `tests/sync/test_registry.py` (extend), `tests/sync/test_roles.py` (extend), `tests/integration/test_auth_migration.py`

**Interfaces:**
- Produces (columns, all `timezone=True` datetimes):
  - `users`: `id` UUID PK, `email` Text unique not null, `display_name` Text not null, `role` String(16) not null CHECK in (`user`,`contributor`,`admin`), `status` String(16) not null default `active` CHECK in (`active`,`disabled`), `created_at` server now, `last_login_at` nullable.
  - `user_identities`: `provider` String(16), `subject` Text, PK (`provider`,`subject`); `user_id` FK users ON DELETE CASCADE, index; `linked_at`.
  - `invites`: `id` UUID PK, `email` Text not null, `role` (same CHECK), `created_by` FK users nullable (bootstrap has none), `created_at`, `expires_at` not null, `claimed_at`, `claimed_by` FK users, `revoked_at`; partial unique index `ix_invites_one_open_per_email` on `email` WHERE `claimed_at IS NULL AND revoked_at IS NULL`.
  - `auth_sessions`: `id` UUID PK, `token_hash` String(64) unique not null, `user_id` FK users ON DELETE CASCADE, index, `client` String(8) CHECK in (`web`,`android`), `created_at`, `last_seen_at`, `expires_at`, `revoked_at`.
  - Registry: `users` → P (`_p("users", ("id",), 0, notes="prod-origin accounts; pulled so dev can show who contributed")`); `user_identities`, `invites`, `auth_sessions` → Q (`auth_sessions` with `backup=False`).
  - `registry.prod_only_tables() -> list[str]`; `pulled_tables()` and `shipped_tables()` never include Q.

- [ ] **Step 1: Failing tests:** `test_q_tables_are_neither_pulled_nor_shipped`, `test_users_is_pulled_mirror`, `test_q_written_by_backend_app_only` (roles SQL for each env grants the four Q tables to `memes_<env>_app` only), `test_backup_includes_q_except_sessions`, and the existing "every table of models.py is classified" test now covering the four tables. Integration (`ocrdb_test`): `test_migration_upgrade_downgrade_round_trip`, `test_one_open_invite_per_email` (second open invite for the same email → IntegrityError; after `claimed_at` set, a new one is allowed).
- [ ] **Step 2: Run** `pytest tests/sync/ -v` and `DATABASE_URL=postgresql+asyncpg://ocr:ocr@localhost:5432/ocrdb_test pytest tests/integration/test_auth_migration.py -v` — FAIL.
- [ ] **Step 3: Implement** models, migration, registry/model/render/roles/backup changes; run `python -m sync.render --write`, `python -m sync.roles --env metal|general|it`, `python -m sync.backup --write`.
- [ ] **Step 4: Run** `pytest tests/sync/ -v`, `pytest tests/docs/ -v`, and the whole `tests/integration/` root (CLAUDE.md: shared registry change) — PASS.
- [ ] **Step 5: Commit** `feat(auth): identity tables and prod-only sync class Q`.

### Task 2: Roles in the route policy

**Files:**
- Create: `Backend/app/auth/__init__.py`, `Backend/app/auth/roles.py`
- Modify: `Backend/app/stage_policy.py` (verdicts, `StageRoute` enforcement through a resolver hook), every `READER` line → `USER` or `ANON` (Global Constraints list), `Backend/app/api/diagnostics.py` (`_feature_served` compares with the role verdicts: served on prod when the verdict is not `DEV_ONLY`), `Backend/tests/prod_app_probe.py` and `Backend/tests/test_prod_stage.py`, `Backend/tests/test_stage_policy.py`
- Modify: `environments/settings.yaml` (`auth:` block: `anonymous_access: closed`, `session_days: 30`, `session_renew_after_hours: 24`, `last_seen_write_minutes: 60`, `invite_days: 14`)
- Test: `Backend/tests/test_route_roles.py` (role matrix, via the probe)

**Interfaces:**
- Produces: `Backend/app/auth/roles.py`: `class Role(IntEnum): ANONYMOUS=0, USER=1, CONTRIBUTOR=2, ADMIN=3`; `@dataclass(frozen=True) class Caller: user_id: uuid.UUID | None; role: Role; display_name: str | None; session_id: uuid.UUID | None = None; via: Literal["cookie","bearer","none","dev"] = "none"`; `ANONYMOUS_CALLER`, `DEV_CALLER`.
- `stage_policy`: `ANON, USER, CONTRIBUTOR, ADMIN, DEV_ONLY` string constants; `MIN_ROLE: dict[str, Role]`; `effective_verdict(verdict: str) -> str` (applies `anonymous_access`); `SERVED_PATHS` replaces `READER_PATHS` (non-`DEV_ONLY`); module-level `caller_resolver: Callable[[Request], Awaitable[Caller]]` defaulting to a function returning `ANONYMOUS_CALLER` (Task 3 replaces it). On prod, the handler wrapper: resolve caller → store on `request.state.caller` → if `caller.role < MIN_ROLE[verdict]`: 401 when anonymous else 404 → else call the stock handler. Dependency for handlers: `current_caller(request: Request) -> Caller` returns `request.state.caller` on prod and `DEV_CALLER` on dev.
- [ ] **Step 1: Failing tests** in `Backend/tests/test_route_roles.py`, running the probe with a patched resolver per caller role: for every `(method, path)` in `ROUTE_POLICY`, assert status class: `DEV_ONLY` → 404 for all; `ANON` → not 401/404 for all callers; `USER` → 401 anonymous, served for user/contributor/admin; `CONTRIBUTOR`/`ADMIN` analogous with 404 for lower signed-in roles. Also `test_browse_mode_lowers_user_to_anon`, `test_policy_has_no_reader_verdict`, `test_closed_mode_anon_list_is_exact` (the ANON set equals the Global Constraints list), `test_dev_serves_everything_as_admin`.
- [ ] **Step 2: Run** `cd Backend && pytest tests/test_route_roles.py tests/test_stage_policy.py tests/test_prod_stage.py -v` — FAIL.
- [ ] **Step 3: Implement.** Keep the existing 405-hiding in `StageRoute.handle` with `SERVED_PATHS`. The resolver call must happen inside the wrapper (not a middleware), so the router has already chosen the route.
- [ ] **Step 4: Run** `cd Backend && pytest` — PASS (whole Backend root).
- [ ] **Step 5: Commit** `feat(auth): minimum-role route policy`.

### Task 3: Sessions and caller resolution

**Files:**
- Create: `Backend/app/auth/tokens.py`, `Backend/app/auth/sessions.py`, `Backend/app/auth/caller.py`, `Backend/app/repositories/auth_repository.py`
- Modify: `Backend/app/stage_policy.py` (install `caller.resolve_caller` as `caller_resolver` on prod), `Backend/app/main.py` (nothing else; no middleware)
- Test: `Backend/tests/test_auth_sessions.py`, `Backend/tests/test_auth_caller.py`, `tests/integration/test_auth_repository.py`

**Interfaces:**
- `tokens.py`: `new_token() -> str`; `hash_token(token: str) -> str` (sha256 hex).
- `AuthRepository(session: AsyncSession)`: `create_session(user_id, client, expires_at) -> tuple[AuthSession, str]` (returns the row and the plain token once); `find_active_session(token_hash, now) -> tuple[AuthSession, User] | None` (not revoked, not expired, user `active`); `touch_session(session_id, now, new_expires_at: datetime | None)`; `revoke_session(session_id, now)`; `revoke_all_for_user(user_id, now) -> int`. No commits (CLAUDE.md).
- `sessions.py`: `SESSION_COOKIE = "__Host-memes_session"`; `set_session_cookie(response, token, max_age_s)`, `clear_session_cookie(response)`; `token_from_request(request) -> tuple[str | None, Literal["cookie","bearer","none"]]` (bearer wins when both are present).
- `caller.py`: `async def resolve_caller(request: Request) -> Caller` — reads the token, looks it up in its own `AsyncSessionLocal()` session, applies the CSRF rule for cookie writes (raises `HTTPException(403, "Bad origin")`), throttled `touch_session`, sets `request.state.renew_cookie` when the sliding renewal is due (a response hook in the `StageRoute` wrapper re-sets the cookie with the same token).
- [ ] **Step 1: Failing tests:** `test_token_hash_is_sha256_and_plain_never_stored` (repository receives only the hash); `test_cookie_attributes` (exact `Set-Cookie` attributes from Global Constraints); `test_bearer_wins_over_cookie`; `test_expired_or_revoked_session_is_anonymous`; `test_disabled_user_is_anonymous_immediately`; `test_cookie_write_needs_own_origin` (no Origin, `null`, foreign → 403; own origin → passes; bearer without Origin → passes; GET with cookie and no Origin → passes); `test_last_seen_written_at_most_hourly` (two calls 10 min apart → one `touch_session`); `test_sliding_renewal_after_24h`. Integration: create/find/touch/revoke round trip on `ocrdb_test`.
- [ ] **Step 2: Run** `cd Backend && pytest tests/test_auth_sessions.py tests/test_auth_caller.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `cd Backend && pytest -v` and `DATABASE_URL=… pytest tests/integration/test_auth_repository.py -v` — PASS.
- [ ] **Step 5: Commit** `feat(auth): sessions, caller resolution, CSRF origin check`.

### Task 4: Google token verification, invite claim, bootstrap admin

**Files:**
- Create: `Backend/app/auth/google.py`, `Backend/app/auth/claim.py`, `Backend/app/auth/bootstrap.py`, `Backend/tests/auth_fakes.py`
- Modify: `Backend/app/repositories/auth_repository.py` (identity/invite/user methods), `Backend/app/main.py` lifespan (on prod: require the three secrets, then `ensure_bootstrap_invite`), `Backend/requirements-backend.txt`, `requirements.txt`
- Test: `Backend/tests/test_auth_google.py`, `Backend/tests/test_auth_claim.py`, `tests/integration/test_auth_claim.py`

**Interfaces:**
- `google.py`: `@dataclass(frozen=True) class GoogleIdentity: subject: str; email: str; email_verified: bool; name: str | None`; `class TokenInvalid(Exception)`; `def verify_id_token(id_token: str, *, client_id: str, nonce: str | None, jwks: PyJWKClient | None = None) -> GoogleIdentity` (sync; called via `asyncio.to_thread`); `GOOGLE_ISSUERS`; module-level cached `PyJWKClient(GOOGLE_JWKS_URL, cache_keys=True)`.
- `claim.py`: `class SigninRefused(Exception)` with `outcome: str` (one of the metric outcomes); `async def sign_in(repo: AuthRepository, ident: GoogleIdentity, now: datetime) -> User` — linked `(google, sub)` → that user if active; else open unexpired invite matching `ident.email.strip().lower()` → create user (`display_name` = `ident.name` or the email's local part, role from invite), link identity, claim invite, all in the caller's transaction with `SELECT … FOR UPDATE` on the invite; else `SigninRefused`. Sets `last_login_at`.
- `bootstrap.py`: `async def ensure_bootstrap_invite(repo, email: str | None, now) -> bool` — when no `admin` user exists and no open invite for that email, create an `admin` invite with `created_by=None`.
- `auth_fakes.py` (tests only): `FakeIdp` with `mint(**claims) -> str`, `jwks_client() -> PyJWKClient`-compatible object, `client_id`.
- [ ] **Step 1: Failing tests:** verification — valid token; wrong `aud`; wrong `iss`; expired; bad signature; nonce mismatch; `email_verified` false → `SigninRefused("unverified_email")`. Claim — `test_linked_identity_signs_in`; `test_claim_matches_normalised_email`; `test_expired_invite_refused`; `test_revoked_invite_refused`; `test_disabled_linked_user_refused` (outcome `disabled`); `test_not_invited_refused` (outcome `not_invited`); `test_email_change_at_provider_keeps_link` (linked by `sub`, different email → same user). Bootstrap — creates one admin invite; no-op when an admin exists; no-op when unset. Integration — `test_concurrent_claim_creates_one_user` (two tasks, two sessions, same invite: one user row; no 500).
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement**, add the dependency pins (clean-venv freeze for the closure).
- [ ] **Step 4: Run** `cd Backend && pytest -v`; the integration file; `pytest tests/docker/ -v` (backend image still builds and boots with the new wheels) — PASS.
- [ ] **Step 5: Commit** `feat(auth): Google ID token verification, invite claim, bootstrap admin`.

### Task 5: Auth routes (web flow, Android token exchange, me, logout)

**Files:**
- Create: `Backend/app/api/auth.py`, `Backend/app/auth/web_flow.py`, `shared/schemas/auth-me.schema.json`, `shared/schemas/auth-token.schema.json`
- Modify: `Backend/app/main.py` (include the router), `Backend/app/stage_policy.py` (five lines, `ANON`), `Backend/app/services/abuse.py` (`auth` scope), `Backend/app/observability/metrics.py` (`AUTH_SIGNIN` counter, `record_signin(outcome)`, `RATE_LIMITED_SCOPES` + `auth`), `environments/settings.yaml` (`abuse.auth_per_min: 10`)
- Regenerate: TypeScript (`Frontend/generate-types.sh`), Kotlin (`AndroidClient/scripts/generate_dtos.py`), Python (`Backend/app/types/generated/`, see `documents/generation.md`)
- Test: `Backend/tests/test_auth_endpoints.py`

**Interfaces:**
- `GET /api/auth/login/google?next=` → 302 to Google's authorize URL (`response_type=code`, `scope=openid email profile`, `code_challenge_method=S256`, `state`, `nonce`, `redirect_uri` = `<own origin>/api/auth/callback/google`); sets cookie `__Host-memes_oauth` (HttpOnly, Secure, SameSite=Lax, Max-Age 600) holding `web_flow.pack_state(state, nonce, verifier, next) -> str` (HMAC-SHA256 with `AUTH_STATE_SECRET`, base64url JSON); `web_flow.unpack_state(value, max_age_s=600) -> FlowState` raises `TokenInvalid` on a bad MAC or age.
- `GET /api/auth/callback/google?code=&state=` → validates state cookie, exchanges the code with `web_flow.exchange_code(code, verifier, redirect_uri) -> str` (urllib POST to `https://oauth2.googleapis.com/token` in `asyncio.to_thread`, returns the id_token), `verify_id_token(nonce=…)`, `sign_in`, creates a `web` session, sets the session cookie, clears the flow cookie, 302 to `next`; any refusal → 302 `/signin?error=not_invited` (generic), recorded with its real outcome in the metric only.
- `POST /api/auth/token/google` body `{"idToken": str}` → `{"sessionToken": str, "expiresAt": iso8601, "user": {"displayName": str, "role": str}}`, `client="android"`; refusal → 401 `{"detail": "This account is not invited."}`.
- `POST /api/auth/logout` → revokes the current session (if any), clears the cookie, 204.
- `GET /api/auth/me` → `{"user": {"displayName": str, "role": "user"|"contributor"|"admin"} | null}`; never the email.
- `web_flow.safe_next(value: str | None) -> str`: a path starting with a single `/`, no `\`, no scheme, no `//`, ≤ 512 chars; else `/`.
- [ ] **Step 1: Failing tests** (fake IdP, patched `exchange_code`): full web round trip sets the exact cookie and redirects to `next`; tampered state cookie → refusal redirect; state older than 600 s → refusal; `test_next_is_same_origin_relative_only` (the five hostile values → `/`); token route success shape (validated against the schema) and refusal 401 text; logout revokes and clears; `me` for each role and anonymous, never containing `@`; the auth rate limit answers 429 on the 11th call in a minute and records `auth_signin_total{outcome="rate_limited"}`; `test_signin_logs_and_metrics_carry_no_identity` (distinctive email/name/token/code; capture log records and `/metrics` text; none appears).
- [ ] **Step 2: Run** `cd Backend && pytest tests/test_auth_endpoints.py -v` — FAIL.
- [ ] **Step 3: Implement**; regenerate the three type trees; `git diff Frontend/memes-frontend/src/types/generated/` shows only the new types.
- [ ] **Step 4: Run** `cd Backend && pytest -v`; from `Frontend/memes-frontend`: `tsc -b`, `eslint src/ --max-warnings 0`, `vitest run` — PASS.
- [ ] **Step 5: Commit** `feat(auth): Google web sign-in, Android token exchange, me and logout`.

### Task 6: Image-only share page, deployment wiring and docs

**Files:**
- Modify: `Backend/app/api/share.py` (anonymous caller on prod: same OG tags, no redirect script/meta refresh, an `<img src="/api/images/{id}">` and a link "Sign in to see more" to `/signin?next=/memes/{id}`; signed-in callers and dev unchanged)
- Modify: `deploy/prod/compose.yaml` (backend env: `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `AUTH_STATE_SECRET` as required `${…:?}`, `AUTH_BOOTSTRAP_ADMIN_EMAIL` optional), `deploy/prod/env/*.prod.env.example`, `deploy/staging/env/staging.env.example`, `tests/sync/test_prod_compose.py` (expects the new keys), the Caddy pass-through test for `/api/auth/*` in `tests/sync/test_prod_caddy_container.py` (passes to the backend, `/api/auth/callback/google?code=SECRET&state=SECRET` leaves no `SECRET` in either log)
- Modify: `backend_api.md` (auth section, roles per route summary, 401/404/403 semantics), `docs/security/admin-permissions-todo.md` (current state: roles exist; tables re-labelled with the verdicts; `users` on dev holds emails, same handling as `search_history`), `docs/observability.md` (new metric and its outcomes), `deploy/prod/README.md` (Google client setup per environment: consent screen "Testing"/"In production", redirect URI, Android client with package + SHA-1 of the stable debug key and the release key; the three secrets; bootstrap admin), `CLAUDE.md` (Key invariants: the route policy line now says minimum role)
- Test: `Backend/tests/test_share_endpoint.py` (extend)

- [ ] **Step 1: Failing tests:** anonymous prod share page has the OG tags, an `<img>` of `/api/images/{id}`, the sign-in link, and contains neither `location.replace` nor `http-equiv="refresh"`; signed-in prod caller and dev keep today's redirect page byte for byte; the compose test requires the new keys; the Caddy container test (skips without Docker).
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** and write the docs.
- [ ] **Step 4: Run** `cd Backend && pytest -v`, `pytest tests/sync/ -v`, `pytest tests/docs/ -v` — PASS.
- [ ] **Step 5: Commit** `feat(auth): image-only share page for anonymous visitors, deployment wiring, docs`.

### Task 7: Acceptance on the staging stack (controller)

**Files:**
- Create: `docs/superpowers/reviews/2026-12-03-a1-identity-core-acceptance.md`
- Modify: `docs/superpowers/specs/2026-12-03-auth-and-roles/tracker.md` (A1 status)

- [ ] **Step 1: Owner prerequisite:** a Google Cloud OAuth web client for staging with redirect URI `https://localhost:18443/api/auth/callback/google`, its id/secret and an `AUTH_STATE_SECRET` in `deploy/staging/env/staging.env`, `AUTH_BOOTSTRAP_ADMIN_EMAIL` = the owner's address. The controller asks the owner for this and never handles the client secret in a prompt to a subagent.
- [ ] **Step 2: Rebuild and release on staging** (`python -m tools.staging up` rebuilds images at this checkout; the `migrate` step applies the new migration and grants).
- [ ] **Step 3: Check and record:** anonymous `curl -k https://localhost:18443/api/images?limit=1` answers 401 (the SPA has no sign-in page until A3, so sign in by opening `https://localhost:18443/api/auth/login/google?next=/` directly); owner signs in → becomes admin through the bootstrap invite; `GET /api/auth/me` shows `admin` and no email; a second Google account without an invite gets "This account is not invited."; an invite for the second account inserted with `psql` as `memes_it_app` (A2 builds the UI) → sign-in works with role `user`; `/api/admin/batches/runs` still 404 for admin; share link opened in a private window shows the image-only page; `docker compose … logs backend caddy` and `/metrics` contain neither email address; `sync.pull --env it --profile staging` dry run lists `users` and no Q table.
- [ ] **Step 4: Commit** `docs(auth): A1 acceptance on staging`.
