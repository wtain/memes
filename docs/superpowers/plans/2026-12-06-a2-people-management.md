# A2 People management Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An admin invites friends, changes roles, disables people and revokes sessions from a page on prod, with every action
written to an audit table, and without ever being able to lock the last admin out.

**Architecture:** A prod-only audit table (sync class Q), a service that does each action and its audit row in one transaction, the
`/api/people/*` routes (`ADMIN`), and the `/admin/people` page. On dev the routes list the pulled `users` read-only.

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic, the sync registry generators, React, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md` (section 8; 6.1 data; 10 privacy).
**Run after A3** (Task 4 uses `useAuth`, the `people` feature and the `managePeople` capability from `2026-12-06-a3-web-sign-in-ux.md`).

## Global Constraints

- Routes live under `/api/people/*`, verdict `ADMIN`, router made with `make_router(...)`, one `ROUTE_POLICY` line each; **POST only for
  writes** (the edge refuses PUT/PATCH/DELETE under `/api/*`). Not under `/api/admin*` (the edge refuses that prefix as a whole).
- Roles in the API: `"user" | "contributor" | "admin"`. Invites: one open invite per email (A1 unique index), expiry `auth.invite_days`
  (14), email stored lower-cased and trimmed.
- An admin cannot demote or disable themselves, and the last active admin cannot be demoted or disabled by anyone (409
  `{"detail": "last_admin"}` / `"self"`).
- `auth_audit` rows hold no email: `id`, `actor_user_id` (null for the bootstrap), `action` from the fixed set `invite_created`,
  `invite_revoked`, `role_changed`, `user_disabled`, `user_enabled`, `sessions_revoked`, `target_user_id` (null for invite actions),
  `detail` (a role name or a short fixed code, never free text), `created_at`. Class Q, backed up (an audit trail is worth restoring).
- Emails appear only in the `/api/people/*` answers and in the page; never in a log line or a metric label (`docs/observability.md`).
  The new metric `people_actions_total{action}` uses the fixed action set.
- Dev: the two `GET` routes work on the pulled `users`; every `POST` answers 409 `{"detail": "people_are_managed_on_prod"}`.
- Run before each backend commit: `cd Backend && pytest`; sync/registry changes also need `pytest tests/sync/ tests/docs/` and the whole
  `tests/integration/` root (CLAUDE.md gotcha), `python -m sync.render --write`, `python -m sync.roles --env metal|general|it`,
  `python -m sync.backup --write`. Shared schema changes are regenerated into the three type trees.

## Review Focus

1. Two admins demote each other at the same moment, or one admin disables the other while that one disables them: at least one active
   admin remains (lock the admin rows `FOR UPDATE` in a fixed order). Pinned in Task 2 (`test_concurrent_demotion_keeps_one_admin`).
2. Disabling a person ends their access at once: every session revoked in the same transaction, and a request with the old cookie is
   anonymous right after. Pinned in Task 2 and Task 3.
3. An invite for an email that already has an account, an expired or a revoked invite shown as "expired"/"revoked" and not claimable
   again; creating a second invite for the same email while one is open answers 409 `invite_exists`. Pinned in Task 2.
4. A non-admin (user, contributor, anonymous) calling any people route: 401 anonymous, 404 signed in (no advertising). Pinned in Task 3
   with the role matrix.
5. The page never shows an email to anyone but an admin, and a failed action shows a short fixed message, not the server text. Pinned in
   Task 4.

---

### Task 1: The audit table (class Q)

**Files:**
- Modify: `Storage/models.py` (`AuthAudit`), `sync/registry.py` (`_q("auth_audit", ("id",), "who changed accounts, no emails")`, backed up),
  generated: `docs/sync-registry.md`, `deploy/prod/sql/roles.<env>.sql`, `deploy/prod/backup.tables`
- Create: an Alembic migration under `Storage/alembic/versions/` (head after A1's)
- Test: `tests/sync/` (the existing guards), `tests/integration/test_auth_migration.py` (extend)

**Interfaces:**
- Produces: `class AuthAudit(Base)`: `id uuid pk`, `actor_user_id uuid null`, `action text not null` (CHECK in the fixed set),
  `target_user_id uuid null`, `detail text null`, `created_at timestamptz not null default now()`; no foreign keys (an audit row outlives
  its users); index on `created_at`.

- [ ] **Step 1: Failing tests:** the registry/model classification test now includes `auth_audit`; `test_q_tables_are_neither_pulled_nor_shipped`
  covers it; `test_backup_includes_auth_audit`; migration round trip; the CHECK rejects an unknown action.
- [ ] **Step 2: Run** `pytest tests/sync/ -v` and `DATABASE_URL=postgresql+asyncpg://ocr:ocr@localhost:5432/ocrdb_test pytest tests/integration/test_auth_migration.py -v` - FAIL.
- [ ] **Step 3: Implement** model, migration, registry; run the three generators.
- [ ] **Step 4: Run** `pytest tests/sync/ tests/docs/ -v` and the whole `tests/integration/` root - PASS.
- [ ] **Step 5: Commit** `feat(auth): audit table for people actions (class Q)`.

### Task 2: People service and repository

**Files:**
- Create: `Backend/app/services/people_service.py`
- Modify: `Backend/app/repositories/auth_repository.py` (list and update methods), `Backend/app/observability/metrics.py`
  (`PEOPLE_ACTIONS`, `record_people_action(action)`)
- Test: `Backend/tests/test_people_service.py`, `tests/integration/test_people_repository.py`

**Interfaces:**
- `PeopleService(repo: AuthRepository)`, every method takes `actor: Caller` and `now: datetime`, runs in the request's transaction, writes
  its audit row in it, and raises `PeopleError(code: str)` with `code` one of `"self"`, `"last_admin"`, `"invite_exists"`,
  `"not_found"`, `"bad_role"`:
  `list_users() -> list[UserRow]`, `list_invites(now) -> list[InviteRow]` (`InviteRow.state` one of `open|claimed|expired|revoked`),
  `create_invite(email: str, role: str) -> InviteRow`, `revoke_invite(invite_id)`, `change_role(user_id, role)`, `disable(user_id)`
  (also `revoke_all_for_user`), `enable(user_id)`, `revoke_sessions(user_id) -> int`.
- Repository additions: `list_users()`, `list_invites()`, `lock_active_admins() -> list[User]` (`SELECT ... WHERE role='admin' AND
  status='active' ORDER BY id FOR UPDATE`), `set_role`, `set_status`, `revoke_invite`, `add_audit(actor_id, action, target_id, detail)`.

- [ ] **Step 1: Failing tests:** every action writes exactly one audit row with no `@` in any column; `self` and `last_admin` refusals;
  `invite_exists`; invite states; disable revokes sessions and a later `find_active_session` returns nothing; enable restores nothing of
  the old sessions; integration `test_concurrent_demotion_keeps_one_admin` (two sessions, two admins demoting each other).
- [ ] **Step 2: Run** `cd Backend && pytest tests/test_people_service.py -v` and the integration file - FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `cd Backend && pytest` and the integration file - PASS.
- [ ] **Step 5: Commit** `feat(auth): people service with audit and the last-admin rule`.

### Task 3: People routes

**Files:**
- Create: `Backend/app/api/people.py`, `shared/schemas/people.schema.json` (types `PeopleUser`, `PeopleInvite`, `PeopleUsersResponse`,
  `PeopleInvitesResponse`, `CreateInviteRequest`, `ChangeRoleRequest`)
- Modify: `Backend/app/main.py` (include the router), `Backend/app/stage_policy.py` (eight lines), `backend_api.md`, `Backend/tests/test_route_roles.py`
  (the matrix picks the routes up from `ROUTE_POLICY`), `tests/sync/test_prod_caddy_container.py` (`/api/people/users` is served and the
  request URI and `Authorization` do not reach the logs)
- Regenerate: TypeScript, Kotlin, Python types

**Interfaces:**
- `GET /api/people/users` -> `{users: [{id, displayName, email, role, status, lastLoginAt}]}`; `GET /api/people/invites` -> `{invites: [{id, email,
  role, state, createdAt, expiresAt}]}`; `POST /api/people/invites {email, role}` -> 201 the invite; `POST /api/people/invites/{id}/revoke`;
  `POST /api/people/users/{id}/role {role}`; `POST /api/people/users/{id}/disable`; `POST /api/people/users/{id}/enable`;
  `POST /api/people/users/{id}/revoke-sessions` -> `{revoked: n}`. `PeopleError` maps to 409 (`self`, `last_admin`, `invite_exists`), 404
  (`not_found`), 422 (`bad_role`, malformed email). All `ADMIN`. Dev: `POST` -> 409 `people_are_managed_on_prod`.

- [ ] **Step 1: Failing tests:** one test per route (success shape validated against the schema, each error code); role matrix: a user,
  a contributor and an anonymous caller get 404/404/401 on all eight; `test_people_answers_carry_no_secrets` (no token hash, no
  session id); privacy: distinctive email never in the captured logs or `/metrics` after creating an invite; the Caddy container test
  (skips without Docker).
- [ ] **Step 2: Run** `cd Backend && pytest tests/test_people_endpoints.py tests/test_route_roles.py -v` - FAIL.
- [ ] **Step 3: Implement**; regenerate the types; update `backend_api.md` ("People" section, one row per route) and
  `docs/security/admin-permissions-todo.md` (the people routes and the audit table).
- [ ] **Step 4: Run** `cd Backend && pytest`, `pytest tests/sync/ tests/docs/ -v` - PASS.
- [ ] **Step 5: Commit** `feat(auth): /api/people routes for admins`.

### Task 4: The `/admin/people` page

**Files:**
- Create: `src/pages/AdminPeoplePage.tsx`, `src/people/usePeople.ts`
- Modify: `src/app/router.tsx` (route `/admin/people`), `src/app/AppLayout.tsx` (nav entry "People" under Admin, shown when the `people`
  feature is visible), `src/api/MemesApi.ts` and `src/api/http/HttpMemesApi.ts` (the eight calls, same-origin, no `Authorization`)
- Test: `src/pages/AdminPeoplePage.test.tsx`, `src/api/http/HttpMemesApi.people.test.ts`

**Interfaces:**
- The page has three blocks: people (name, email, role select, status, last login, "Disable"/"Enable", "Sign out everywhere"), open and past
  invites (email, role, state, "Revoke" for open ones), and an "Invite someone" form (email, role, "Create invite"; after success it shows
  the sign-in link `<origin>/signin` and the sentence to copy: "Sign in with this Google account at <origin>"). Self row: role select and
  Disable are disabled with the reason as a tooltip and text. A failed call shows a fixed message per code ("You cannot change your own
  access.", "At least one admin must stay active.", "This email already has an open invite.", "Something went wrong.").
- On a dev build the page shows the pulled people read-only with the note "People are managed on prod." and no action buttons.

- [ ] **Step 1: Failing tests:** list rendering for each role; creating an invite posts the lower-cased email and shows the copyable
  sentence; every error code maps to its message; self row controls disabled; dev build read-only; a non-admin (feature hidden)
  is redirected by the route guard.
- [ ] **Step 2: Run** `vitest run src/pages/AdminPeoplePage.test.tsx src/api/http/HttpMemesApi.people.test.ts` - FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tsc -b`, `eslint src/ --max-warnings 0`, `vitest run` - PASS.
- [ ] **Step 5: Commit** `feat(web): people management page`.

### Task 5: Acceptance on the staging stack (owner checklist)

**Files:**
- Create: `docs/superpowers/reviews/2026-12-06-a2-people-management-acceptance.md`
- Modify: `docs/superpowers/specs/2026-12-03-auth-and-roles/tracker.md`, `owner-checklist.md`

- [ ] **Step 1: Rebuild staging** (`python -m tools.staging up`: migration, grants).
- [ ] **Step 2: Check and record:** as admin, invite a second Google account as contributor; that account signs in with that role; change its
  role to user and back; disable it (its open page's next call lands on `/signin`), enable it, sign in again; try to demote or disable
  yourself (refused); with only one admin try demoting that admin from the API with curl (409 `last_admin`); the invite for an
  already-registered email is refused; the audit rows exist (`psql` as the app role: `select action, count(*) from auth_audit group by 1`) and
  contain no email; `docker compose logs backend caddy` and `/metrics` contain no email.
- [ ] **Step 3: Commit** `docs(auth): A2 acceptance on staging`.
