# A5 Review on dev and sync Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **Draft status:** written 2026-12-06 before A4 landed. Before Task 1, re-read `Storage/models.py` (`Contribution`),
> `Backend/app/contributions/constants.py`, `Backend/app/repositories/contribution_repository.py` and `sync/registry.py`; fix any name
> this plan uses that has moved.

**Goal:** The owner reviews pulled contributions on dev (`/admin/contributions`): accepting a note writes it as the image's description
note, accepting a flag runs the normal flag, and the decisions reach prod with the next promote, where the contributor sees them.

**Architecture:** `contribution_decisions` is a class D table (dev-origin, shipped by promote, upsert by key). `contributions` and `users`
(class P) already arrive through the normal pull. A dev-only review service applies a decision and writes its row in one transaction;
prod joins decisions to a contributor's rows by id and ignores a decision whose `payload_sha256` differs from the row's.

**Tech Stack:** FastAPI, SQLAlchemy, Alembic, `sync/` registry and promote, React.

**Spec:** `docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md` (7.1, 7.2, 7.4, 9, 13 layer 2).

## Global Constraints

- `contribution_decisions` (class D): `contribution_id uuid pk`, `decision` `accepted|rejected`, `payload_sha256 text`, `comment text null`
  (at most 300 characters, shown to the contributor), `decided_at timestamptz`. **No foreign key** to `contributions` (different origins; a
  mirror-replace would cascade or fail). Sync: `_d("contribution_decisions", UPSERT, GLOBAL_SET, ("contribution_id",), <level>)`; it must
  be written by `sync_writer` and only read by `backend_app` (generated roles SQL). It is never pruned (decision 27: nothing is removed
  from prod).
- Rules of spec 7.1: only a row pulled as `pending` can be decided; a withdrawn or superseded row shows greyed out and cannot be decided
  (409 `not_pending`); one decision per contribution (409 `already_decided`); **the owner's decision wins over a later withdraw**: the
  note or flag is applied on dev and prod shows the decision; prod's `list_mine` shows the decision when its `payload_sha256` equals the
  row's, else the row's own status.
- Review routes are dev-only: under `/api/admin/contributions`, verdict `DEV_ONLY`, the router imported only on dev like the other admin
  routers. The caller is the synthetic dev admin.
- Accept a note: the owner may edit the text first; the final text is written through `ImageService.set_description_note` (the same logic as
  an owner edit), so the next `description_pipeline` run rebuilds lemmas, embeddings and tags. Accept a flag: `ImageService.mark_flagged`
  with the reason mapping below and the popularity absorption when `duplicateOf` is given. The image **stays visible on prod** (decision 4).
- Reason mapping (my call): `duplicate` -> `duplicate_review` (needs `duplicateOf`; without it the owner picks one or rejects), `not_a_meme`,
  `offensive`, `broken_image` -> the same string, `other` -> `other`. The builder checks the existing flag reasons in use
  (`image_repository.get_flag_reason` callers) and keeps these strings if free.
- Privacy: users' emails are in dev's pulled `users`; the review page shows display names only. No agent gets the main `DATABASE_URL`
  (CLAUDE.md); the staging round trip uses `--profile staging` and its clone database, and every sync command is read from its dry-run
  report before `--apply` (CLAUDE.md, Key invariants).
- Backend: `cd Backend && pytest`; `pytest tests/sync/ tests/docs/`, the whole `tests/integration/` root, `python -m sync.render --write`,
  `python -m sync.roles --env metal|general|it`. Web: `tsc -b`, `eslint src/ --max-warnings 0`, `vitest run`. Types regenerated.

## Review Focus

1. A contributor edits (supersedes) or withdraws between the pull and the decision: the review queue refuses to decide a row that is not
   `pending` in the pulled data, and a decision made on a row whose hash later differs is ignored on prod. Pinned in Task 3 and Task 2.
2. The owner double-clicks "Accept", or two browser tabs decide the same row: one decision row, one note write (`already_decided` for the
   second). Pinned in Task 3.
3. The image was deleted, flagged or merged on dev since the pull: accepting a note on a missing image is refused with a clear message
   (409 `image_gone`), a flag on an already flagged image is idempotent. Pinned in Task 3.
4. A promote ships decisions for contributions that prod no longer holds as pending (a restored prod, a reset staging): the promote does
   not fail, the decision rows simply match nothing. Pinned in Task 1 (integration).
5. The next pull after a decision: the mirror-replace of `contributions` does not touch `contribution_decisions`, so a decided row stays
   decided on dev. Pinned in Task 1.

---

### Task 1: Decisions table and sync

**Files:**
- Modify: `Storage/models.py` (`ContributionDecision`), `sync/registry.py`, generated `docs/sync-registry.md`,
  `deploy/prod/sql/roles.<env>.sql`, `deploy/prod/backup.tables` (a D table is not "prod writes": the prod backup includes it as for other
  D tables, follow the generator), `docs/sync/promote.md` (the new table in the list of shipped tables)
- Create: Alembic migration
- Test: `tests/sync/`, `tests/integration/sync/test_contributions_roundtrip.py`

**Interfaces:**
- `ContributionDecision` model as in Global Constraints. The promote digest group: `"contrib"` (a new digest name) so a change in decisions
  shows in the promote plan as its own line.

- [ ] **Step 1: Failing tests:** registry classification (class D, upsert, global set, key, writer `sync_writer`); roles SQL: `sync_writer`
  writes, `backend_app` only selects; migration round trip; integration (clone dev DB and a prod-shaped DB through the existing fixtures of
  `tests/integration/sync/`): pull copies `contributions` and `users` into dev (mirror-replace) and leaves `contribution_decisions` alone
  (Review Focus 5); promote ships a decision, a second promote with an unchanged table is a no-op; a decision whose contribution is
  absent on prod is shipped without error (Review Focus 4).
- [ ] **Step 2: Run** `pytest tests/sync/ -v` and `DATABASE_URL=postgresql+asyncpg://ocr:ocr@localhost:5432/ocrdb_test pytest tests/integration/sync/test_contributions_roundtrip.py -v` - FAIL.
- [ ] **Step 3: Implement** model, migration, registry, digest group; run the generators; update the sync docs.
- [ ] **Step 4: Run** `pytest tests/sync/ tests/docs/ -v` and the whole `tests/integration/` root - PASS.
- [ ] **Step 5: Commit** `feat(contributions): contribution_decisions (class D) and its promote`.

### Task 2: Prod: decisions in "My suggestions"

**Files:**
- Modify: `Backend/app/repositories/contribution_repository.py` (`list_mine` left-joins decisions), `Backend/app/services/contribution_service.py`,
  `shared/schemas/contributions.schema.json` (`decision` object), `backend_api.md`; regenerate types
- Test: `Backend/tests/test_contribution_service.py` (extend), `tests/integration/test_contribution_repository.py` (extend)

**Interfaces:**
- `Contribution.decision`: `null` or `{result: "accepted" | "rejected", comment: string | null, decidedAt: string}`; set only when
  `decision.payload_sha256 == contribution.payload_sha256`. `status` stays the row's own status; the web and Android derive the label
  (`decision` wins over `status`).

- [ ] **Step 1: Failing tests:** accepted, rejected, no decision, decision with a different hash (ignored), decision for a withdrawn row
  (still shown: the owner's decision wins), another user's decision never leaks.
- [ ] **Step 2: Run** `cd Backend && pytest tests/test_contribution_service.py -v` - FAIL.
- [ ] **Step 3: Implement**; regenerate; update `backend_api.md`.
- [ ] **Step 4: Run** `cd Backend && pytest` and the integration file - PASS.
- [ ] **Step 5: Commit** `feat(contributions): contributors see the owner's decision`.

### Task 3: Dev review service and routes

**Files:**
- Create: `Backend/app/services/contribution_review_service.py`, `Backend/app/api/admin_contributions.py`,
  `shared/schemas/admin-contributions.schema.json` (`ReviewItem`, `ReviewPage`, `DecideRequest`)
- Modify: `Backend/app/main.py` (dev only, as the other admin routers), `Backend/app/stage_policy.py` (three `DEV_ONLY` lines),
  `backend_api.md`; regenerate types
- Test: `Backend/tests/test_contribution_review.py`, `tests/integration/test_contribution_review.py`

**Interfaces:**
- `GET /api/admin/contributions?kind=&user=&state=pending|decided|all&cursor=&limit=` -> `{items: ReviewItem[], nextCursor}`; `ReviewItem` =
  `{id, kind, contributorName, imageId, imageUrl, payload, status, createdAt, decision, currentNote, currentlyFlagged}` (`decision`
  matched by hash as in Task 2). Pending-undecided first, oldest first.
- `POST /api/admin/contributions/{id}/decide {decision: "accepted"|"rejected", comment?, finalText?, duplicateOf?}` -> `ReviewItem`.
  `finalText` only for notes (default = the proposal); `duplicateOf` only to complete a `duplicate` flag that came without one.
  One transaction: apply (note write or flag), then insert the decision row with the contribution's `payload_sha256`.
  Errors: 404 `not_found`, 409 `not_pending`, `already_decided`, `image_gone`, 422 `bad_final_text` (empty), `needs_duplicate_of`.
- `ContributionReviewService(session)`: `queue(...)`, `decide(contribution_id, decision, comment, final_text, duplicate_of, now)`.

- [ ] **Step 1: Failing tests:** accept note (final text written, decision row, hash recorded), accept note with edited text, reject, accept
  flag (flag set with the mapped reason; `duplicate` with `duplicateOf` records the popularity edge), the four error codes; Review Focus 1,
  2 (two concurrent decides: one wins) and 3; the queue filters and ordering; the routes answer 404 under `APP_STAGE=prod` (probe).
- [ ] **Step 2: Run** `cd Backend && pytest tests/test_contribution_review.py -v` and the integration file - FAIL.
- [ ] **Step 3: Implement**; regenerate; document the routes.
- [ ] **Step 4: Run** `cd Backend && pytest` and the integration file - PASS.
- [ ] **Step 5: Commit** `feat(contributions): owner review service and dev routes`.

### Task 4: `/admin/contributions` page

**Files:**
- Create: `src/pages/AdminContributionsPage.tsx`, `src/contributions/review/ReviewRow.tsx`, `src/contributions/review/NoteDiff.tsx`
- Modify: `src/app/router.tsx`, `src/app/AppLayout.tsx` (entry under Admin; the whole group is hidden on prod already by `admin`),
  `src/api/MemesApi.ts` and `HttpMemesApi.ts` (two calls)
- Test: `src/pages/AdminContributionsPage.test.tsx`, `src/contributions/review/NoteDiff.test.tsx`

**Interfaces:**
- The page lists the queue with filters (kind, contributor, state). A note row shows the image, the current note, the proposal and a word-level
  diff (`NoteDiff({before, after})`, a small pure function and component, no new dependency unless the builder finds the function over 60 lines),
  an editable "Final text" box prefilled with the proposal, a comment field, "Accept" and "Reject". A flag row shows the image, the reason,
  the comment and, for a duplicate, the other meme with a link, plus the same buttons. Withdrawn or superseded rows are greyed out with no
  buttons. After a decision the row shows the result.

- [ ] **Step 1: Failing tests:** each row kind; diff output for added, removed and unchanged words; accept sends `finalText` only when it
  differs; buttons absent on non-pending rows; an error code shows its fixed message; the page route is hidden on a prod build.
- [ ] **Step 2: Run** `vitest run src/pages/AdminContributionsPage.test.tsx src/contributions/review` - FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tsc -b`, `eslint src/ --max-warnings 0`, `vitest run` - PASS.
- [ ] **Step 5: Commit** `feat(web): contribution review page`.

### Task 5: Docs and acceptance on the staging stack (owner checklist)

**Files:**
- Modify: `docs/sync/overview.md` and `docs/sync/commands.md` (the contributions round trip in one paragraph), `docs/superpowers/specs/2026-11-12-environment-data-sync/README.md`
  (nothing for decision 9 yet: that is A6)
- Create: `docs/superpowers/reviews/2026-12-06-a5-review-acceptance.md`
- Modify: `docs/superpowers/specs/2026-12-03-auth-and-roles/tracker.md`, `owner-checklist.md`

- [ ] **Step 1: Prepare:** staging up, a contributor account with one pending note and one pending flag (A4).
- [ ] **Step 2: The round trip** (the controller reads each dry-run report before `--apply`): `python -m sync.pull --env it --profile staging` (dry run, read
  the report, then apply), open `/admin/contributions` on the dev side of the staging pair (the clone database), accept the note with an
  edited text, reject the flag with a comment, `python -m sync.promote --env it --profile staging` (dry run, read, apply).
- [ ] **Step 3: Check and record:** the contributor's "My suggestions" shows "Accepted" and "Not accepted" with the comment after the promote
  and not before; the note is the edited text in the dev clone's `description_notes`; after the next pull the decided rows are still
  decided; a withdrawn-after-pull row is greyed out and cannot be decided; logs and `/metrics` carry no note text.
- [ ] **Step 4: Commit** `docs(auth): A5 acceptance on staging`.
