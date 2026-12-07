# A4 Contributions on prod Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **Draft status:** written 2026-12-06 before A2 and A3 landed. Before Task 1, re-read `Backend/app/auth/`, `Backend/app/stage_policy.py`,
> `Frontend/memes-frontend/src/features/visibility.ts` and `src/auth/` and fix any signature this plan names that has moved.

## Revalidation (2026-12-07, after A2 and A3)

Checked against head `1d6380fe` (A2 people routes, `auth_audit`, A3 web sign-in all merged). Read-only; no code changed. Where a task text must
change, the replacement is stated here and "supersedes Task N Step X". Rows marked OK need no change.

### (a) Names, signatures and conventions

| # | What the plan names | Verified current form | Correction |
|---|---|---|---|
| 1 | `Caller` (`user_id`, role, display name) | `Backend/app/auth/roles.py`: frozen dataclass `user_id: UUID\|None, role: Role (IntEnum), display_name, session_id, via`. `caller.py` only holds `resolve_caller`. `DEV_CALLER`: `user_id None`, role ADMIN. Routes read it with `Depends(current_caller)` from `stage_policy` | Import `from Backend.app.auth.roles import Caller`. `user_id` is None on dev (see D1) |
| 2 | `_p("contributions", ("id",), 0, notes=...)` "load order after `users`" | `_p(name, key, level, setval=False, pull_first=False, notes="")`; sets class P, MIRROR_REPLACE, PROD_ALL, writer `backend_app`, `backup=True`. `users` is level 0 and has no FK link to it | Call is valid. Drop "load order after `users`": level is only a FK-parent rank, `contributions` has no FK, keep `0` |
| 3 | Alembic migration | Head is `d3a7f2c9b814` (down_revision of the new one). `tests/integration/test_auth_migration.py::test_auth_migration_is_in_the_chain_and_audit_is_the_single_head` asserts `get_heads() == [AUDIT_REVISION]` | The new head breaks that test: change it to assert the audit revision is in the chain and `get_heads() == [<contributions revision>]` |
| 4 | Settings `contributions: {daily_cap, note_max_chars}`, `abuse.contributions_per_min: 30` | No `contributions:` block exists; `abuse:` holds per-client-address buckets (`auth_per_min: 10` is the freshest). Prod overlays re-assert only the keys in `tests/sync/test_prod_settings.py` | Add both to `environments/settings.yaml`; no prod overlay line needed (as for `auth_per_min`) |
| 5 | Abuse scope `contributions` | A scope touches 4 places: `_LIMITERS` tuple and `_SETTING_KEYS` in `services/abuse.py`, `RATE_LIMITED_SCOPES` in `observability/metrics.py`, scope list in `docs/observability.md` (`rate_limited_total` row) and the `count_refusal` docstring. Call `abuse.enforce("contributions", request)`; its 429 body is the string `"Too many requests, try again in a minute"` plus `Retry-After: 60` | Add all 4; the limit is per client address, not per user (spec 6.5 is also per IP) |
| 6 | Metric `contributions_total{kind, outcome}` | A2 pattern: name in `_NAMES`, `Counter` in `_create()`, bounded frozensets, `record_*` helper that never raises; the service calls it only under `if observability.enabled():` with a lazy import; docs row in `docs/observability.md` | Follow it exactly (`CONTRIBUTIONS_COUNTER`, `record_contribution(kind, outcome)`); unknown values count as `other` |
| 7 | `ROUTE_POLICY` "five lines", `make_router` | Keys are `(method, full path)` with snake_case template names. `CONTRIBUTOR` constant exists; `make_router(prefix=, tags=)`; main.py mounts `people_router` unconditionally | Lines: `POST /api/contributions/notes`, `POST /api/contributions/flags`, `POST /api/contributions/{contribution_id}/withdraw`, `GET /api/contributions/mine`, `GET /api/contributions/context/{image_id}`, all `CONTRIBUTOR`. Mount the router outside `if not is_prod()`. Do NOT add it to `DEV_ONLY_ROUTER_MODULES` |
| 8 | Image repository "current note, active/flagged" | `Backend/app/repositories/image_repository.py::ImageRepository(session)`: `get_description_note(image_id: str) -> str\|None`, `get_status(image_id: str) -> str\|None` (None = no image), `get_is_flagged(image_id)`. Existing note route is `PUT /api/images/{image_id}/description-note`, `DEV_ONLY`, `DescriptionNoteRequest(text: str)` has no limit, empty text clears | Service takes `ImageRepository`; pass `str(uuid)`. Plan's "no limit" claim is correct (see D2) |
| 9 | `shared/schemas/contributions.schema.json` with five types | A2 convention: one `<kebab-name>.schema.json` per type plus a `$ref` line per type in `all.schema.json`; Python `Backend/app/types/generated/<snake>.py` (`Schema`), TS in `all.d.ts`, Kotlin in `Models.kt` | Supersedes Task 3 Files: create `contribution.schema.json`, `contribution-page.schema.json`, `contribution-context.schema.json`, `contribution-note-request.schema.json`, `contribution-flag-request.schema.json`; register all five in `all.schema.json`. A5 and A7b plans name `contributions.schema.json`: they must follow |
| 10 | 422 never echoes note text | `Backend/app/error_handlers.py::PRIVATE_PREFIXES = (/api/meme-from-text, /api/auth, /api/people)` | Add `"/api/contributions"` (Task 3; with a test posting an invalid body holding a distinctive string) |
| 11 | Rollout labels | `tools/rollout_preflight.py::REVISION_LABELS` and `docs/batches/use-cases/screenshot-recut-rollout.md` (item list now ends at 18, step 4 says "all eighteen", step 5 "at head d3a7f2c9b814"); a test compares list and chain | Add label `"<rev>": "A4 contributions (same upgrade)"`, item 19, "all nineteen", new head in step 5 |
| 12 | Hardcoded counts (Task 1 does not list them) | `tests/sync/test_roles.py:98` `len(P)==7 and len(app_rw)==11` -> 8 and 12; `tests/sync/test_prod_host.py:511` `len(listed)==10` -> 11; `tests/integration/sync/test_connect_fixture.py:72` `== 53` -> 54; `tests/sync/test_registry.py` `PULLED` set gains `contributions`; `docs/sync-registry.md` Class P "(7 tables)" regenerates to 8 | Add to Task 1 Files and Step 3 |
| 13 | Roles SQL / `ro` role | `sync/roles.py::RO_EXCLUDED` lists tables the prod `ro` role must not read; mirrored in `tests/sync/test_roles.py` (`RO_EXCLUDED`, and the tuple in `test_ro_reads_none_of_the_identity_tables`) | Add `contributions` to all three (user-attributed free text, like `search_history`). `sync_r` gets SELECT on P tables automatically; `backup.tables` gains one line via `sync.backup --write` |
| 14 | Route policy tests | `Backend/tests/test_stage_policy.py`: `ROUTER_MODULES` list, `ADDED_BY_P5A` set (routes not in `dev_route_snapshot.json`), count test (now 11 ANON, 19 USER, 8 ADMIN, 73 DEV_ONLY of 111); `test_route_roles.py::test_browse_mode_lowers_user_to_anon` excludes only ADMIN routes from "anonymous is never 401" | Add `"contributions"`; add the 5 routes; counts become 5 CONTRIBUTOR, 116 total; extend the browse exclusion to `(ADMIN, CONTRIBUTOR)` |
| 15 | `contribute` capability | `diagnostics.py::_FEATURE_ROUTES["contribute"] = (("POST", "/api/contributions/notes"),)`; true on prod iff the verdict exists, is not DEV_ONLY and the caller's role reaches it. `Backend/tests/test_capabilities.py::test_features_without_a_route_are_false_on_prod` asserts `contribute is False` for admin | That test must change: contribute True for contributor and admin, False for user and anonymous. Rename it |
| 16 | Page metric | `PAGE_ALLOWLIST` is mirrored in `metrics.py`, `src/telemetry/pageview.ts` and (Android names) `PageviewReporter.kt`; `test_telemetry_beacon.py` compares them | Add `/my-suggestions` to `metrics.py` and `pageview.ts` (or accept `other`; `/admin/people` was left out as admin) |
| 17 | Web feature `contribute` | `visibility.ts`: `contribute` exists, is in `SHOWN_ON_PROD` and `FAIL_CLOSED`, capability `contribute`, route prefix `/my-suggestions`. `useFeature(f)`; `FeaturesContext.role` is null on dev; `useAuth()` gives `user.role` (dev = `LOCAL_ADMIN`) | No new feature. Buttons: `useFeature("contribute") && !useFeature("curator")` (on dev curator is true, so never on dev; on prod curator is false). Existing `MemePage.stage.test.tsx` passes `loadCapabilities -> null`, which hides contribute (fail closed): new tests pass `{contribute: true}` |
| 18 | `AppLayout` nav | Groups: Find, Library, Cleanup (`feature: "cleanup"`), Admin (no group feature, entries carry their own). on prod Cleanup is hidden and Admin shows only People | Add `{ to: "/my-suggestions", label: "My suggestions", feature: "contribute" }` to Library (a group without feature is kept while one entry is visible). On dev the feature is always visible: also require `stage === "prod"` (see D6) |
| 19 | `MemePage.tsx` "curator panel" | The curator panel is `curatePanel` inside `components/MemeDetails.tsx`; `MemePage.tsx` renders `MemeDetails` then `{curator && <ProfileEditor/>}` | Place the two buttons as a sibling block after `MemeDetails` in `MemePage.tsx` (new component `contributions/ContributeBar`); no change to `MemeDetails` |
| 20 | `HttpMemesApi` "five calls" | Pattern: private `peopleFetch(path, method, body)` using `authFetch`, throws `PeopleRequestError(status, code)`; `readDetailCode` returns string details only; `MemesApi` interface + `src/test/mockApi.ts` (`makeMockApi`) must gain the same five members (the only implementers) | Add `contributionFetch` + `ContributionRequestError(status, code)` in `api/errors.ts`; mock entries in `mockApi.ts`. Error mapping by status too: a 429 without code `daily_cap` is the rate limit (string detail), a 422 has no code |
| 21 | Caddy | `snippets.caddy`: `@unmounted` list does not hold `/api/contributions*`; `@writes` answers 404 to PUT/PATCH/DELETE under `/api/*` | Plan text is right; `test_prod_caddy_container.py` (needs Docker, skips otherwise) follows `test_people_routes_...`: the path (with ids) is logged, query, bodies and headers are not |
| 22 | Docs touched by A2 that A4 also touches | `backend_api.md`; `docs/observability.md` (metric row, scope list); `docs/security/admin-permissions-todo.md` line 16: "38 of 111 routes ... none needs CONTRIBUTOR yet" and the pulled-`users` handling note (line ~113) | Update counts (43 of 116, 5 CONTRIBUTOR) and add: pulled `contributions` on dev holds user-authored text, untrusted data, same handling as `users` |

### (b) Carry-over lessons from A2 and A3

- Dev refusal is a route dependency (`_writable`), not a check in the handler, so 409 precedes path and body validation. Use `dependencies=[Depends(_writable), ...]` on the three POSTs with detail `contributions_are_made_on_prod`; test "dev + invalid body -> 409".
- Order of dependencies on a POST: `_writable`, then `enforce("contributions", request)`, then the handler. The rate limit covers the three POSTs only, not `mine`/`context`.
- `PRIVATE_PREFIXES` entry (row 10). A prod import without a `ROUTE_POLICY` verdict fails, so add the lines in the same commit as the router.
- Privacy: no note text, comment, user id, display name or contribution id in a log line or metric label. HTTP errors use fixed codes (`HTTPException(detail=code)`, `raise ... from None`). Ids in paths reach the Caddy file log by design (accepted exception in `docs/observability.md` line 63); extend that sentence to `/api/contributions/<id>/withdraw` and `/context/<image id>`. Texts only travel in bodies.
- New table checklist (A2 `8d451d4f`): model, migration, `sync/registry.py`, `sync/roles.py` (RO_EXCLUDED), four tests with hardcoded counts (row 12), `REVISION_LABELS`, rollout runbook (row 11), then `python -m sync.render --write`, `python -m sync.roles --env metal|general|it`, `python -m sync.backup --write`. Also run `pytest tests/staging/ tests/tools/` (the staging stack consumes the roles SQL) besides the roots in Global Constraints.
- Generated files: `datamodel-codegen` rewrites a `timestamp:` header in every `Backend/app/types/generated/*.py`; revert the churn in files whose schema did not change (A2 review fix `1d6380fe` did this) and commit only the new files plus `__init__.py`, `all.d.ts`, `Models.kt`.
- A prod-only table is empty on dev until a pull; `contributions` is class P so dev holds other people's rows after the A5 pull. `Caller.user_id` is None for the synthetic dev admin: anything keyed on it must be handled on dev (D1).
- The web uses `useAuth()` for the role, never `FeaturesContext.role` (null on dev); but visibility itself comes from `useFeature`.
- Role matrix tests run each route with a failing DB: a handler must not touch the session before the dependencies refuse, or the probe sees 500 instead of the verdict. Keep the `_writable` and `enforce` dependencies first.
- Do not bind any dev port for checks (CLAUDE.md); Vitest and the TestClient need none.

### (c) Plan defects and rulings

- **D1 Task 3 "Dev: the routes work as the synthetic admin has no user_id: they answer 409" is garbled.** Ruling (supersedes Task 3 Interfaces, last bullet): on dev the three POSTs answer 409 `contributions_are_made_on_prod` through `_writable`; `GET mine` answers `{items: [], nextCursor: null}` (the dev admin has no user id; pulled rows of others are never shown here, the A5 review page does that); `GET context/{image_id}` answers `{note: <live note>, pendingNote: null, pendingFlag: null}` (404 for an unknown image). The service never receives `user_id is None` (raise `ValueError` if it does).
- **D2 Spec 7.2 says "maximum note length = the existing note limit", but there is none** (`DescriptionNoteRequest.text: str`). The plan's new `contributions.note_max_chars: 1000` stands as the single limit; record the deviation in the A4 review. A live note longer than the cap cannot be re-sent unchanged: the dialog shows the count and the 422 `too_long` message; acceptable, owner edits long notes on dev.
- **D3 Supersede order vs the partial unique index.** Inserting the new pending row before closing the old one violates `(user_id, image_id, kind) WHERE status='pending'`. Ruling (Task 2 Step 3): generate the new id in Python, `UPDATE` the locked old row (`status='superseded'`, `superseded_by=<new id>`, `status_changed_at=now`), then `INSERT`. The two-tab race when no pending row exists yet (nothing to lock): insert inside `begin_nested()` and on `IntegrityError` re-read, lock and supersede (the `try_create_invite` pattern in `auth_repository.py`); never let the unique violation reach the client as 500.
- **D4 Payload shape and hash are under-specified.** Pin: note payload `{"text": <trimmed>}`; flag payload `{"reason": ..., "comment": ..., "duplicateOf": ...}` with absent keys omitted (no nulls). `payload_sha256` = sha256 hex of `json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")`. Task 1 must add `ensure_ascii=False`; A5 recomputes the same way from the stored jsonb (strings only, so jsonb round trip is stable).
- **D5 Hostile text (Review Focus 4) misses NUL and lone surrogates.** A `\u0000` makes Postgres reject the jsonb value (500) and a lone surrogate fails UTF-8 encoding. Ruling: after trim, refuse any character of category `Cc` other than `\n` and `\t`, or `Cs`, with 422 `bad_text`; apply to note text and comment. Add `bad_text` and `too_long` to the error list (`ContributionError` codes and the 422 mapping), plus `bad_cursor` 422 for a malformed cursor.
- **D6 "My suggestions" on a dev build.** `useFeature("contribute")` is true on every dev build, so the nav entry would show an always-empty page. Ruling: AppLayout shows the entry only when `stage === "prod"` (read `FeaturesContext.stage`), and the page on a dev build shows "Suggestions are made on the prod site".
- **D7 Two different 429 bodies.** `enforce` answers a string detail with `Retry-After`; the daily cap answers `{"detail": "daily_cap"}` with no `Retry-After`. Keep both; the web maps any 429 other than `daily_cap` to "Too many requests, try again in a minute." (Task 4 lists only the daily one).
- **D8 Task 1 Step 1 test "two users may each hold a pending note" and "upload row has no image_id"** need DB CHECKs to mean anything: add `ck_contributions_kind` (`note|flag|upload`), `ck_contributions_status`, `ck_contributions_image_for_kind` (`kind = 'upload' OR image_id IS NOT NULL`), and an index `(user_id, created_at DESC, id DESC)` for `mine` and the daily count.
- **D9 Daily cap and `now`.** Set `created_at` from the injected `now` (not `server_default`) so the UTC-midnight tests are deterministic; count rows with `created_at >= start of UTC day` for the user, both kinds, regardless of later status (a withdrawn row still counts, withdrawing itself does not).
- **D10 Review Focus 2 "a flagged image still accepts a note"** is moot on prod (shipped images are never flagged, `image_extras.flagged` is false there) but cheap to pin in the integration test by setting the flag in the test DB. "Not active" = `get_status(...) != "active"` -> 404 `not_found`, also for `duplicateOf`.
- **D11 Flag reasons vs the dev flag route (A5 handoff).** `mark_flagged` accepts reasons such as `duplicate_review` with `duplicateOf` (422 for another reason with `duplicateOf`). A4's `duplicate` reason maps to `duplicate_review` at acceptance; record this mapping in `constants.py` (`FLAG_REASON_TO_MARK_REASON`) so A5 does not guess.
- **D12 Clearing a note is not offered** (text must be 1..max chars, spec says "full replacement text"). State it in `backend_api.md` and the dialog; owner clears on dev.
- **D13 Spec 7.2 "decision shown with a hint"** and `decision: null` (A5) are consistent with the plan; no change. The `imageUrl` of an upload row is null (A6).

**Goal:** A contributor proposes a new description note or a flag suggestion for a meme on prod, sees "My suggestions" with their state,
and can withdraw a pending one. Nothing changes the meme itself: owner review is A5.

**Architecture:** One P-class table `contributions` (prod-origin, pulled to dev), a service enforcing the immutability, supersede and
limit rules, `POST`-only routes under `/api/contributions/*` (`CONTRIBUTOR`), and web controls on the meme page plus a "My suggestions" page.

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic, sync registry generators, React, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md` (section 7.1, 7.2, 10, 16 decision 4).

## Global Constraints

- All writes are `POST` (the edge refuses PUT/PATCH/DELETE); every route is `CONTRIBUTOR` and made with `make_router(...)`, one
  `ROUTE_POLICY` line each. Caddy keeps `/api/admin*` and `/api/uploads*` unmounted; the new prefix is `/api/contributions/*`.
- `contributions` is class **P**: id uuid, user_id uuid, kind `note|flag|upload`, image_id uuid null, payload jsonb, payload_sha256 text,
  status `pending|withdrawn|superseded`, superseded_by uuid null, created_at, status_changed_at. **A payload is immutable**; rows are never
  deleted on prod. No foreign key to `images` or `users` (a P table is mirror-replaced on dev).
- Re-submitting supersedes the pending row of the same (user, image, kind) in the same transaction (`superseded_by` set); partial unique
  index `(user_id, image_id, kind) WHERE status = 'pending' AND kind IN ('note','flag')`.
- Flag reasons (my call, spec 15): `duplicate`, `not_a_meme`, `offensive`, `broken_image`, `other`; `duplicateOf` allowed only with
  `duplicate` and must be another existing active image; `comment` at most 300 characters; `other` requires a comment.
- Note proposal: full replacement text, trimmed, 1..`contributions.note_max_chars` (new tracked setting, default 1000; the existing note
  route has no limit), different from the current note. Daily cap `contributions.daily_cap` (200 per user per UTC day) answers 429
  `{"detail": "daily_cap"}`.
- Privacy: the API returns display names only and never another user's contributions; note text and comments never appear in a log
  line or a metric label. Metric `contributions_total{kind, outcome}` (outcome in `created|superseded|withdrawn|refused`).
- Decision 4: an accepted flag does not hide the image on prod. The UI says so (A5 supplies the decision; this phase only reserves the
  copy in "My suggestions").
- Backend before each commit: `cd Backend && pytest`; registry/model changes also `pytest tests/sync/ tests/docs/`, the whole
  `tests/integration/` root, `python -m sync.render --write`, `python -m sync.roles --env metal|general|it`, `python -m sync.backup --write`.
  Web: `tsc -b`, `eslint src/ --max-warnings 0`, `vitest run`. Types regenerated into the three trees.

## Review Focus

1. A contributor double-clicks "Send" or sends from two tabs: exactly one pending row per (user, image, kind) results (the second
   supersedes the first), no 500 from the unique index. Pinned in Task 2 (concurrent submit).
2. The image is flagged, deleted or not active on prod when the note or flag arrives: 404 for a missing or inactive image; a flagged image
   still accepts a note. Pinned in Task 2.
3. A contributor reads `GET /api/contributions/mine` right after another contributor submitted for the same image: only own rows, ever;
   the same via `context`. Pinned in Task 3 (two users).
4. A hostile note (10,000 characters, control characters, HTML, only whitespace): length refused 422, whitespace-only refused, the text is
   stored as plain text and shown escaped. Pinned in Task 2 and Task 4.
5. Withdrawing someone else's row or one already superseded: 404 for another user's, 409 `not_pending` for a settled one; withdrawing twice
   is a 409, not a second state change. Pinned in Task 2.

---

### Task 1: Table, registry, settings

**Files:**
- Modify: `Storage/models.py` (`Contribution`), `sync/registry.py` (`_p("contributions", ("id",), 0, notes="prod-origin; pulled for owner review")`
  with the load order after `users`), `environments/settings.yaml` (`contributions: {daily_cap: 200, note_max_chars: 1000}`), generated
  `docs/sync-registry.md`, `deploy/prod/sql/roles.<env>.sql`, `deploy/prod/backup.tables`
- Create: Alembic migration; `Backend/app/contributions/constants.py` (`KINDS`, `STATUSES`, `FLAG_REASONS`, limits read from settings)
- Test: `tests/sync/`, `tests/integration/test_contributions_migration.py`

**Interfaces:**
- Produces: `Contribution` model and the two constants modules above; `payload_sha256` = sha256 hex of the canonical JSON of the payload
  (`json.dumps(payload, sort_keys=True, separators=(",", ":"))`, UTF-8) - A5's decision hash check depends on this exact definition.

- [ ] **Step 1: Failing tests:** registry classification covers `contributions` (class P, mirror, prod writer `backend_app`); roles SQL grants it to
  `memes_<env>_app`; migration round trip; `test_one_pending_note_per_user_and_image` and the same for flags (second pending insert fails; after
  `status` leaves `pending` a new one is allowed); two users may each hold a pending note for one image; an `upload` row has no `image_id`.
- [ ] **Step 2: Run** `pytest tests/sync/ -v` and the integration file - FAIL.
- [ ] **Step 3: Implement**; run the three generators.
- [ ] **Step 4: Run** `pytest tests/sync/ tests/docs/ -v` and the whole `tests/integration/` root - PASS.
- [ ] **Step 5: Commit** `feat(contributions): contributions table (class P) and settings`.

### Task 2: Service and repository

**Files:**
- Create: `Backend/app/services/contribution_service.py`, `Backend/app/repositories/contribution_repository.py`
- Modify: `Backend/app/observability/metrics.py` (`CONTRIBUTIONS`, `record_contribution(kind, outcome)`)
- Test: `Backend/tests/test_contribution_service.py`, `tests/integration/test_contribution_repository.py`

**Interfaces:**
- `ContributionService(repo, images_repo)`; each method takes `caller: Caller` (its `user_id` is not None) and `now`:
  `submit_note(image_id: uuid.UUID, text: str) -> ContributionRow`, `submit_flag(image_id, reason: str, comment: str | None,
  duplicate_of: uuid.UUID | None) -> ContributionRow`, `withdraw(contribution_id) -> ContributionRow`, `list_mine(kind: str | None, cursor:
  str | None, limit: int) -> Page[ContributionRow]` (newest first, keyset cursor on `(created_at, id)`), `context(image_id) ->
  ContributionContext` = `{note: str | None, pendingNote: ContributionRow | None, pendingFlag: ContributionRow | None}`.
  Errors: `ContributionError(code)` with `not_found` (image or row), `no_change`, `bad_reason`, `bad_duplicate`, `daily_cap`, `not_pending`.
- The service reads the current note from the images repository (the live note on prod is the promoted one). Supersede and insert run in one
  transaction with `SELECT ... FOR UPDATE` on the existing pending row.

- [ ] **Step 1: Failing tests:** each rule of the Global Constraints (one test per bullet: immutability - re-submit creates a new row and supersedes
  the old; limits; reasons; `duplicateOf` only with `duplicate`, same image refused, missing image refused; daily cap counts both kinds,
  resets at 00:00 UTC; `no_change`); Review Focus 1, 2 and 5; `payload_sha256` equals the documented definition; metrics carry only the
  bounded labels. Integration: `test_concurrent_submit_leaves_one_pending` (two sessions).
- [ ] **Step 2: Run** `cd Backend && pytest tests/test_contribution_service.py -v` and the integration file - FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `cd Backend && pytest` and the integration file - PASS.
- [ ] **Step 5: Commit** `feat(contributions): contribution service with supersede, withdraw and limits`.

### Task 3: Routes

**Files:**
- Create: `Backend/app/api/contributions.py`, `shared/schemas/contributions.schema.json` (`ContributionNoteRequest`, `ContributionFlagRequest`,
  `Contribution`, `ContributionPage`, `ContributionContext`)
- Modify: `Backend/app/main.py`, `Backend/app/stage_policy.py` (five lines), `Backend/app/services/abuse.py` (scope `contributions`,
  `abuse.contributions_per_min: 30` in `environments/settings.yaml`), `backend_api.md`, `docs/observability.md`,
  `tests/sync/test_prod_caddy_container.py` (the prefix passes; PUT/PATCH/DELETE under it answer 404)
- Regenerate: TypeScript, Kotlin, Python types

**Interfaces:**
- `POST /api/contributions/notes {imageId, text}` -> 201 `Contribution`; `POST /api/contributions/flags {imageId, reason, comment?,
  duplicateOf?}` -> 201; `POST /api/contributions/{id}/withdraw` -> `Contribution`; `GET /api/contributions/mine?kind=&cursor=&limit=` (limit
  1..100, default 50) -> `{items: Contribution[], nextCursor: string | null}`; `GET /api/contributions/context/{imageId}` ->
  `ContributionContext`. `Contribution` = `{id, kind, imageId, imageUrl, payload, status, createdAt, statusChangedAt, decision: null}`
  (`decision` stays null until A5 fills `{result: "accepted"|"rejected", comment}`). Errors: 404 `not_found`, 409 `no_change`/`not_pending`,
  422 `bad_reason`/`bad_duplicate`/validation, 429 `daily_cap` and the rate limit. `Cache-Control: no-store` on every answer.
- Dev: the routes work as the synthetic admin has no `user_id`: they answer 409 `contributions_are_made_on_prod`.

- [ ] **Step 1: Failing tests:** one per route and error; role matrix (anonymous 401, user 404, contributor and admin served);
  Review Focus 3 with two users; `test_contribution_text_never_in_logs_or_metrics` (distinctive note text and comment); the rate limit
  answers 429 on the 31st call in a minute; schema validation of the answers.
- [ ] **Step 2: Run** `cd Backend && pytest tests/test_contribution_endpoints.py tests/test_route_roles.py -v` - FAIL.
- [ ] **Step 3: Implement**; regenerate types; document every route in `backend_api.md`.
- [ ] **Step 4: Run** `cd Backend && pytest`, `pytest tests/sync/ tests/docs/ -v` - PASS.
- [ ] **Step 5: Commit** `feat(contributions): /api/contributions routes for contributors`.

### Task 4: Web: suggest a note, suggest a flag, My suggestions

**Files:**
- Create: `src/contributions/SuggestNoteDialog.tsx`, `src/contributions/SuggestFlagDialog.tsx`, `src/contributions/useContributions.ts`,
  `src/pages/MySuggestionsPage.tsx`
- Modify: `src/pages/MemePage.tsx` (the two buttons, shown when the `contribute` feature is visible and the curator panel is not),
  `src/app/router.tsx` (`/my-suggestions`), `src/app/AppLayout.tsx` (nav entry, `contribute` feature), `src/api/MemesApi.ts` and
  `HttpMemesApi.ts` (five calls)
- Test: `src/contributions/*.test.tsx`, `src/pages/MySuggestionsPage.test.tsx`, `src/pages/MemePage.stage.test.tsx` (extend)

**Interfaces:**
- Note dialog: textarea prefilled from `context.note`, a live character count, "Send suggestion"; when `pendingNote` exists the dialog says
  "You already suggested a note. Sending again replaces it." Flag dialog: reason radio list ("Duplicate of another meme", "Not a meme",
  "Offensive", "Broken image", "Other"), comment, and for "Duplicate" a field for the other meme's page address or id (parsed to an id).
- My suggestions: rows with the meme thumbnail, kind, what was proposed, a state chip (text: "Waiting", "Withdrawn", "Replaced by a newer
  suggestion"; "Accepted"/"Not accepted" arrive with A5), a "Withdraw" button on `Waiting` rows with the hint "It may already be under review."
  and, for accepted flags, "The meme will leave the site with a later update." All text is rendered as text (no HTML injection).

- [ ] **Step 1: Failing tests:** dialogs prefill, send and show the replace hint; the five reasons; duplicate id parsing; error codes map to
  fixed messages ("Nothing changed.", "Daily limit reached.", "Something went wrong."); My suggestions rows, withdraw flow and hints;
  the buttons are absent for a non-contributor and on a dev build's curator view; hostile text is displayed escaped.
- [ ] **Step 2: Run** `vitest run src/contributions src/pages` - FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tsc -b`, `eslint src/ --max-warnings 0`, `vitest run` - PASS.
- [ ] **Step 5: Commit** `feat(web): suggest a note or a flag, My suggestions`.

### Task 5: Acceptance on the staging stack (owner checklist)

**Files:**
- Create: `docs/superpowers/reviews/2026-12-06-a4-contributions-acceptance.md`
- Modify: `docs/superpowers/specs/2026-12-03-auth-and-roles/tracker.md`, `owner-checklist.md`

- [ ] **Step 1: Rebuild staging**; invite a test Google account as contributor (people page, A2).
- [ ] **Step 2: Check and record:** the contributor sees both buttons on a meme and "My suggestions"; a plain user sees neither; send a note
  (prefilled with the live note) and a flag; send the note again (replaced; one "Waiting" row); withdraw the flag; the daily cap
  (`contributions.daily_cap` lowered to 2 in the staging override) answers "Daily limit reached."; the admin's `/api/contributions/mine`
  shows only the admin's own rows; `psql`: rows exist in `contributions`, none in other tables; logs and `/metrics` contain no note text.
- [ ] **Step 3: Commit** `docs(auth): A4 acceptance on staging`.
