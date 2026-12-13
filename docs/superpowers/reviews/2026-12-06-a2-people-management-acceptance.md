# A2 people management: acceptance on the staging stack

Status: open. Tasks 1-4 are built and reviewed (commits 8d451d4f, 3d55ab99, bea25aa2, 091ffbca, 374ece23, 6344dd3d on branch
`worktree-a2-people-management`). Task 5 needs a browser, two Google accounts and the staging stack, so it is the owner's. Never paste a token
or secret in chat; a line per item ("ok" or what you saw) is enough.

Prerequisites: staging rebuilt from this branch (`python -m tools.staging up`: it runs the new migration `d3a7f2c9b814` and the grants), signed in
as the bootstrap admin, a second Google account to invite.

| # | Check | Result |
|---|-------|--------|
| 1 | As admin, open People (Admin menu); invite the second Google account as contributor; the sign-in sentence and link are shown | open |
| 2 | That account signs in with the contributor role (the menu shows it) | open |
| 3 | Change its role to user and back to contributor | open |
| 4 | Disable it: its open page's next call lands on `/signin`; enable it and sign in again | open |
| 5 | Try to change your own role or disable yourself: refused ("You cannot change your own access.") | open |
| 6 | With only one admin, try demoting that admin from the API with curl: 409 `last_admin` | open |
| 7 | Invite an already registered email: refused with the fixed message | open |
| 8 | Audit rows exist and contain no email (`psql` as the app role: `select action, count(*) from auth_audit group by 1`) | open |
| 9 | `docker compose logs backend caddy` and `/metrics` contain no email | open |

## Automated results (controller)

- Backend `pytest`: 1496 pass. `tests/sync` + `tests/docs`: pass except the known CRLF checkout artifact. New Caddy container test passed on real Docker.
- Integration (test database only): auth migration, people repository (incl. `test_concurrent_demotion_keeps_one_admin`, which fails without `FOR UPDATE`), auth repository and claim tests pass.
- Web: `tsc -b` clean, `eslint src/ --max-warnings 0` clean, `vitest run` 145 files / 1725 tests pass. Android `testDebugUnitTest`: pass.

## Deferred minors (for the final review)

- Task 1: `screenshot-recut-rollout.md` still says "seventeen" migrations. Task 2: `enable`/`disable` write an audit row on a no-op; the metric fires before commit; `a@.com` passes the email check; a silent revoke of an expired invite has no audit row.
- Task 3: `docs/observability.md` should say that user and invite UUIDs in `/api/people` paths reach the edge access log.
- Task 4: the self row is matched by display name (a same-named person gets locked controls; an id on `/api/auth/me` would fix it); two alerts can show at once; the created-invite banner is not cleared by other actions; a failed reload blanks both lists.
