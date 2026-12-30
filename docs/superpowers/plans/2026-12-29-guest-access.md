# Guest access on prod Implementation Plan

> **For agentic workers:** executed with superpowers:subagent-driven-development, one task at a time.

**Goal:** signed-out visitors view and search all three prod sites, rate limited, with their searches marked as guest.

**Architecture:** a `GUEST` verdict in `ROUTE_POLICY`; the route gate resolves the caller and applies guest limits in
one place. A context variable carries the guest mark to the recorders.

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic, Dynaconf, React + Vite, Caddy.

**Spec:** `docs/superpowers/specs/2026-12-29-guest-access-design.md`

## Global Constraints

- Modes: `auth.anonymous_access` is `closed` (default) or `guest`; `browse` is removed; anything else is a startup error.
- Prod limits per client address and worker: `abuse.guest_reads_per_min` 90, `abuse.guest_search_per_min` 20,
  `abuse.guest_max_page_size` 20. Developer defaults 0 (off). Over a limit: 429 with `Retry-After: 60`.
- Prod `capabilities.auth.anonymousAccess` always says `closed`; the new optional boolean `guestAccess` carries the
  mode. Dev keeps `browse` and `guestAccess: false`. No Android change.
- No search text, address, token or image id in logs or metric labels (`docs/observability.md`).
- Dev behaviour is unchanged. New shared settings get developer defaults in `environments/settings.yaml`.
- Never read `environments/.env*`; the only database you may use is
  `postgresql+asyncpg://ocr:ocr@localhost:5432/ocrdb_test`. Never bind ports 8081-8083 or 5173-5175.
- Python: `H:/workspace_sandbox/memes/.venv311/Scripts/python -m pytest`, from the worktree root. Run `Backend/`
  tests from `Backend/`, and each other test root in its own command. Do not `pip install` anything.
- Text for users goes through `t` (`src/i18n/en.ts`, `ru.ts`).

## Review Focus

- A signed-in user (cookie or bearer) on a guest route is never limited, capped or marked (task 1).
- A forged or expired token is served and limited as a guest, not refused (task 1).
- With guest access off, everything answers as today and no guest limit is charged (task 1).
- A guest asking for `limit=100` gets 20 results and a cursor that still pages onward (task 2).
- A guest's mark never carries over to the next request (task 3).

---

### Task 1: Route policy, gate and guest read limit

**Files:** `Backend/app/stage_policy.py`, `Backend/app/auth/roles.py` (if the verdict constants live there),
`Backend/app/services/abuse.py`, the client-context middleware in `Backend/app/middleware.py`,
`Backend/app/api/share.py`, `Backend/app/observability/metrics.py` (`RATE_LIMITED_SCOPES` gets `guest_read`),
`environments/settings.yaml` (`abuse.guest_reads_per_min: 0`), `environments/settings.prod.yaml` (90).
**Tests:** `Backend/tests/test_stage_policy.py`, `test_route_roles.py`, `test_share_endpoint.py`, `test_abuse_bounds.py`.

**Produces:**
- verdict constant `GUEST`; `ANONYMOUS_ACCESS_MODES = ("closed", "guest")`;
  `effective_verdict(GUEST)` is `ANON` in guest mode, else `USER`. `USER` is no longer lowered in any mode.
- `abuse.current_guest: ContextVar[bool]` (default False), set True by the gate for an anonymous caller on a `GUEST`
  route, reset by `ClientContextMiddleware` for every request.
- limiter name `guest_read` (setting `abuse.guest_reads_per_min`).

The 14 `GUEST` routes, exactly: `GET /api/images`, `/api/images/trending`, `/api/images/meme/{image_id}`,
`/api/images/meme/{image_id}/popularity`, `/api/images/meme/{image_id}/saves`,
`/api/images/meme/{image_id}/impressions`, `/api/images/{image_id}/similar`,
`/api/images/{image_id}/descriptions`, `/api/concepts`, `/api/concepts/for-image`, `/api/concepts/top-images`,
`/api/concepts/{concept_id}`, `/api/recommendations`, and `POST /api/telemetry/pageview`.

On a `GUEST` route the gate always resolves the caller (guest mode or not). With guest mode off it behaves exactly
as a `USER` route. With it on, an anonymous caller (including one with a stale token) passes after one `guest_read`
charge; a signed-in caller passes uncharged. A failed session lookup stays 503. `share.py` sends an anonymous visitor
to the meme page when guest mode is on.

- [ ] Write failing tests: the exact guest route set is asserted; status for anonymous and each role in both modes;
  `POST .../saves` stays 401 for a guest; 91st guest read is 429 with `Retry-After: 60` while a signed-in caller
  (cookie and bearer) is unaffected; a forged token is served and charged; with mode `closed` no bucket is charged;
  a wrong method reveals no more than today; `browse` is a startup error. Replace the `browse` tests.
- [ ] Implement; run the Backend tests; commit `feat(auth): guest routes with a read limit (#342)`.

### Task 2: Search limit, page cap, capabilities, prod switch

**Files:** `Backend/app/services/abuse.py`, `Backend/app/api/images.py`, `recommendations.py`, `concepts.py`,
`diagnostics.py`, `shared/schemas/capabilitiesauth.schema.json` and all three generated trees (TypeScript:
`Frontend/generate-types.sh`; Kotlin: `AndroidClient/scripts/generate_dtos.py`; Python: see `docs/generation.md`),
`environments/settings.yaml`, `settings.prod.yaml`, `settings.{metal,general,it}.prod.yaml`, `metrics.py`.
**Tests:** `Backend/tests/test_abuse_bounds.py`, `test_diagnostics_endpoints.py`, `tests/sync/test_prod_settings.py`.

**Consumes:** `abuse.current_guest`, limiter `guest_read`.
**Produces:** limiter `guest_search` (scope `guest_search`); `abuse.guest_page_limit(limit: int) -> int`
(`min(limit, abuse.guest_max_page_size)` for a guest, `limit` otherwise or when the setting is 0).

- `GET /api/images` with a non-blank `q` or facets also charges `guest_search` for a guest.
- Every `GUEST` route that takes `limit` passes it through `guest_page_limit`.
- `CapabilitiesAuth` gets optional `guestAccess: boolean`; on prod `anonymousAccess` is always `closed`.
- The three env prod overlays set `auth.anonymous_access: guest`.

- [ ] Failing tests: 21st guest search is 429 while the browse feed still answers; a guest `limit=100` yields a
  20-item page with a usable `nextCursor`, a signed-in one is not capped; capabilities in guest mode gives
  `anonymousAccess == "closed"`, `guestAccess is True`, `features.concepts is True`; prod setting values.
- [ ] Implement, regenerate types, commit `feat(auth): guest search limit, page cap and capabilities (#342)`.

### Task 3: Guest mark in the data

**Files:** `Storage/models.py`, a new migration in `Storage/alembic/versions/` (on the single current head),
`Backend/app/repositories/history_repository.py`, `repository/meme_impressions.py`,
`Backend/app/services/history_recorder.py`, `impression_recorder.py`, `tools/rollout_preflight.py` (its column
list), `docs/schema.md`.

**Consumes:** `abuse.current_guest`.
**Produces:** `SearchHistory.guest` and `MemeImpression.guest`: `Boolean, nullable=False, server_default false`;
`HistoryRepository.add(..., guest: bool = False)`; `record_many(surface, image_ids, search_history_id, guest: bool = False)`.

- [ ] Failing tests: a guest search and a guest similar view write marked rows, signed-in ones unmarked; a guest
  request followed by a signed-in request on the same app marks only the first.
- [ ] Implement. Verify the migration up and down on `ocrdb_test`; run the whole of `tests/integration/`
  (`DATABASE_URL` as above on the command line), `tests/sync/`, `tests/docs/` and Backend. Commit
  `feat(history): mark guest searches and impressions (#342)`.

### Task 4: Discovery reports

**Files:** `repository/discovery_report.py`, `Backend/app/services/discovery_report_service.py`,
`Backend/app/api/admin_discovery.py`, `tools/discovery_report.py`, `backend_api.md` (these three endpoints),
`Frontend/memes-frontend/src/components/discovery/`, the discovery calls of `src/api/`, `src/pages/DiscoveryPage.tsx`.

**Consumes:** the `guest` columns.
**Produces:** `include_guests: bool = False` on `memes_report`, `queries_report`, `misses_report` and the service;
API query `includeGuests`; CLI `--include-guests`; a checkbox "Include guests" on the Discovery page (admin screen,
English only).

By default guest searches and guest impressions are left out. With guests included, the queries report's tail-page
window and the misses sessions are also partitioned by `guest`.

- [ ] Failing tests with guest and signed-in rows for the three reports, default and included (integration), the API
  parameter, the CLI flag, the checkbox.
- [ ] Implement; run all of `tests/integration/`, `tests/tools/`, Backend, `vitest run`, `tsc -b`, `eslint src/`.
  Commit `feat(discovery): leave guests out of the reports by default (#342)`.

### Task 5: Guest request metric

**Files:** `Backend/app/observability/metrics.py`, the gate or `abuse.py` where guest requests are served, the
Grafana dashboard checked by `tests/docs/test_observability_dashboards.py`, `docs/observability.md`.

**Produces:** `record_guest_request(kind: str)`; counter `guest_requests_total{kind="read"|"search"}`, unknown kinds
ignored, counted only for requests that passed the limits. One dashboard panel.

- [ ] Failing tests: a served guest read and search count; a refused one and a signed-in one do not.
- [ ] Implement; Backend and `tests/docs/`; commit `feat(obs): count guest requests (#342)`.

### Task 6: Web guest mode

**Files:** `src/auth/AuthGate.tsx`, `AccountMenu.tsx`, `src/pages/SignInPage.tsx`, `src/components/NotFoundButton.tsx`,
the list and page error states that show a load failure, `src/api/`, `src/i18n/en.ts`, `ru.ts`, their tests.

**Consumes:** `capabilities.auth.guestAccess`.

- Anonymous and `guestAccess`: the app renders (still waiting for the caller to be known); the account menu shows
  the "Sign in" link. `anonymousAccess === "browse"` handling is replaced by `guestAccess`.
- Sign-in page with `guestAccess`: line "Browsing is open to everyone. Accounts are by invitation only." and a link
  "Continue without signing in" to `next`. Without it, unchanged.
- "I didn't find it" is not rendered for an anonymous visitor on a prod build.
- A 429 from a list or page load shows "Too many requests. Try again in a minute, or sign in."

- [ ] Failing tests for each, plus a Russian render (`src/test/russian.tsx`).
- [ ] Implement; `vitest run`, `tsc -b`, `eslint src/` with 0 warnings; commit `feat(web): guest mode (#342)`.

### Task 7: About page and indexing

**Files:** new `src/pages/AboutPage.tsx` and test, `src/app/router.tsx`, `AppLayout.tsx`, `SignInPage.tsx`, i18n,
`Frontend/memes-frontend/public/robots.txt`, `index.html`, `deploy/prod/edge/snippets.caddy`,
new `tests/sync/test_edge_noindex.py`.

- `/about` is routed outside `AuthGate` (as `/signin`). Linked from the sign-in page and from a footer shown to
  anonymous visitors on prod. English and Russian text saying: private meme search; browsing is open; searches are
  recorded without your name or address; accounts are by invitation. No contact address (#344). When guest access
  is off, the "browsing is open" sentence is left out.
- Caddy `memes_site`: `X-Robots-Tag: noindex` on every path but `/`, `X-Robots-Tag: noimageindex` on `/`.
- `robots.txt`: allow all. `index.html`: a meta description.

- [ ] Failing tests: the page renders signed out in both modes and in Russian; the footer link; the snippet test
  reads both headers and their matchers.
- [ ] Implement; web checks and `tests/sync/`; if Docker is available run `caddy validate` with the pinned image as
  `deploy/prod/README.md` describes. Commit `feat(web): about page and noindex headers (#342)`.

### Task 8: Docs

**Files:** `backend_api.md`, `docs/security/admin-permissions-todo.md`, section 5 of
`docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md` (an addendum),
`deploy/prod/README.md` (rollout: migrate dev and prod, release `it`, update the edge snippet, watch, then `general`
and `metal`; check list; rollback by `closed`), `CLAUDE.md` (the route verdict invariant: `GUEST`).

- [ ] Update; run `tests/docs/` and `tests/sync/`; commit `docs: guest access on prod (#342)`.

After the tasks: whole-branch review, one fix wave, review report in `docs/superpowers/reviews/`, pull request.
The end-to-end check on local staging happens only after the owner agrees.
