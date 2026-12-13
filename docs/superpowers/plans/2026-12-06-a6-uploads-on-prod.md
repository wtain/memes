# A6 Uploads on prod Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **Draft status:** written 2026-12-06 before A4 and A5 landed. Before Task 1, re-read `Backend/app/api/uploads.py`,
> `Backend/app/services/inbox_upload_service.py`, `deploy/prod/memesync-gate.py` (verbs `pull-list`, `pull-tar`, `delete-verified`),
> `sync/pull/bugreports.py`, `sync/files/transport.py` and the A4 contribution modules; fix any name that has moved.
> **Revalidated 2026-12-07 after A5** (head `43e13e39`): see "Revalidation" below; its rulings supersede the task text where they differ.

## Revalidation (2026-12-07, after A5)

Checked against head `43e13e39` (A1-A5 merged). Read-only; no code changed. Where a task text must change, the replacement is stated
here and "supersedes Task N". The rulings below win over the Global Constraints, the Review Focus and the tasks.

### (a) Names, signatures and conventions

| # | What the plan names | Verified current form | Correction |
|---|---|---|---|
| 1 | `contributions` row of kind `upload`, `image_id` null | `Storage/models.py:1350-1376`: `kind IN ('note','flag','upload')` (`ck_contributions_kind`, 1373), `kind = 'upload' OR image_id IS NOT NULL` (`ck_contributions_image_for_kind`, 1375); the two pending unique indexes are note/flag only (1369-1372). Migration `e4b9c2d7a135` already ships it | No migration in A6 (see D5: no unique index either). `image_id` null is valid as planned |
| 2 | Payload `{fileName, sha256, size}`, `payload_sha256` "per A4" | `Backend/app/contributions/constants.py:35-44`: canonical JSON hash; docstring line 41 "Payload values are strings only"; review SQL gate `_flat_object` (`contribution_review_repository.py:69-76`) passes only a flat object of string values; schema `contribution.schema.json` `payload.additionalProperties: {type: string}` | See D2: `size` is a decimal **string** |
| 3 | `ContributionService.record_upload(stored, original_name)` | `contribution_service.py:78-111`: `ContributionService(repo, images_repo)`; `_store` -> `repo.get_pending(user, image_id, kind)` + `repo.submit` (supersedes the pending row of the same user/image/kind, `contribution_repository.py:49-72`) | Supersedes Task 1 Interfaces: new `ContributionRepository.insert_upload(user_id, payload, sha, now) -> Contribution` (plain insert, never supersedes) and `ContributionService.record_upload(caller, now, payload) -> Contribution`; never through `_store`/`submit` (D3) |
| 4 | Daily cap "counts uploaded files too" | `contribution_service.py:93-96` `_check_cap`; `contribution_repository.py:32-36` `count_since` counts every kind; `constants.py:25-27` `daily_cap()` docstring says "notes and flags together"; `environments/settings.yaml:410-412` | D9 |
| 5 | Upload answer `results[]` with `status stored\|duplicate\|invalid\|too_large`, `contributionId` | `Backend/app/api/uploads.py:69-91` `UploadResponse{uploaded[UploadedFile{index, original_filename, saved_as, size_bytes, content_type, status accepted\|duplicate}], failed[FailedFile{index, original_filename, reason}], total_accepted, total_failed}`; shared schemas `uploadresponse.schema.json`, `uploadedfile.schema.json`; Android `ResponseMapper.kt:48-69` maps by `index` and `accepted`/`duplicate` | Supersedes Task 1 Interfaces (D1) |
| 6 | "extract the validation into functions both routers use" in `uploads.py` | `uploads.py` is a dev-only router module: `stage_policy.py:205-208` `DEV_ONLY_ROUTER_MODULES` contains `uploads`; `main.py:47-57` imports it only `if not is_prod()` | Shared validation moves to a non-router module (D6) |
| 7 | `InboxUploadService(repo, inbox_dir=None)` | `inbox_upload_service.py:370-391` `InboxUploadService(repo)`, `store(candidates)`; the inbox comes from `_resolve_inbox()` (157-175, `PATH_INGESTION_SOURCE`, absolute, exists, not BASE_PATH) via `prepare_inbox(total_bytes)` (178-202, creates `<inbox>/.uploading`, 1 GiB `MIN_FREE_BYTES` floor, line 35); duplicate rule = `repo.existing_content_hashes` (`image_repository.py:224-231`, any status) + `_InboxIndex` content scan (218-252); per-process lock only (44-45) | Keep the parameter idea: `InboxUploadService(repo, inbox_resolver=_resolve_inbox)`; prod passes a resolver of `CONTRIBUTIONS_INBOX_PATH` with the same three checks. See D5 for the cross-process race |
| 8 | Rate limit scope `contributions` | `abuse.py:85-90` scope `contributions` (`abuse.contributions_per_min`, 30); `contributions.py:58-63` `_rate_limit` re-adds `NO_STORE`; the dev route `/api/uploads` uses `rate_limit.upload_limiter` (`uploads.py:109`) | Reuse `_rate_limit`; update the `settings.yaml:127` comment and the `docs/observability.md` `rate_limited_total` row ("the four contribution POSTs") |
| 9 | `Backend/app/api/contribution_uploads.py` (or extend `contributions.py`) | `contributions.py:37` `make_router(prefix="/contributions")`, `_writable` (52-55, dev answers 409 `contributions_are_made_on_prod` before validation), `NO_STORE`, `STATUS_BY_CODE` (40-41); `error_handlers.py:10-11` `/api/contributions` is in `PRIVATE_PREFIXES` and `NO_STORE_PREFIXES` | Extend `contributions.py` (`@router.post("/uploads", ...)` with `_writable` and `_rate_limit`); one `ROUTE_POLICY` line `("POST", "/api/contributions/uploads"): CONTRIBUTOR` |
| 10 | Route counts | `Backend/tests/test_stage_policy.py:81-87` `test_verdict_counts_are_11_anon_19_user_5_contributor_8_admin_and_76_dev_only_of_119` | Becomes 6 CONTRIBUTOR of 120 (rename the test); `docs/security/admin-permissions-todo.md:15-16` "44 of 120 served ... 6 CONTRIBUTOR" |
| 11 | Metric `contribution_uploads_total{outcome}` | `Backend/app/observability/metrics.py:28-30, 115, 183-190`: `contributions_total{kind, outcome}` with `upload` already in `CONTRIBUTION_KINDS`, outcomes `created\|superseded\|withdrawn\|refused` | Supersedes Global Constraints "Privacy": no new family (D21) |
| 12 | Edge `/api/contributions/uploads` "passes with the same body limit" | `deploy/prod/edge/snippets.caddy:63` `@unmounted` has `/api/uploads*`; `:86-91` bug reports 11MB; `:93-98` every other `/api/*` is `max_size 64KB` | A multipart upload would be refused 413 at the edge (D7) |
| 13 | Compose "named volume `/data/contributions-inbox` like `BUG_REPORTS_PATH`" | `deploy/prod/compose.yaml:98, 110`: `BUG_REPORTS_PATH` is a **bind mount** `${BUG_REPORTS_DIR:?}:/data/bug-reports` of the host directory `/srv/memes/<env>/bug-reports` (the gate reads that host path, `memesync-gate.py:350`); `setup-host.sh:119` `mk 2775 "$BACKEND_UID" "$GROUP"` | A bind mount, not a named volume (D22) |
| 14 | Gate: `INBOX_NAME_RE`, anomaly `anomaly:bad_name`, "handshake reports the inbox directory" | `memesync-gate.py:89` `BUG_NAME_RE`; `_bug_candidates` (958-980) emits `anomaly:name` (972-973), `anomaly:hidden`, `anomaly:nlink`, `anomaly:too_big`, `anomaly:unreadable` (990); arg parser `memesync-gate.py:1197` accepts only per-verb flags; `GATE_VERSION = "1"` (40); `VERBS` (1145-1159); handshake reports no bug-report directory (515-540) | Review Focus 5 code is `anomaly:name`; D11, D12 |
| 15 | Gate tests, provisioning tests | `tests/sync/test_gate.py`, `tests/sync/test_gate_hostile.py`, `tests/sync/gate_helpers.py`; `tests/sync/test_prod_host.py` (no `test_prod_provisioning*.py`); `tests/staging/host_container_checks.sh:39` checks the bug-reports owner and mode | Supersedes Task 2 Test |
| 16 | `Transport.pull_list(target="bug")` etc. | `sync/files/transport.py:174-185` `pull_list()`, `pull_tar(names, dest)`, `delete_verified(pairs)`; `GATE_VERBS` (35-37); `LocalTransport` (352, runs the real gate locally: the integration double) | `pull_list(target="bug")`, `pull_tar(names, dest, target="bug")`, `delete_verified(pairs, target="bug")`; `target="inbox"` appends ` inbox` to the verb line; `GATE_VERBS` unchanged |
| 17 | `plan_inbox`/`apply_inbox`, `--no-inbox`, `inbox_ledger.json` | `sync/pull/bugreports.py`: `make_plan`, `plan_report` (dry run lists the uuid part of names, 213-226), `run(settings, transport, state_dir, run_id)` (412-449); `sync/pull/cli.py:74` `--skip-files`, 366-425 stage 1 (tables) then stage 2 (files); `sync/run/cli.py:121, 170, 196, 261` pass `--skip-files`; `sync/pull/state.py:22-26` `BUG_LEDGER_FILE`, `STATE_FIELDS`, `BUG_FIELDS` | Same shape as `bugreports.py` (`make_plan`, `plan_report`, `run`); no `--no-inbox` (D16); ledger file `contribution_inbox_ledger.json` in the pull state directory |
| 18 | `sync.pull.contribution_inbox.*` | `environments/settings.yaml:357-361` `sync.pull.bug_reports.{allowed_extensions,max_file_mb,max_files,max_total_mb}`; `sync/config.py:197-199` `PROFILE_KEYS` includes `pull.bug_reports.dev_dir`; `deploy/staging/sync.it.yaml:21-24` sets it | D15 |
| 19 | Review side "kind `upload`: `decide` records the decision only" | `contribution_review_repository.py:20` `REVIEW_KINDS = ("note", "flag")`, `:113` `where(c.kind.in_(REVIEW_KINDS))` (also `contributors()`, 156); `ReviewRow.image_id: uuid.UUID` (30); `contribution_review_service.py:66-85` `check_payload` answers `invalid` for any other kind; `_prepare_accept` (173-197) uses `str(row.image_id)`; `admin_contributions.py:50` builds `imageUrl=f"/api/images/{row.image_id}"`, `:61` `kind: Literal["note", "flag"]`; `contribution-review-item.schema.json` `kind` enum note/flag, `imageId`/`imageUrl` non-null strings | D18 |
| 20 | Web review `src/contributions/review/ReviewRow.tsx` | `ReviewRow.tsx:72-77` always renders the image link and "Note"/"Flag"; `useReviewQueue.ts:7` `Filters.kind: "" \| "note" \| "flag"`; `AdminContributionsPage.tsx:23-25` kind select | D18 |
| 21 | Prod "My suggestions" upload row | `MySuggestionsPage.tsx:24-28` renders `Flag: undefined` for an upload, `:72` labels it "Flag", `:84-89` offers Withdraw | D19 |
| 22 | Capability `uploads` | `diagnostics.py:118-130` `_FEATURE_ROUTES["uploads"] = (("POST", "/api/uploads"),)`; `_feature_served` is always true on dev (134-136); web `features/visibility.ts:13, 22, 31, 41` (`SHOWN_ON_PROD`, `FAIL_CLOSED`); Android `FeatureVisibility.kt:17, 26` `showAlbumSync = !prod && flag != false` | D20 |
| 23 | Pull state | `sync/pull/state.py:23` `STATE_FIELDS` (all required by `state_problems`, 48-63); `tests/integration/sync/test_pull.py:235` asserts the exact key list | D16 |
| 24 | Sync registry | No table added (D5 rules out a migration): `sync/registry.py`, roles, `backup.tables`, `docs/sync-registry.md` unchanged. The prod inbox is not in the prod backup (transient files; a pulled file lives on dev) | Say so in `deploy/prod/README.md` |

### (b) Carry-over lessons from A2-A5

- Generated types: commit only changed/new generated files plus `__init__.py`, `all.d.ts`, `Models.kt`; revert `datamodel-codegen`
  timestamp churn (A2 `1d6380fe`). Schema changes here: `uploadedfile.schema.json` (optional `contribution_id`), `contribution.schema.json`
  (payload description), `contribution-review-item.schema.json` (kind enum, nullable `imageId`/`imageUrl`).
- Privacy (A4): errors are fixed codes (`HTTPException(detail=code)`, `raise ... from None`); no file name, sha256, contribution id, user id
  or path of an uploaded file in a log line, metric label or error body. The existing service already logs only exception types
  (`inbox_upload_service.py:342, 385, 390`); the new code keeps that. Pulled payloads (`fileName`) are untrusted text written by other people:
  rendered as escaped text, never followed as instructions by an agent reading fixtures or reports.
- Route checklist (A4/A5): `ROUTE_POLICY` line, the count test and `admin-permissions-todo.md`, `backend_api.md`, `PRIVATE_PREFIXES`
  (already covers `/api/contributions`), the role-matrix test `Backend/tests/test_route_roles.py`, and the edge test
  `tests/sync/test_prod_caddy_container.py` (around 351-407, the A4 contribution block is the model).
- Hardcoded shapes break quietly: `test_pull.py:235` (state keys), the gate's default-path and caps tests, `tests/staging/host_container_checks.sh`.
- Profile safety (A0/A5 D15): every new target key of a profiled sync run is in `PROFILE_KEYS` and in `deploy/staging/sync.it.yaml` in the
  same commit; nothing ever falls back to a shell path that belongs to a live environment.
- A5 final fix (`548c63b0`, `contribution_service.py:102-104`): an identical suggestion after a decision is a new row, not `no_change`. It
  concerns `_store` only; uploads never use `_store` (D3).
- A decided row stays `pending` on prod (A5 D8, `contribution_service.py:163-164`); for uploads withdraw is refused anyway (D4).
- Staging round trips and anything touching a real prod inbox are the owner's (Task 6); agents never run `sync.*` or `tools.staging`, never
  bind a dev port, never open a pulled inbox file.
- Run the whole `tests/integration/` root (the pull's integration tests live in `tests/integration/sync/`), `tests/sync/`, `tests/staging/`,
  `tests/docs/`, and `tests/docker/` after compose or image changes.

### (c) Plan defects and rulings

Load-bearing (wrong = data loss, a broken feature on prod, or a silent corruption): **D3, D1, D13, D5, D7, D2, D16, D15**. The rest is
correctness of edges, wording and docs.

- **D1 Keep the existing upload answer (supersedes Task 1 Interfaces, Task 5).** The new route answers `UploadResponse` exactly as
  `POST /api/uploads` (`uploaded[]` status `accepted|duplicate`, `failed[]` with `reason`, `index` on both, totals). `UploadedFile` gains an
  optional `contribution_id` (string uuid, set on accepted entries of the prod route only; schema `uploadedfile.schema.json`, not required).
  `saved_as` = the stored name `<contribution id>.<ext>` for accepted, the sanitised original name for duplicates (as today). A per-file
  `failed[]` entry is only for a **permanent** problem of that file (type, extension, size, magic bytes, content); every transient or
  per-caller refusal (daily cap, rate limit, inbox full, inbox or duplicate check unavailable, body too large) is a request-level status
  with a fixed code. Cost if wrong: Android's tracker marks every `failed[]` entry rejected for good (`ResponseMapper.kt:62-67`,
  `markRejected`), so a capped file would never be retried; a renamed shape breaks the A7b client outright.
- **D2 Payload values are strings (supersedes Global Constraints "prod inbox").** Payload `{"fileName": str, "sha256": str, "size": str}`:
  `fileName` = `sanitize_filename(original, ext)` (`inbox_upload_service.py:105-124`) cut to 120 characters keeping the extension;
  `sha256` lowercase hex; `size` the byte count as a decimal string (`"204800"`). `payload_sha256` from `constants.payload_sha256`, unchanged.
  Cost if wrong: an integer `size` makes every upload row `payloadProblem: invalid` on dev (`_flat_object`), breaks the generated
  `dict[str, str]` payload type, and voids the constants docstring's "recomputing gives the same hash" guarantee.
- **D3 Uploads never go through `_store`/`submit`.** `get_pending(user, None, "upload")` compiles to `image_id IS NULL`, and `submit`
  supersedes the user's pending row of that kind: each upload would mark the previous one `superseded`, which A5 then refuses to decide
  (`not_pending`). Ruling: `ContributionRepository.insert_upload(...)` adds one `pending` row with a fresh id (no lookup, no savepoint loop);
  `ContributionService.record_upload` checks the cap (D9) and records the metric. Cost if wrong: all but the last upload of a person become
  undecidable and show "Replaced by a newer suggestion".
- **D4 Uploads cannot be withdrawn.** The file is in the prod inbox and the pull takes it whatever the row says. Ruling: `withdraw` of a row
  of kind `upload` -> 409 `not_withdrawable` (new code in `STATUS_BY_CODE` and the web `messageFor`); the web hides Withdraw for uploads.
  Cost if wrong: a contributor believes a file was retracted that still reaches the ingestion inbox.
- **D5 Duplicates across workers and after the pull (supersedes Review Focus 1's "pinned by `_write_all`").** Prod runs two gunicorn
  workers (`deploy/prod/compose.yaml:76-84`); `_publish_lock`/`_recent_published` are per process and stored names are distinct
  (`<id>.<ext>`), so two workers can both store the same picture. And once a pull deleted the prod copy, `_InboxIndex` no longer sees it and
  prod `images` does not hold it until a promote: a re-upload would be stored again, and dev's `ingest_hash_dedup` would record a popularity
  absorption for the dropped copy. Ruling, in the request transaction: take `pg_advisory_xact_lock` on a key derived from each digest
  (`hashtextextended('contribution-upload:' || sha, 0)`), **in sorted digest order** (no deadlock between two multi-file requests); then
  a file is a duplicate when its sha256 is in `images.content_hash` (any status), or in any `contributions` row of kind `upload`
  (`payload->>'sha256'`, any user, any status), or in the inbox (`_InboxIndex`); else publish `<id>.<ext>` and insert the row. No unique
  index, so no migration. A failed commit after the publish leaves an orphan file; the pull takes it without a row (harmless; never require
  a row for a file). Cost if wrong: duplicate files and inflated popularity, the exact problem B1 closed for the phone sync.
- **D6 Where the code lives (supersedes Task 1 Files).** Move `ALLOWED_MIME_TYPES`, `ALLOWED_EXTENSIONS`, `MAX_FILE_SIZE`, `MAX_FILES`,
  `_MAGIC_SIGNATURES`/`has_valid_image_magic`, `read_bounded` and the per-file checking loop (as `check_files(files) -> (candidates,
  failed)`) to `Backend/app/services/upload_validation.py`; `uploads.py` imports it (behaviour unchanged, `test_uploads_endpoints.py` passes
  untouched). The prod route lives in `contributions.py` and never imports `Backend.app.api.uploads`. `inbox_upload_service.py` (PIL,
  `batch.utils.file_hash`) is importable on prod: `pillow==12.0.0` is in `Backend/requirements-backend.txt:38` and the image copies
  `batch/utils/file_hash.py` (`Dockerfile.backend`, `.dockerignore:46`); no image change. Cost if wrong: prod imports a dev-only router
  module, defeating `DEV_ONLY_ROUTER_MODULES`.
- **D7 Body size: edge and backend (supersedes Task 1 Files "same body limit").** `/api/*` is capped at 64KB at the edge, so every upload
  would be 413. Memory: the backend has `mem_limit: 768m` and a 256m `/tmp` tmpfs (`compose.yaml:114-116`; multipart parts spill there and
  tmpfs counts against the memory cgroup), and the handler holds every candidate in RAM until `store` (`uploads.py:116-153`). Ruling:
  `handle /api/contributions/uploads` before `handle /api/*` in `snippets.caddy` with `request_body max_size 45MB`; backend
  `BodyLimitMiddleware` on that path (`main.py:208-211` pattern) with `contributions.upload_max_body_mb` (0 = off in `settings.yaml`, 45 in
  `settings.prod.yaml`); per-request `contributions.upload_max_files` (50 in `settings.yaml`, 10 in `settings.prod.yaml`; more -> 422
  `too_many_files`). Files stay up to 20 MB each. Android (A7b) batches by bytes under the limit; document both numbers in
  `backend_api.md`. Measure peak memory in the Task 6 staging check (two concurrent 45MB requests). Cost if wrong: the feature does not
  work on prod at all (64KB), or a few concurrent uploads OOM-kill the reader backend.
- **D8 Request-level codes of the new route.** 409 `contributions_are_made_on_prod` (dev, from `_writable`), 413 `too_large` (body
  middleware), 422 `too_many_files`, 429 `daily_cap` (or the abuse limiter's 429 with Retry-After), 503 `inbox_unavailable` (path unset,
  missing, unwritable, too many entries), 503 `duplicate_check_unavailable`, 507 `inbox_full` (D10), 500 `inbox_write_failed`; all
  `no-store`. The backend starts with `CONTRIBUTIONS_INBOX_PATH` unset (the route answers 503). Per-file `failed[].reason` keeps today's
  fixed texts. Cost if wrong: free-text `str(error)` details (`uploads.py:153-159`) reach clients of a prod route.
- **D9 Daily cap for uploads.** `count_since` counts every kind; one album sync of 200 files would block a person's notes and flags for the
  day. Ruling: new `contributions.upload_daily_cap` (default 200) counts `kind = 'upload'` rows; `daily_cap` counts notes and flags only
  (`count_since` gains a kinds filter; its docstring and `constants.daily_cap()` stay true). A request whose would-be-stored files (valid,
  not duplicate) exceed the remaining allowance is refused whole with 429 `daily_cap`, before any write (D1). **Owner question** (low
  stakes): confirm two caps instead of one shared cap. Cost if wrong: either contributors locked out of notes, or a cap the plan promised
  not enforced.
- **D10 What stops a full prod disk (supersedes Review Focus 4).** The gate is not in the upload path; its `free_floor_pct` guards only
  `handshake`/`receive`. Guards: the per-user cap (D9), per-request caps (D7), the existing 1 GiB `MIN_FREE_BYTES` (-> 507), and new inbox
  caps `contributions.upload_inbox_max_files` / `upload_inbox_max_total_mb` (prod 2000 / 2048; checked like `bug_report_dir_has_room`,
  `image_store.py:92-100`; -> 507 `inbox_full`, metric outcome `refused`), plus an optional XFS quota target `contributions-inbox` in
  `setup-host.sh` (195-206). Cost if wrong: a contributor uploading for hours fills the volume that serves the images.
- **D11 The staging directory inside the prod inbox.** `prepare_inbox` creates `<inbox>/.uploading` (`inbox_upload_service.py:181-186`);
  the gate would report it as `anomaly:hidden` on every pull. Ruling: in the inbox directory only, the gate skips an entry named exactly
  `.uploading` that is a directory (neither listed nor an anomaly); any other hidden entry stays an anomaly. Cost if wrong: a permanent
  "attention" check that trains the owner to ignore anomalies.
- **D12 Gate verbs (supersedes Task 2 Interfaces).** `pull-list inbox`, `pull-tar inbox`, `delete-verified inbox`: the optional `inbox`
  argument is added to the per-verb flag map (`memesync-gate.py:1197`); `INBOX_NAME_RE` = a lowercase canonical uuid (8-4-4-4-12 hex)
  + `.` + one of the eight upload extensions (`jpg jpeg png gif webp bmp tif tiff`), used with fullmatch; config keys `contributions_inbox_dir` (default
  `/srv/memes/<env>/contributions-inbox`), `inbox_max_file_mb` (20), `inbox_max_total_mb` (200) in `DEFAULTS` and `gate.conf.example`;
  candidates reuse `_bug_candidates` parameterised by directory, regex and cap. Handshake is unchanged except `GATE_VERSION = "2"`; the
  client's inbox step runs only when the handshake version is >= 2, else it is `skipped` with check `contribution_inbox_gate_old`
  (attention). Cost if wrong: a dev client against a not-yet-updated VPS gate fails every pull (`bad_args` -> partial -> exit 1).
- **D13 The resume rule of bug reports does not fit an inbox.** `bugreports.run` deletes on prod only when the dev file still exists with
  the listed sha (review finding L4, `sync/pull/bugreports.py:421-428`). Inbox files are meant to leave: `ingest_hash_dedup` moves them out.
  A pull killed between publish and delete, then an ingestion, then the next pull would fetch the file again (second copy, popularity
  absorption, or worse after a WebP conversion changed `content_hash`). Ruling: in `contribution_inbox_ledger.json` (`{name: sha256}`,
  written atomically after fsync and publish), a ledger entry alone authorises `delete-verified inbox`; a listed file whose sha256 is in the
  ledger under any name is never fetched again; an entry is dropped once the gate answered `deleted` or `missing` for it. Cost if wrong:
  duplicate ingestion of contributor files (with L4 kept), or a file deleted on prod that dev never received (if the ledger were written
  before the fsynced publish).
- **D14 Temp files outside the inbox's top level.** `select_inbox_files` (`batch/ingest_hash_dedup.py:84-94`) takes every non-directory
  entry, hidden ones included; the bug-report step writes `.bugpull-*.tmp` next to its targets (`bugreports.py:297`). Ruling: the inbox step
  streams into `<dev_dir>/.contribpull/` (a directory: skipped by ingestion; same filesystem, so the no-clobber `os.link` publish works) and
  publishes into `<dev_dir>`; the tar temp stays in the pull state directory. Cost if wrong: a concurrent `ingest_hash_dedup` claims a
  half-written file.
- **D15 Dev target and the staging guard (supersedes Global Constraints "Pulled files go to" and Task 3).** Without a profile: tracked
  `sync.pull.contribution_inbox.dev_dir`, else the shell's `PATH_INGESTION_SOURCE`, else `PreconditionError` (never a guess); refused when it
  is BASE_PATH or contains it (same rule as `_resolve_inbox`). With a profile: only the tracked key, resolved against the repo root, refused
  when it equals or lies under the shell's `PATH_INGESTION_SOURCE` or `BASE_PATH`. Add `pull.contribution_inbox.dev_dir` to `PROFILE_KEYS`
  **and** `dev_dir: deploy/staging/state/dev-contributions-inbox` to `deploy/staging/sync.it.yaml` in the same commit (Task 3). Dev name
  `contrib-<first 8 hex of the id>-<sha256 first 12>.<ext>` as planned. Cost if wrong: a staging pull writes into the live library inbox, or
  every profiled sync command fails "not set" until the overlay catches up.
- **D16 Pull state, flags and report (supersedes Task 3 Files `--no-inbox`).** No new flag: `--skip-files` skips both file steps (help
  text of `sync/pull/cli.py:74` and `sync/run/cli.py:121` updated); plan flag `contribution_inbox` on/off joins `bug_reports` in the
  structural hash. `pull_state.json` gains `contribution_inbox` (`{status, pulled, deleted_on_prod, failed}`), written by `build_state` and
  at stage 3, but **optional** in `state_problems` (absent = skipped), so state files written before A6 stay readable; update
  `test_pull.py:235`, `docs/superpowers/specs/2026-11-12-environment-data-sync/interfaces.md` (a) and `docs/sync/pull.md`. The dry run lists
  contribution ids (the uuid part of each name) and counts, never payloads. `sync.verify` is unchanged in A6 (an inbox backlog check is a
  follow-up). Cost if wrong: a required field makes every existing state file `unreadable`, which the pull treats as a first pull and drops
  the baseline guards.
- **D17 Rows and files arrive at different times.** Rows come with stage 1, files with stage 2 and only after `pull_min_age_s` (60 s);
  orphan files (D5) have no row. Ruling: the review text for an upload is fixed: "Uploaded file: <fileName>, <size>. The file comes to the
  ingestion inbox with a pull; it is ingested like any other file." Accept and reject never look for the file. Cost if wrong: the review
  promises a file that is not there yet.
- **D18 Dev review of uploads (supersedes Task 4 Files and Step 1).** `REVIEW_KINDS` gains `upload`; `check_payload` gains an upload branch
  (keys exactly `fileName`, `sha256`, `size`; `fileName` passes `clean_text` with at most 120 characters; `sha256` 64 lowercase hex; `size`
  ASCII digits, value 1..20971520); `_prepare_accept` returns `(None, False)` for an upload before any image check (the decision row is the
  whole effect; reject likewise). Schema `contribution-review-item`: `kind` enum adds `upload`, `imageId`/`imageUrl` become nullable;
  `_item` sets both null for an upload; `list_contributions` `kind` Literal and the web `Filters.kind`/select gain `upload`; `ReviewRow.tsx`
  renders an upload row without image or link, with the D17 text and Accept/Reject only (no final text, no keeper). The inbox bytes are
  never previewed (no route serves them). Upload rows are never superseded (D3), so the A5 `no_change` rule and `earlierDecision` (always
  null: the lateral join compares `image_id`, null for uploads, `contribution_review_repository.py:84`) do not apply. `contributors()`
  counts uploads in `pending`. Cost if wrong: uploads never reach the queue, or the page crashes on a null image id.
- **D19 Prod "My suggestions" (Task 4 Step 1).** Label "Upload"; the proposal shows the file name and the size in MB as text; no Withdraw
  (D4); state labels as for the other kinds; no "will leave the site" line. `MySuggestionsPage.test.tsx` gains the case. Cost if wrong: the
  A4 carry-over "Flag: undefined".
- **D20 Capability (supersedes Task 5's stage-dependent mapping).** `_FEATURE_ROUTES["uploads"] = (("POST", "/api/contributions/uploads"),)`:
  dev is always true (`diagnostics.py:134-136`), prod is true for contributors and admins only. Web: add `upload` to `SHOWN_ON_PROD` and to
  `FAIL_CLOSED`; `UploadPage` posts to `/api/contributions/uploads` when `FeaturesContext.stage === "prod"`, else `/api/uploads`, and maps
  the D8 codes to fixed texts. Android needs nothing in A6: `showAlbumSync` is `!prod && flag != false` (`FeatureVisibility.kt:17, 26`),
  so the current app still hides album sync on prod; A7b switches it and posts to the new route on prod (dev keeps `/api/uploads`, which
  the new route refuses on dev with 409). Cost if wrong: none for Android today; a stage-dependent map would be dead code.
- **D21 Metrics and logs.** `contributions_total{kind="upload", outcome}`: `created` per stored file, `duplicate` per duplicate (add it to
  `CONTRIBUTION_OUTCOMES`), `refused` per per-file failure and per request refusal (cap, full, too large); the abuse limiter counts under
  the existing scope `contributions`. No new label, no file name or hash anywhere. Update the `docs/observability.md` rows. Cost if wrong:
  an unbounded label or a privacy breach.
- **D22 Deploy, provisioning, staging (adds to Task 1 and Task 2 Files).** Prod compose: `${CONTRIBUTIONS_INBOX_DIR:?set
  CONTRIBUTIONS_INBOX_DIR}:/data/contributions-inbox` (read-write, backend only) and `CONTRIBUTIONS_INBOX_PATH: /data/contributions-inbox`;
  the four `deploy/prod/env/*.prod.env.example`; `setup-host.sh` `mk 2775 "$BACKEND_UID" "$GROUP" "$ENV_ROOT/contributions-inbox"` (the
  backend writes, group `memesync-<env>` deletes through the gate; the entrypoint's `umask 002` keeps files group-writable) and the quota
  target; staging: `tools/staging_steps.py` `STATE_SUBDIRS` and `init_values` (`CONTRIBUTIONS_INBOX_DIR`), `staging.env.example`,
  `compose.staging.yaml` host mount `/srv/memes/it/contributions-inbox`, `tests/staging/host_container_checks.sh` (owner and mode), and
  `tests/sync/test_prod_compose.py`, `tests/sync/test_prod_host.py`. Release order in `deploy/prod/README.md`: re-run `setup-host.sh`, set
  the env key, then deploy the compose. Cost if wrong: the prod stack refuses to start after an update (`:?` with no value).
- **D23 Docs (Task 4).** `backend_api.md` (the route, its limits and codes; the `upload` payload; the review kind), the sync README line 71
  ("Uploads are disabled on prod, decision 9") and row 92 (superseded 2026-12-07, link to this plan), `docs/sync/security.md` (gate verbs
  list line 46; inbox bytes are untrusted like bug reports), `docs/sync/pull.md`, `docs/sync/commands.md`, `interfaces.md` (a, g),
  `docs/observability.md`, `deploy/prod/README.md` (directory, disk to watch, not backed up), `docs/batches/use-cases/ingestion.md`,
  `admin-permissions-todo.md`, the `settings.yaml` comments of `contributions.*` and `abuse.contributions_per_min`. Cost if wrong: drift
  the docs guards do not catch.

Task order: D15's `PROFILE_KEYS` + overlay key land together in Task 3; D22's staging pieces land in Tasks 1-2 so Task 6 can run after one
`tools.staging init`; D6 is the first step of Task 1 (refactor with `test_uploads_endpoints.py` green before the new route).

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
