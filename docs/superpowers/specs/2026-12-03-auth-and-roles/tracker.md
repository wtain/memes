# Auth and roles epic: tracker

Status: implementation
Design: `2026-12-03-auth-and-roles-design.md` (approved 2026-12-03)

One plan per phase, written when the phase before it lands, so each plan is built on real interfaces. Every phase is accepted on
the local staging stack (A0), not only by its tests. Execution: subagent-driven (`superpowers:subagent-driven-development`), one
worktree per phase.

| Phase | What | Depends on | Plan | Status |
|---|---|---|---|---|
| A0 | Local staging stack: prod compose + Caddy + a VPS-like host container on the workstation, a dev-side clone database, `--profile staging` for the sync tools | — | `docs/superpowers/plans/2026-12-03-a0-staging-stack.md` | done (accepted and merged 2026-12-04, 4175eaec) |
| A1 | Identity core: users/identities/invites/sessions, prod-only sync class Q, roles in the route policy, Google web login and Android token exchange (backend), bootstrap admin, `anonymous_access`, image-only share page | A0 (acceptance only) | `docs/superpowers/plans/2026-12-03-a1-identity-core.md` | done (accepted and merged 2026-12-04, ba7fcf6e) |
| A2 | People management on prod: `/api/people/*`, `auth_audit`, `/admin/people` page | A1, A3 (page) | `docs/superpowers/plans/2026-12-06-a2-people-management.md` | merged to main 2026-12-07 (1d6380fe, CI green); acceptance on staging is the owner's, see `docs/superpowers/reviews/2026-12-06-a2-people-management-acceptance.md` |
| A3 | Web sign-in UX: sign-in page, account menu, capabilities with role, visibility | A1 | `docs/superpowers/plans/2026-12-06-a3-web-sign-in-ux.md` | merged to main 2026-12-07 (48cdde30, CI green); Task 6 acceptance on staging is the owner's, see `docs/superpowers/reviews/2026-12-06-a3-web-sign-in-ux-acceptance.md` |
| A4 | Contributions on prod: notes and flag suggestions, My suggestions | A1, A3 | `docs/superpowers/plans/2026-12-06-a4-contributions-on-prod.md` | merged to main 2026-12-07 (534d1786, CI green); acceptance on staging is the owner's, see `docs/superpowers/reviews/2026-12-06-a4-contributions-acceptance.md` |
| A5 | Review on dev and sync: `contribution_decisions` (D), pull of contributions/users, `/admin/contributions` | A4 | `docs/superpowers/plans/2026-12-06-a5-review-on-dev-and-sync.md` | merged to main 2026-12-07 (43e13e39, CI green); acceptance on staging is the owner's, see `docs/superpowers/reviews/2026-12-06-a5-review-acceptance.md` |
| A6 | Uploads on prod: `/api/contributions/uploads`, prod inbox, gate pull of inbox files, decision 9 superseded | A4, A5 | `docs/superpowers/plans/2026-12-06-a6-uploads-on-prod.md` | merged to main 2026-12-08 (444ee0a8, CI green); acceptance on staging is the owner's, see `docs/superpowers/reviews/2026-12-06-a6-uploads-acceptance.md` |
| A7a | Android sign-in: Credential Manager, per-environment encrypted token, host-scoped interceptor, sign-in gate, debug-only user CA trust for staging; backend nonce + `azp` (A1 review M-3) and capabilities `auth` | A1 | `docs/superpowers/plans/2026-12-04-a7a-android-sign-in.md` | merged 2026-12-05 (review `docs/superpowers/reviews/2026-12-04-a7a-android-sign-in-review.md`); phone acceptance on staging after the CI build |
| A7b | Android contributor actions (note, flag suggestions, My suggestions, uploads to prod), A7a carry-over, drawer account row | A7a, A3, A4 (A6 for uploads) | `docs/superpowers/plans/2026-12-06-a7b-android-contributor-actions.md` | merged to main 2026-12-08 (ed83dfe2, CI green); owner phone acceptance open, see `docs/superpowers/reviews/2026-12-07-a7b-android-contributor-acceptance.md` |
| A8 | Rollout: Google clients per environment, runbook, docs, issue #135 closed | all | `docs/superpowers/plans/2026-12-06-a8-rollout.md` | rolled out: all three environments are live on the VPS with Google sign-in (2026-12-29), #135 closed; open: the owner's Android contributor acceptance on a phone (#346) |

Execution order (2026-12-06): **A3 -> A2 -> A4 -> A5 -> A6 -> A7b -> A8.** A2's page needs A3's sign-in state and `people` feature, so A3 goes
first. The plans of A4-A8 were written ahead of their predecessors (owner request); each starts with a "revalidate" note and must be
re-read against the real interfaces of the phase before it. Everything the owner has to try by hand is collected in `owner-checklist.md`.

## Decisions made while planning (2026-12-03)

- **Staging is a sync profile, not a fourth environment.** The environment names `metal`/`general`/`it` are hard-coded in about
  forty CLIs and the provisioning scripts. The staging stack therefore runs environment `it` (APP_ENV=it, roles.it.sql, marker
  `memes.environment = 'it'`), and the sync tools gain `--profile staging`, which loads `deploy/staging/sync.<env>.yaml` over the
  tracked settings and refuses any target that is not a `memes-staging-*` ssh alias resolving to 127.0.0.1, and any dev database
  whose name equals the live one.
- **Caddy snippets move to a shared file** (`deploy/prod/edge/snippets.caddy`) imported by both the prod and the staging
  Caddyfile, so staging tests the same site rules instead of a copy.
- **New sync class `Q`** ("prod-only, never synced", prod writer `backend_app`) for `user_identities`, `invites`,
  `auth_sessions` (and `auth_audit` in A2). Backed up on prod except `auth_sessions`.
- **JWT verification with PyJWT[crypto]** (its `PyJWKClient` uses urllib, matching the backend's no-HTTP-client rule from
  `parse/`); the code exchange also uses urllib in a worker thread.
