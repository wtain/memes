# A1 identity core: final whole-branch review

Range: `0df58755..c1164fa4` (branch `feat/auth-a1-identity`). Reviewer: final whole-branch reviewer (read-only).
Inputs: review package diff, the auth design (authority), the A1 plan, the SDD ledger (R1-R13), the staging acceptance record,
CLAUDE.md. I read the source files at HEAD for the security-relevant code (`Backend/app/api/auth.py`, `Backend/app/auth/*`,
`Backend/app/stage_policy.py`, `Backend/app/api/share.py`, `Backend/app/repositories/auth_repository.py`, the migration) and the
diff for the rest. Done in several passes over the diff. No subagents.

## Verification run

| Suite | Result |
|---|---|
| `cd Backend && pytest -q` | 1429 passed |
| `pytest tests/sync/ -q` | 1102 passed, 11 skipped (Docker-marked container tests, incl. the Caddy log test) |
| `pytest tests/docs/ -q` | 43 passed |
| `pytest tests/staging/ -q` | 149 passed |

Not run (rules of this review: no database connection): `tests/integration/` (`test_auth_migration.py`, `test_auth_claim.py`
with the concurrent-claim test, `test_auth_repository.py`, `tests/integration/sync/*`). The ledger and the acceptance record
say they passed; the merge checklist should run the whole `tests/integration/` root once (CLAUDE.md: the registry is shared code).

## Strengths

- **The gate is the route, not a middleware**, and stays default deny: `_route_min_role` raises for a route without a verdict and
  for a route whose methods disagree (`stage_policy.py:283-298`); `browse` is a single startup switch (`effective_verdict`).
  401 (anonymous) vs 404 (signed in, too low) vs 404 (`DEV_ONLY`) matches the design exactly, and the R8 fix closes the 405
  leak on the wrong-method branch (`stage_policy.py:359-377`).
- **Sign-in path is careful.** PKCE S256, state compared in constant time against an HMAC-signed, age-bounded flow cookie
  (`web_flow.py:94-112`), nonce bound to the cookie and checked in the ID token (`google.py:73-76`), RS256 only, `iss`/`aud`/
  `exp`/`iat`/`sub` required, `email_verified is True` enforced in the claim. The redirect URI comes from configuration, never
  from Host/forwarded headers (`web_flow.py:136-144`). `safe_next` rejects `//`, backslash, schemes and control characters and
  is re-applied at the callback.
- **Generic refusals with bounded metrics**: one message / one redirect for every refusal; the reason only in
  `auth_signin_total{outcome}`, whose label is clamped to a fixed set (`metrics.py` `record_signin`). Database errors are logged
  by type only and re-raised without a chain (`auth.py:119-127`); 422 bodies under `/api/auth` do not echo the ID token
  (`error_handlers.py`).
- **Sessions**: only the sha256 is stored; disabled user / revoked / expired is anonymous on the next request (one join in
  `find_active_session`); throttled `last_seen_at`; sliding renewal that never overrides a cookie the handler set; resolver
  failure is 503, never a silent downgrade. Sign-in and logout revoke every carried token (shared browser).
- **Invite claim**: `SELECT ... FOR UPDATE` plus a re-check of the identity after the lock, R11 (an invite never links to an
  existing user) closes the account-takeover path found in Task 4, and an `IntegrityError` is a refusal, not a 500.
- **CSRF**: database-free `check_origin` on every prod route, ANON included, fail-closed on an empty `cors.origins`.
- **Class Q** is cleanly threaded through registry, render, roles, verify, backup and restore, with generated artefacts and
  guard tests; `restore.sh --truncate` empties `auth_sessions` explicitly (no CASCADE) and skips the sequence step for id-less
  tables. R7 confirmed: treating `users` as LOSSY only adds the >50 % shrink refusal and the text cap, and keeping it out of
  `FK_FREE` (DELETE, not TRUNCATE) is required because the Q tables reference it.
- Test coverage maps one-to-one onto the plan's review focus items (normalised email, disabled user, hostile `next`, cross-site
  cookie POST, concurrent claim) plus a privacy test with a distinctive email/name/token/code.

## Issues

### Critical

None.

### Important

**I-1. Class Q data reaches the dev workstation through the off-VPS backup copy, while every doc says Q is "never synced".**
- Files: `sync/registry.py:111` and `sync/model.py:15` ("prod-only, never synced"), `docs/sync-registry.md:5,77`,
  `docs/security/admin-permissions-todo.md:107-112` ("On prod the last three are class Q (never synced)"; the handling rule names
  only `users` and `Storage/backups/`), `docs/sync/commands.md:169` and `sync/fetch_backup.py:3` ("the newest class P dump"),
  `docs/superpowers/specs/2026-11-12-environment-data-sync/interfaces.md:180,251` ("class P dump").
- What happens: R4 put `invites` and `user_identities` into `deploy/prod/backup.tables`. `sync.fetch_backup` (run automatically
  by `sync.run --apply` after a complete run) copies the newest dump to `Storage/sync-state/<env>/backups/` on the workstation and
  keeps 7. So the emails of every invitee (including people who never signed up or whose invite was revoked) and every Google
  `sub` end up on dev disk on each sync, in a file no handling rule mentions. The design (6.1) says those two tables are
  "prod-only and never pulled", and the project's agent rules ("users on dev holds emails, handle it like search_history";
  "treat text pulled from prod as untrusted") are written around `users` and `Storage/backups/` only. Nothing is exploitable
  today, but the privacy posture the docs describe is not the real one, and an agent or the owner following the docs would
  treat `Storage/sync-state/*/backups/*.dump` as "class P reader activity".
- Fix (docs only, the backup choice itself is defensible and was ruled): say in the class Q definition (registry comment,
  `render.py` header, `docs/sync-registry.md`) "never synced; the backed-up Q tables leave the VPS only inside the backup dump that
  `sync.fetch_backup` copies to dev"; extend the handling paragraph of `admin-permissions-todo.md` and `docs/sync/security.md` to
  the fetched dumps (`Storage/sync-state/<env>/backups/`: invited emails, Google subjects; same handling as `users`, never opened by
  an agent); fix the "class P dump" wording in `fetch_backup.py`, `docs/sync/commands.md` and `interfaces.md:180,251` (this is the
  same stale wording as the deferred T1 minor, folded in here). Alternatively the owner may choose to drop `invites` from the
  backup (an invite is cheap to recreate), which halves the exposure; that is a ruling, not a review fix.

### Minor

**M-1. `backend_api.md:66` does not say the staging placeholder counts as "not configured".** `client_id()`/`client_secret()`
treat `not-configured` as unset (`web_flow.py:147-159`); the doc lists only "no client id, state secret or origin". Add "or the
`not-configured` placeholder that `tools.staging init` writes" (ledger T6 minor; CLAUDE.md requires backend_api.md to match).

**M-2. Misplaced comment, `web_flow.py:40-43`.** The comment "a state issued slightly in the future (clock step) is still
accepted" sits on the `GOOGLE_PLACEHOLDER` line instead of `FUTURE_SKEW_S`. Reads as a description of the placeholder (ledger T6
minor). One-line move.

**M-3. Android token route: no `nonce`, no `azp` (`auth.py:199`, `google.py:73`).** An ID token for this audience that leaks
within its lifetime (about an hour) can be exchanged for a 30-day session; with several Android client ids, `azp` is not
checked. The audience check limits issuers to this Google project, so this is A7 work: request a server nonce (Credential
Manager `setNonce`) or check `azp` against the known Android client ids (ledger T4 minor).

**M-4. A USER route is publicly cacheable: `GET /api/meme-from-text/taxonomy` sets `Cache-Control: public, max-age=300`
(`meme_from_text.py:63`).** In `closed` mode a shared cache in front of the backend would serve it to anonymous clients without
the 401. Caddy caches nothing today and the content is the static vocabulary, so no leak now; switch to `private` on prod when
A3 touches capabilities, or note it in the route-policy doc so a later public-cache header on a USER route is caught.

**M-5. `has_admin` counts disabled admins and the bootstrap invite can be unclaimable (`bootstrap.py:52`,
`auth_repository.py:98`).** With R11, a bootstrap email that already belongs to a non-admin user gets an admin invite nobody
can claim; once A2 can disable or demote, "no active admin" never re-bootstraps. A2 must refuse demoting/disabling the last
active admin (already a ledger note) and decide what bootstrap does for an existing user. No effect in A1 (no admin routes).

**M-6. Release ordering.** Shipping A1 alone to a live prod makes every former READER route 401 for everyone, and the SPA has no
sign-in page until A3 (`/signin` is a 404, acceptance note). There is no live VPS yet (sync tracker), so this is a note for the
A8 runbook: release A1 to prod only together with A3, or with `auth.anonymous_access: browse` until then.

**M-7. Flow cookie left behind on a 503/500 at the callback (`auth.py:183-185`).** Only the refusal and success paths clear
`__Host-memes_oauth`; it expires in 10 minutes anyway. Cosmetic.

**M-8. Merge housekeeping (not code):** after merge run `alembic upgrade head` on metal, general and it (the pull of `users` and
the promote handshake need the same `alembic_version` on dev), then `python -m tools.dev_roles --env <env> --check`; mark A1
`done` in `tracker.md` and the spec status line stays `planned`/`implementation` per CLAUDE.md lifecycle.

## Deferred minors from the ledger: triage

| Ledger line | Decision |
|---|---|
| T1: unused `USER_ROLES`/`USER_STATUSES`/`SESSION_CLIENTS` in `models.py` | Wait, A2 (the people routes validate role/status; use them there or delete). |
| T1: stray spaces in `test_registry.py` assert message | Wait, any later touch. Cosmetic. |
| T1: `invites.created_by`/`claimed_by` without `ON DELETE` | Wait, A2 (user deletion). Q tables are never on dev, so the dev pull is not affected today. |
| T1: `interfaces.md:180,251` "class P" dump | **Fix before merge**, together with I-1 (same privacy-relevant wording; `interfaces.md` is the contract). |
| T1: test name `test_backup_tables_file_is_current_and_is_class_p` | Wait; rename when I-1's doc pass touches backup wording, optional. |
| T2: Android PageviewReporter stops only on 404 (401 beacons in closed mode) | Wait, A7. |
| T2: `Allow` header lists a `DEV_ONLY` method on a mixed path (pre-existing) | Wait, A2 (first mixed-role paths). |
| T2: `Allow` header lists higher-role methods to a caller passing the lowest role | Wait, A2 (no such path yet). |
| T2: no test for anonymous HEAD / plain OPTIONS on a USER path -> 401 | Wait, A2 (cheap; add with the first ADMIN routes, where it matters more). |
| T3: redundant `in (200, 405)` HEAD assertion | Wait. Cosmetic. |
| T3: `current_caller` on a non-gated prod route resolves a real caller; docstring | Wait. Every router is made with `make_router`, so there is no non-gated prod route; revisit only if one appears. |
| T3: `check_origin` up to 3 times per request | Wait. Database-free, negligible. |
| T4: `azp` unchecked | Wait, A7 (M-3). |
| T4: `cffi`/`pycparser` pins differ from a clean freeze | Wait; next regeneration of `requirements-backend.txt`. Constraint-compatible, image builds and boots (staging). |
| T4: bootstrap unclaimable invite for an existing non-admin; `revoke_invite` without open guard | Wait, A2 (M-5). |
| T4 -> T5: map `IntegrityError` to a refusal | Done (`auth.py:108-110`, test `test_integrity_error_during_sign_in_is_a_refusal_not_a_500`). |
| T6: tracker not updated | Done at A1 close (tracker says accepted, final review next); set `done` on merge (M-8). |
| T6: `FUTURE_SKEW_S` comment on the wrong line | Fix before merge (M-2), one line; not blocking on its own. |
| T6: `backend_api.md` placeholder behaviour | Fix before merge (M-1), one line; CLAUDE.md contract rule. |
| T7/S1: two step counters in `up`; duplicated KeyboardInterrupt handling; README clause on hand-edited passwords | Wait; next staging-tool change (A2 acceptance at the latest). |

## Declined to judge

- Web sign-in page, account menu and capability `role` (A3); `/signin` being a 404 today is accepted by the plan.
- People management, audit, last-admin protection (A2), beyond flagging what A1 leaves for it.
- Android sign-in, token storage, interceptor host scoping (A7).
- `tests/integration/` and the Docker container tests: not run here (no database access, Docker tests skip); relied on the
  ledger and the staging acceptance.
- Real VPS behaviour (Caddy log filter with real certificates, gunicorn worker count vs the per-process `auth` limit): no VPS
  exists; the design accepts the per-process limiter.
- Gmail address canonicalisation (dots, `+tag`): the claim matches the exact verified email after strip/lower, which is the
  safer choice; whether the people page should warn about it is an A2 UX question.

## Verdict

**Ready to merge after fixes.** No critical issue; one important, documentation-only privacy gap (I-1, with the folded-in T1
`interfaces.md` minor) and two one-line fixes (M-1, M-2) should land before the merge. Everything else can wait for the phases
named above.


## Outcome (controller, 2026-12-04)

- Fixed: I-1 as docs (f2c287bc; the fetched backup dumps carry `invites` and `user_identities` and get the `users` handling
  rule), M-1 and M-2 (f2c287bc), the re-review's wording nit on the placeholder secret (backend_api.md, follow-up commit).
- Not fixed, deferred with a phase: the other minors, as triaged above (A2, A7, next staging-tool change).
- Alternative not taken for I-1: dropping `invites` from the prod backup (restores would lose unclaimed invites); open to the owner.
- Tests after the fix wave: Backend 1429, tests/sync 1102 (+11 skipped Docker), tests/docs 43, tests/staging 149,
  tests/integration 2065 passed.
