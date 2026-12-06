# A6 Uploads on prod Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **Draft status:** written 2026-12-06 before A4 and A5 landed. Before Task 1, re-read `Backend/app/api/uploads.py`,
> `Backend/app/services/inbox_upload_service.py`, `deploy/prod/memesync-gate.py` (verbs `pull-list`, `pull-tar`, `delete-verified`),
> `sync/pull/bugreports.py`, `sync/files/transport.py` and the A4 contribution modules; fix any name that has moved.

**Goal:** A contributor uploads memes on prod; the files land in a prod inbox, the owner's pull brings them into dev's ingestion inbox, the
prod copy is deleted only after dev confirmed the bytes, and the owner accepts or rejects the upload contributions in the same review queue.

**Architecture:** `POST /api/contributions/uploads` shares validation with `POST /api/uploads` (which stays `DEV_ONLY`) but writes into a new
prod inbox directory outside `BASE_PATH` and records one `contributions` row of kind `upload` per stored file. The gate gets an inbox
directory next to its bug-report directory, with the same three verbs; a new `sync/pull/inbox.py` step modelled on `bugreports.py` fetches,
verifies, publishes and acknowledges.

**Tech Stack:** FastAPI, the gate (`deploy/prod/memesync-gate.py`, stdlib only), `sync/pull`, docker compose, React.

**Spec:** `docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md` (7.3, 7.4, 12, 15). Reverses decision 9 of
`docs/superpowers/specs/2026-11-12-environment-data-sync/README.md` (decisions log).

## Global Constraints

- `POST /api/uploads` stays `DEV_ONLY` and blocked at the edge (`/api/uploads*`); the new route is `POST /api/contributions/uploads`,
  verdict `CONTRIBUTOR`, rate limit scope `contributions`, per-file validation exactly as today (extension, magic bytes, 20 MB, up to 50
  files per request, `validate_image_content`). The per-file answer keeps the shape the Android sync relies on (a result per file with its
  `index`; see `backend_api.md`, "Uploads").
- The prod inbox is `CONTRIBUTIONS_INBOX_PATH` (compose: a named volume `/data/contributions-inbox`, outside `BASE_PATH`, like
  `BUG_REPORTS_PATH`). A stored file is named `<contribution id>.<ext>` (extension from the validated content type); the original file
  name is kept only inside the contribution payload (`{fileName, sha256, size}`, file name cut to 120 characters, control characters
  replaced) and never used as a path.
- A file is refused when its sha256 is already in prod's `images` (any status) or already in the inbox (the `existing_content_hashes`
  rule of the dev service): the contributor sees "already on the site" and no row is created. Daily cap `contributions.daily_cap`
  counts uploaded files too.
- **Nothing is deleted from prod until dev confirmed the sha256** (`delete-verified` pairs, as for bug reports). Pulled bytes are
  untrusted: the pull moves and hashes them and never opens, decodes or previews them (as `bugreports.py`).
- Pulled files go to dev's ingestion inbox (`PATH_INGESTION_SOURCE`) under the name `contrib-<first 8 hex of the id>-<sha256 first 12>.<ext>`;
  under `--profile staging` the target is `sync.pull.contribution_inbox.dev_dir` only (never the shell's `PATH_INGESTION_SOURCE`, which is
  the live library's inbox), and the tool refuses when that path is the live one. The live inbox is only touched by a real pull.
- Review: upload contributions appear in `/admin/contributions` (kind `upload`) with file name, size, sha256 and the note "the file is in the
  ingestion inbox"; the owner can only mark accepted or rejected (no automatic link to the image it became, spec 7.3).
- Privacy: file names and sha256 never appear in a log line or a metric label; metrics `contribution_uploads_total{outcome}` with the fixed
  set `stored|duplicate|invalid|too_large|capped`.
- Decision 9 is marked superseded in the sync README decisions log; `docs/sync/pull.md`, `deploy/prod/README.md` (the inbox volume, the
  gate section, the disk to watch) and `docs/observability.md` are updated.
- Run before each commit: `cd Backend && pytest`; `pytest tests/sync/ tests/docs/ tests/staging/`; the whole `tests/integration/` root;
  `pytest tests/docker/` after compose or image changes. Web: `tsc -b`, `eslint src/ --max-warnings 0`, `vitest run`.

## Review Focus

1. Two uploads of the same picture at once (two tabs, or one batch with the same file twice): one file stored, the other reported
   "already on the site"; no half-written file in the inbox. Pinned in Task 1 (`_write_all` already writes atomically; keep it so).
2. The pull is killed between publishing a file on dev and the acknowledgement: the next pull does not publish it twice (ledger by sha256 and
   name) and acknowledges it; the prod copy is deleted only after the second verification. Pinned in Task 3.
3. A file changes on prod after it was listed (the gate's `delete-verified` hashes again): it is kept, not deleted, and pulled again. Pinned
   in Task 2 (gate unit) and Task 3.
4. The prod inbox fills the disk (a contributor uploads for hours): per-user daily cap, per-request caps, and the gate's `free_floor_pct`
   refusal stop it before the volume is full; the upload answers 507 `inbox_full` and the metric counts `capped`. Pinned in Task 1.
5. The prod inbox listing contains a name that is not `<uuid>.<ext>` (a hostile or stray file): the gate reports it as an anomaly and the pull
   never fetches it. Pinned in Task 2.

---

### Task 1: Prod upload route and inbox

**Files:**
- Modify: `Backend/app/api/uploads.py` (extract the validation into functions both routers use), `Backend/app/services/inbox_upload_service.py`
  (`InboxUploadService(repo, inbox_dir=None)`: a target directory parameter; default behaviour unchanged), `deploy/prod/compose.yaml` and
  `deploy/staging/compose.staging.yaml` (volume, `CONTRIBUTIONS_INBOX_PATH`), `deploy/prod/env/*.prod.env.example`,
  `Backend/app/stage_policy.py` (one line), `backend_api.md`, `tests/sync/test_prod_compose.py`, `tests/sync/test_prod_caddy_container.py`
  (`/api/uploads` still 404, `/api/contributions/uploads` passes with the same body limit)
- Create: `Backend/app/api/contribution_uploads.py` (or extend `contributions.py`), `shared/schemas/contribution-uploads.schema.json` if the existing
  upload response schema cannot be reused; regenerate types
- Test: `Backend/tests/test_contribution_uploads.py`

**Interfaces:**
- `POST /api/contributions/uploads` (multipart `files`) -> the existing upload response shape (`results[]` with `index`, `status`
  `stored|duplicate|invalid|too_large`, `contributionId` on stored ones). 507 `inbox_full` when `prepare_inbox` reports no space; 429
  `daily_cap`. Each stored file records one `contributions` row (`kind="upload"`, `image_id` null, payload as in Global Constraints,
  `payload_sha256` per A4's definition) in the request's transaction.
- `ContributionService.record_upload(stored: StoredFile, original_name: str) -> ContributionRow` (uses the daily cap rule of A4).

- [ ] **Step 1: Failing tests:** stored file lands in the configured directory under `<id>.<ext>` and a row exists; duplicate of a prod image and
  duplicate inside the inbox; invalid magic bytes; oversize; cap; role matrix (anonymous 401, user 404, contributor served); the old route
  still `DEV_ONLY` (404 on prod); Review Focus 1 and 4; no file name or hash in logs or metrics.
- [ ] **Step 2: Run** `cd Backend && pytest tests/test_contribution_uploads.py tests/test_route_roles.py -v` - FAIL.
- [ ] **Step 3: Implement**; compose volume mounted read-write for the backend only.
- [ ] **Step 4: Run** `cd Backend && pytest`, `pytest tests/sync/ -v`, `pytest tests/docker/ -v` - PASS.
- [ ] **Step 5: Commit** `feat(contributions): uploads on prod into a prod inbox`.

### Task 2: Gate: inbox directory and verbs

**Files:**
- Modify: `deploy/prod/memesync-gate.py` (config keys `inbox_dir`, `inbox_max_file_mb` default 20, `inbox_max_total_mb` default 200; the three
  verbs take an optional first argument `inbox` that selects the directory, its name rule `INBOX_NAME_RE = [0-9a-f-]{36}\.[a-z0-9]{1,8}` and caps; the
  default stays the bug-report directory), `deploy/prod/gate.conf.example`, `deploy/prod/host/` provisioning (directory, mode and group like
  the bug-report directory; the backend uid writes, `memesync` deletes), `sync/files/transport.py` (the three client methods gain an
  optional `target: str = "bug"`)
- Test: the gate's existing unit tests (find them with `grep -rl memesync-gate tests/`), new cases there; `tests/sync/test_prod_provisioning*.py`
  for the directory check

**Interfaces:**
- `pull-list inbox`, `pull-tar inbox`, `delete-verified inbox` behave as the bug-report verbs with the inbox directory, name rule and caps.
  `handshake` reports the inbox directory's ownership and mode like the bug-report one.
- `Transport.pull_list(target="bug")`, `pull_tar(names, target="bug")`, `delete_verified(pairs, target="bug")`.

- [ ] **Step 1: Failing tests:** list only names matching the rule and older than `pull_min_age_s`; a stray name is an `anomaly:bad_name`
  (Review Focus 5); too big and not regular files are anomalies; `pull-tar` caps; `delete-verified` deletes on a matching hash, keeps on
  mismatch and on a file changed while hashing (Review Focus 3), treats a missing file as done; the bug-report behaviour is unchanged
  (the existing tests pass untouched).
- [ ] **Step 2: Run** the gate tests - FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest tests/sync/ -v` (and the gate test files named above) - PASS.
- [ ] **Step 5: Commit** `feat(sync): gate verbs for the contribution inbox`.

### Task 3: Pull step `inbox`

**Files:**
- Create: `sync/pull/inbox.py` (modelled on `sync/pull/bugreports.py`; reuse its helpers rather than copying: extract the shared parts into
  `sync/pull/_filestep.py` if the diff stays small)
- Modify: `sync/pull/cli.py` and `plan.py` (the step in the plan and the report, `--no-inbox` to skip), `deploy/staging/sync.it.yaml`
  (`pull.contribution_inbox.dev_dir`), `config` keys under `sync.pull.contribution_inbox.*` (allowed extensions, max_file_mb 20, max_files,
  max_total_mb, dev_dir), `docs/sync/pull.md`, `docs/sync/commands.md`
- Test: `tests/sync/test_pull_inbox.py`, `tests/integration/sync/test_pull_inbox.py` (with the gate test double of the bug-report tests)

**Interfaces:**
- `plan_inbox(settings, transport) -> InboxPlan` (listing with sha256, anomalies); `apply_inbox(plan, transport, dev_dir, ledger) ->
  InboxResult` (`fetched`, `published`, `acknowledged`, `refused` counts, all bounded numbers). Ledger `inbox_ledger.json` in the pull state
  directory: `{name: sha256}`. The dry run lists counts and sizes, never file names.
- Order per file: fetch in a tar, check member name and sha256 against the listing, write to a temp name in `dev_dir`, fsync, rename to the
  dev name, update the ledger, and only then `delete_verified` the pairs. Refuses (precondition error) when `dev_dir` equals the live
  `PATH_INGESTION_SOURCE` while `--profile staging` is on.

- [ ] **Step 1: Failing tests:** happy path (two files fetched, published under the dev name, acknowledged, ledger written); killed after
  publishing and before the acknowledgement (rerun publishes nothing twice and acknowledges) (Review Focus 2); a listing sha that differs
  from the fetched bytes is refused and not deleted; a file that changes between list and delete is kept (Review Focus 3); caps; the staging
  guard; the dry run writes no file and prints no name; content is never opened (assert no `open(..., "rb")` read of the member body beyond hashing, as
  the bug-report test does).
- [ ] **Step 2: Run** `pytest tests/sync/test_pull_inbox.py -v` and the integration file - FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest tests/sync/ tests/staging/ -v` and the whole `tests/integration/` root - PASS.
- [ ] **Step 5: Commit** `feat(sync): pull the contribution inbox into the ingestion inbox`.

### Task 4: Review queue for uploads, decision 9, docs

**Files:**
- Modify: `Backend/app/services/contribution_review_service.py` and `Backend/app/api/admin_contributions.py` (kind `upload`: `decide` records the decision
  only, no apply step), `src/contributions/review/ReviewRow.tsx` (upload row), `docs/superpowers/specs/2026-11-12-environment-data-sync/README.md`
  (decision 9 superseded, with the date and a link to this plan), `deploy/prod/README.md`, `docs/observability.md`, `docs/batches/use-cases/ingestion.md`
  ("Phone and web uploads": contributor uploads from prod arrive through the pull)
- Test: `Backend/tests/test_contribution_review.py` (extend), `src/pages/AdminContributionsPage.test.tsx` (extend)

- [ ] **Step 1: Failing tests:** an upload contribution lists with file name, size, sha256 and the inbox note; accept and reject write a decision
  and apply nothing; a contributor's "My suggestions" shows the upload row with the file name and the state.
- [ ] **Step 2: Run** the two test files - FAIL.
- [ ] **Step 3: Implement** and update the docs.
- [ ] **Step 4: Run** `cd Backend && pytest`, `tsc -b`, `eslint src/ --max-warnings 0`, `vitest run`, `pytest tests/docs/ -v` - PASS.
- [ ] **Step 5: Commit** `feat(contributions): review of upload contributions; decision 9 superseded`.

### Task 5: Web upload page for contributors

**Files:**
- Modify: `src/pages/UploadPage.tsx` (on a prod build post to `/api/contributions/uploads`, show the contributor wording: "Your upload goes to
  the owner for review"), `src/features/visibility.ts` (feature `upload` is shown on prod for contributors: add it to `SHOWN_ON_PROD`, its
  capability `uploads` now comes true per caller from the verdict of `POST /api/contributions/uploads`; change the `_FEATURE_ROUTES` entry
  in `Backend/app/api/diagnostics.py` for prod to that route while dev keeps `/api/uploads`), `src/api/http/HttpMemesApi.ts`
- Test: `src/pages/UploadPage.test.tsx` (new or extended), `src/features/visibility.test.ts`, `Backend/tests/test_capabilities.py`

- [ ] **Step 1: Failing tests:** `uploads` is true for contributor and admin and false for user and anonymous on prod; the page posts to the
  right path by stage; per-file results (stored, already on the site, invalid) are shown with fixed texts.
- [ ] **Step 2: Run** `vitest run src/pages src/features` and `cd Backend && pytest tests/test_capabilities.py -v` - FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tsc -b`, `eslint src/ --max-warnings 0`, `vitest run`, `cd Backend && pytest` - PASS.
- [ ] **Step 5: Commit** `feat(web): contributors upload on prod`.

### Task 6: Acceptance on the staging stack (owner checklist)

**Files:**
- Create: `docs/superpowers/reviews/2026-12-06-a6-uploads-acceptance.md`
- Modify: `docs/superpowers/specs/2026-12-03-auth-and-roles/tracker.md`, `owner-checklist.md`

- [ ] **Step 1: Rebuild staging** (compose volume, gate config, provisioning); contributor account from A2.
- [ ] **Step 2: Check and record:** the contributor uploads two JPEGs and one text file renamed `.jpg` (refused) on `/upload`; the same picture again
  ("already on the site"); the files exist in the staging inbox volume under `<id>.<ext>`; `python -m sync.pull --env it --profile staging` dry
  run (read the report: counts, no names), then apply: the files appear in the dev clone's ingestion inbox folder with the `contrib-` names, the prod
  copies are gone, a second pull finds nothing; the upload contributions appear in `/admin/contributions` and accepting one shows "Accepted" to
  the contributor after the promote; stop the pull halfway (kill) and rerun: no duplicate; logs and `/metrics` contain no file names.
- [ ] **Step 3: Commit** `docs(auth): A6 acceptance on staging`.
