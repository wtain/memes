# A4 Contributions on prod Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **Draft status:** written 2026-12-06 before A2 and A3 landed. Before Task 1, re-read `Backend/app/auth/`, `Backend/app/stage_policy.py`,
> `Frontend/memes-frontend/src/features/visibility.ts` and `src/auth/` and fix any signature this plan names that has moved.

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
