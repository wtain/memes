# A1 identity core: acceptance run on staging

Plan: `docs/superpowers/plans/2026-12-03-a1-identity-core.md` (Task 7). Run by the controller and the owner on the owner's
workstation, 2026-12-04, branch `feat/auth-a1-identity`, on the local staging stack (A0) with a real Google OAuth web client
created by the owner (values only in the git-ignored `deploy/staging/env/staging.env`). No email address is recorded here.

## Before the run

- `up` on the existing staging database failed at `provision-apply`: `roles.it.sql` grants on `auth_sessions` were applied
  before the migration that creates it. Staging-tool bug only (the VPS release path migrates first). Fixed in S1 (c8900a3e):
  a provision probe picks first provisioning for an empty database and the release path (migrate, grants, verify) otherwise.
- The dev clone was on the pre-A1 schema, so the pull dry run stopped at the column check; the clone was migrated to head
  (`alembic upgrade head` against the clone only).

## Results

| Check | Result |
|---|---|
| `up` at c8900a3e | probe chose the release path; migration `c5e8a1f3d920` applied; grants applied and verified |
| anonymous `GET /api/images` | 401 (`auth.anonymous_access: closed`) |
| anonymous `GET /api/auth/me` | `null` |
| anonymous admin route | 404 |
| anonymous image bytes, share page | 200; share page image-only, `Cache-Control: private, max-age=300` with `Vary` |
| `GET /api/auth/login/google` | 302 to Google with the real client id |
| owner signs in | role `admin` through the bootstrap invite (`AUTH_BOOTSTRAP_ADMIN_EMAIL`) |
| second, uninvited Google account | refused: redirect to `/signin?error=not_invited` (that page is a 404 until the A3 sign-in page) |
| same account after a `user` invite was inserted | signs in; `/api/auth/me` shows role `user` |
| privacy: admin email in docker logs (backend, metrics, db, host, caddy), log files, metrics | 0 hits |
| `auth_signin_total` | labels are outcomes only (`ok`, `not_invited`) |
| `sync.pull --profile staging` dry run | plans `users` (class P) only; none of `user_identities`, `invites`, `auth_sessions` (class Q); the dev-discard guards trip on the clone's own dev rows, as in A0 |

## Notes

- The invite for the second account was inserted by hand with `psql` on the staging database; creating invites through the
  API and the `/admin/people` page is A2.
- Adding the account as a test user in the Google console was not what made it work: the refusal was by design (no invite).
