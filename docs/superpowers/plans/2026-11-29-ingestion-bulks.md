# Ingestion Bulks Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Several ingestion bulks (hundreds of images each) in flight at once, each with its own stage, review queue, abort and promote, with duplicates checked across bulks.

**Architecture:** A new `ingestion_bulks` table owns lifecycle and review state; `images.ingestion_batch_id` keeps its name but points at it; `batch_runs.bulk_id` tags job executions. Every ingestion script and endpoint that asked for "the active `ingestion` run" takes a bulk id instead (default: the single open bulk). Cross-bulk correctness comes from widening the discovery corpus and the hash dedup to pending images of all open bulks.

**Tech Stack:** SQLAlchemy 2 async, Alembic, FastAPI, pytest (integration tests on `ocrdb_test`), React/TypeScript/vitest, JSON-schema type generation.

**Spec:** `docs/superpowers/specs/2026-11-29-ingestion-bulks-design.md` (binding; where this plan and the spec disagree, the spec wins).

## Global Constraints

- Python 3.11 in `.venv311` (`H:\workspace_sandbox\memes\.venv311\Scripts\python.exe`); never bind the ports of the three live backends; never touch a live database. Integration tests: `DATABASE_URL="postgresql+asyncpg://ocr:ocr@localhost:5432/ocrdb_test" pytest tests/integration/<file> -v`. Run `tests/integration/` as a whole root, `Backend/tests`, `batch/tests`, `tests/sync`, `tests/docs` as separate pytest commands (CLAUDE.md gotcha).
- Alembic head is `e8b3c6a1d742`; the new migration's `down_revision` is that. Alembic upgrade from scratch fails on `create_all` test databases, so verify the migration with `alembic upgrade head --sql` plus the data test in Task 1 (the final review added a round trip that stamps a `create_all` database at this revision, then runs the real downgrade -> upgrade -> downgrade -> upgrade through the alembic CLI: `test_real_upgrade_downgrade_upgrade_on_a_scratch_database`).
- Bulk stages, forward-only: `hash_dedup`, `format_validation`, `tier_a_review`, `tier_b_review`, `promoted`. Bulk statuses: `open`, `completed`, `aborted`, `merged`.
- The column `images.ingestion_batch_id` keeps its name. Docs and UI say "bulk". New bulks write no `batch_runs` row of kind `ingestion`.
- A new table needs a `sync/registry.py` entry (class X, like `batch_runs`) and `python -m sync.render --write`; a new route needs a `ROUTE_POLICY` line (`DEV_ONLY`) and `make_router`.
- Shared schema changes: regenerate TS (`bash Frontend/generate-types.sh`), Kotlin (`AndroidClient/scripts/generate_dtos.py`) and Python (`documents/generation.md`), and commit the diffs; update `backend_api.md`.
- No private text in logs/metrics: bulk names may appear, file names and OCR text may not.
- Frontend gate before commit: `tsc -b`, `eslint src/` (0 warnings), `vitest run`.
- Rollout order (Task 12): dumps first, migrate `it`, `metal`, then `general`, **before** merging (dev backends reload from main); ingestion frozen from the first migration until the merge, merge only once all three are migrated (see Task 12's rules).

## Review Focus

- Two bulks, one duplicate pair split across them: found, shown from both bulks, promoted from neither until decided once (Tasks 5, 6).
- The same file claimed by two bulks, or by a bulk and an already-pending image: registered once (Task 3).
- A job started on a bulk with a stage-level job running: refused, including a shell run of the untracked scripts (Task 2).
- Abort or merge of one bulk touching nothing of another (Tasks 6, 7).
- `--status pending` jobs never touching a bulk still in `hash_dedup` (renames/conversions) (Task 4).
- Migration with a started, a completed, an aborted and a failed `ingestion` run, and images referencing a non-`ingestion` run: no FK failure, image rows unchanged (Task 1).

---

## File structure

- Create `repository/ingestion_bulks.py`: `IngestionBulkRepository` (create, get, list, resolve, set_stage, add_stats, complete, abort, merge) and `BulkResolutionError`.
- Create `batch/utils/bulk_lock.py`: advisory lock helper for the untracked scripts.
- Modify `Storage/models.py`; create `Storage/alembic/versions/<new>_ingestion_bulks.py`; modify `sync/registry.py`, `docs/sync-registry.md` (generated).
- Modify `batch/ingest_hash_dedup.py`, `ingest_validate_formats.py`, `ingest_find_duplicates.py`, `ingest_find_duplicates_tier_b.py`, `ingest_text_filter.py`, `ingest_promote.py`, `ingest_abort.py`, `ingest_auto_prep.py`; the `--status pending` jobs (`build_image_embeddings`, `extract_text_from_memes`, `build_ocr_lemmas`, `classify_text_heavy`, `build_ocr_text_embeddings`).
- Create `batch/ingest_post_promote.py`; modify `environments/batch_registry.yaml`, `environments/settings.yaml`.
- Modify `repository/batch_runs.py`, `batch/run_tracking.py`, `batch/run_wrapper.py`, `Backend/app/services/admin_batch_service.py`, `Backend/app/api/admin.py`.
- Modify `Backend/app/repositories/ingestion_repository.py`, `Backend/app/services/ingestion_service.py`, `Backend/app/api/ingestion.py`, `Backend/app/stage_policy.py`, `shared/schemas/ingestion*.schema.json`, `backend_api.md`.
- Modify `Frontend/memes-frontend/src/pages/IngestionReviewPage.tsx`, `AdminBatchesPage.tsx` and their tests.
- Modify docs: runbook, `docs/batches/use-cases/ingestion.md`, `inventory.md`, `execution-model.md`, `CLAUDE.md` ingestion block, the spec status.

---

### Task 1: Data model, migration and sync registry

**Files:**
- Modify: `Storage/models.py` (Image FK at line ~68, BatchRun at ~1005; add `IngestionBulk`)
- Create: `Storage/alembic/versions/<rev>_ingestion_bulks.py`
- Modify: `sync/registry.py` (next to `_x("batch_runs", ...)`), regenerate `docs/sync-registry.md`
- Test: `tests/integration/test_ingestion_bulks_migration.py`

**Interfaces:**
- Produces: `Storage.models.IngestionBulk` with columns `id` (UUID pk, default uuid4), `name` (Text null), `status` (String(20), not null, default `open`), `stage` (String(50) not null), `created_at`, `completed_at`, `merged_into` (UUID null FK `ingestion_bulks.id`), `stats` (JSONB null). `BatchRun.bulk_id` (UUID null, FK `ingestion_bulks.id` ON DELETE SET NULL, indexed). `Image.ingestion_batch_id` FK now `ingestion_bulks.id` ON DELETE SET NULL. A partial unique index `ix_batch_runs_one_stage_job_per_bulk` on `batch_runs(bulk_id)` where `status = 'started' AND bulk_id IS NOT NULL AND kind IN ('ingestion_auto_prep','ingest_find_duplicates_tier_b','ingest_text_filter','ingest_promote')`.
- Constant `STAGE_LEVEL_KINDS` (tuple of those four kinds) in `Storage/models.py`, used by the index and by later tasks.

- [ ] **Step 1: Write the failing migration data test.** `test_backfill_creates_one_bulk_per_run_and_per_referenced_run_id`: build the pre-migration state on a scratch schema with SQL (a `batch_runs` row each of kind `ingestion` with status `started`, `completed`, `aborted`, `failed`, plus a `batch_runs` row of another kind referenced by an image), run the migration's backfill SQL (expose it as a module-level string `BACKFILL_SQL` in the migration so the test executes it), and assert: one `ingestion_bulks` row per ingestion run and per referenced run id, id equal to the old `run_id`, status mapping `started→open, completed→completed, aborted→aborted, failed→aborted`, stage and stats copied, and `images.ingestion_batch_id` values unchanged.
- [ ] **Step 2: Run it; expect FAIL** (`BACKFILL_SQL` missing).
- [ ] **Step 3: Add the models** exactly as in Interfaces; export `STAGE_LEVEL_KINDS`.
- [ ] **Step 4: Write the migration** (`down_revision = "e8b3c6a1d742"`): create table, add `batch_runs.bulk_id` + index, run `BACKFILL_SQL` (insert from `batch_runs` where `kind='ingestion'` or `run_id IN (SELECT DISTINCT ingestion_batch_id FROM images WHERE ingestion_batch_id IS NOT NULL)`), drop the old `images.ingestion_batch_id` FK (look its name up from `information_schema`, as other migrations here do) and create the new one, create the partial unique index. `downgrade` reverses all of it.
- [ ] **Step 5: Add `_x("ingestion_bulks", "ingestion bulk lifecycle (dev only)")` to `sync/registry.py`; run `python -m sync.render --write`; run `pytest tests/sync/ tests/docs/`.**
- [ ] **Step 6: Verify** `alembic upgrade head --sql` renders without error, the new test passes, `pytest tests/integration/test_ingestion_bulks_migration.py -v`.
- [ ] **Step 7: Commit** `feat(ingestion): ingestion_bulks table, batch_runs.bulk_id, FK retarget`.

### Task 2: Bulk repository and the per-bulk job guard

**Files:**
- Create: `repository/ingestion_bulks.py`, `batch/utils/bulk_lock.py`
- Modify: `repository/batch_runs.py` (`create_run` takes `bulk_id`), `batch/run_tracking.py` (`tracked_run(kind, trigger, bulk_id=None)`)
- Test: `tests/integration/test_ingestion_bulk_repository.py`

**Interfaces:**
- Produces:
  - `class BulkResolutionError(Exception)` with `code` in `no_open_bulk | bulk_required | unknown_bulk | not_open`.
  - `IngestionBulkRepository(session)`: `create(name: str | None) -> IngestionBulk` (stage `hash_dedup`, default name `bulk-<YYYY-MM-DD>-<n>` where n counts that day's bulks), `get(bulk_id) -> IngestionBulk | None`, `list_recent(include_closed: bool = False, limit: int = 50) -> list[IngestionBulk]`, `resolve(bulk_id: UUID | None) -> IngestionBulk` (explicit id must exist and be `open`; none given: exactly one open bulk, else `no_open_bulk` / `bulk_required`), `set_stage(bulk_id, stage)` (forward-only; returns bool), `add_stats(bulk_id, stats: dict)` (sums numeric values onto the stored ones), `complete(bulk_id)`, `abort(bulk_id)`, `merge(source_id, target_id)` (rules in Task 7).
  - `async def acquire_bulk_lock(session, bulk_id) -> bool` in `batch/utils/bulk_lock.py`: `pg_try_advisory_xact_lock(hashtext('ingestion_bulk:' || :id)::bigint)`.
  - `BatchRunRepository.create_run(kind, trigger, stage=None, bulk_id=None)` raises `BatchAlreadyRunningError` also when the per-bulk index rejects it.
  - `tracked_run(kind, trigger, bulk_id=None)` passes it through.

- [ ] **Step 1: Tests** (names): `test_resolve_single_open_bulk_by_default`, `test_resolve_with_two_open_bulks_requires_id` (`bulk_required`), `test_resolve_rejects_closed_bulk`, `test_set_stage_never_rewinds`, `test_add_stats_sums_counters`, `test_second_stage_job_on_same_bulk_is_refused` (create a `ingest_promote` run for a bulk, then an `ingest_text_filter` run for the same bulk raises `BatchAlreadyRunningError`), `test_child_kind_run_on_same_bulk_is_allowed` (a `build_ocr_lemmas` run with the same `bulk_id` is fine), `test_bulk_lock_is_exclusive_across_sessions`.
- [ ] **Step 2: Run, expect FAIL. Step 3: Implement. Step 4: Run, expect PASS** (`tests/integration/test_ingestion_bulk_repository.py` and `tests/integration/test_batch_runs*.py` still green).
- [ ] **Step 5: Commit** `feat(ingestion): bulk repository and per-bulk job guard`.

### Task 3: Stage 1 (`ingest_hash_dedup`): start a bulk, claim N files, cross-bulk hash dedup

**Files:**
- Modify: `batch/ingest_hash_dedup.py` (`resolve_batch`, `hash_incoming_files`, `dedupe_cross_corpus`, `main`, CLI)
- Test: `tests/integration/test_ingest_hash_dedup.py` (extend), `tests/integration/test_ingest_hash_dedup_bulks.py` (new)

**Interfaces:**
- Consumes: `IngestionBulkRepository`, `acquire_bulk_lock`.
- Produces: `async def main(env: str | None, *, bulk_id: UUID | None = None, limit: int | None = None, name: str | None = None) -> UUID` returning the bulk id. CLI: `--bulk-id`, `--limit`, `--name`. `resolve_batch(bulks_repo, bulk_id, name)` returns `(bulk, is_new)`: without `bulk_id` it creates a new bulk (no more "joins the active run"); with `bulk_id` it joins only a bulk whose stage is `hash_dedup` or `format_validation`, else raises `BulkResolutionError("not_open")` with a message saying to start a new bulk.
- File selection: `select_inbox_files(source_path, limit)` returns the N oldest top-level non-directory entries (mtime, then name); `None` limit means all. Only the selected files are hashed, deduped and moved.
- `dedupe_cross_corpus` compares against `Image.status IN ('active','pending')` hashes (pending of any bulk). A pending match is moved to `duplicates/` and recorded like an active match (absorption into that keeper).

- [ ] **Step 1: Tests**: `test_limit_claims_only_the_oldest_n_files` (5 files, limit 2, three stay in the inbox), `test_second_bulk_sees_only_unclaimed_files`, `test_file_matching_pending_image_of_another_bulk_is_a_duplicate` (and a popularity absorption into that keeper exists), `test_join_after_discovery_is_refused`, `test_join_before_discovery_accumulates_stats`, `test_no_limit_takes_whole_inbox_into_one_bulk` (today's behaviour), `test_concurrent_start_is_serialised_by_lock` (existing lock test adapted). Existing tests that assume "join the active run" are updated to pass `bulk_id`.
- [ ] **Step 2: Run, expect FAIL. Step 3: Implement** (keep the `finally: session.commit()` crash-safety behaviour; a failure in a new bulk marks it `aborted`, not deleted). **Step 4: PASS** (both files).
- [ ] **Step 5: Commit** `feat(ingestion): start bulks with a file limit; hash dedup across pending bulks`.

### Task 4: Prep scripts take a bulk; pending-status jobs are scoped

**Files:**
- Modify: `batch/ingest_validate_formats.py`, `batch/ingest_auto_prep.py`, `batch/build_image_embeddings.py`, `batch/extract_text_from_memes.py`, `batch/build_ocr_lemmas.py`, `batch/classify_text_heavy.py`, `batch/build_ocr_text_embeddings.py`; shared selector in `repository/images.py`
- Test: `tests/integration/test_ingest_validate_formats.py` (extend), `tests/integration/test_pending_status_scoping.py` (new), `batch/tests/` for auto_prep wiring if one exists

**Interfaces:**
- Produces: `ImagesRepository.pending_image_ids_for_scope(bulk_id: UUID | None) -> select-clause` (or equivalent): pending images of the given bulk, or, for `None`, pending images of every open bulk whose stage is `format_validation` or later. Each `--status pending` job gains `--bulk-id` and uses it in its existing `pending` selection; the `main(..., bulk_id=None)` signatures gain the optional argument.
- `ingest_validate_formats.main(env, bulk_id=None)` resolves with `resolve(bulk_id)`; advances `hash_dedup → format_validation` through the repository. It and `ingest_abort` (Task 6) take `acquire_bulk_lock` for their bulk like `ingest_hash_dedup`, and fail with a clear message when the lock is held.
- `ingest_auto_prep.main(trigger, run_id, bulk_id=None, limit=None, name=None)`: without `bulk_id` it starts a new bulk (Task 3 with `limit`/`name`) and runs the chain; with one it resumes that bulk (hash dedup skipped when the bulk is already past `hash_dedup`). The run is created with `bulk_id` once known; every chained child is called with the bulk id. The "No ingestion run is currently in progress" branch is replaced by catching `BulkResolutionError`.
- Enrichment lane: after `build_ocr_lemmas`, run each name in `settings.get("ingestion.enrichment_steps", ["build_tags_from_ocr"])` that the registry knows, with `status="pending"` and the bulk id; a step whose script has no pending support is skipped with a printed line, never fails the prep. Add `ingestion: { enrichment_steps: [build_tags_from_ocr], post_promotion_steps: [rebuild_duplicates, detect_recut_crops, description_pipeline], post_promotion_auto: false }` to `environments/settings.yaml`. Verify while implementing which of `build_tags_from_ocr`'s flags exist; if it has no pending mode, add `--status pending` to it in this task.

- [ ] **Step 1: Tests**: `test_pending_scope_excludes_bulk_still_in_hash_dedup`, `test_pending_scope_with_bulk_id_covers_only_that_bulk`, `test_validate_formats_touches_only_its_bulk`, `test_validate_formats_refuses_while_bulk_lock_held`, `test_auto_prep_without_bulk_creates_one_and_passes_id_to_children` (children mocked), `test_auto_prep_resume_skips_hash_dedup_after_stage_advanced`, `test_enrichment_step_failure_does_not_fail_prep`.
- [ ] **Step 2: FAIL. Step 3: Implement. Step 4: PASS**; run the whole `tests/integration/` root once at the end of this task (shared selection code changed).
- [ ] **Step 5: Commit** `feat(ingestion): prep chain and pending-status jobs scoped to a bulk; enrichment lane`.

### Task 5: Duplicate discovery across bulks

**Files:**
- Modify: `batch/ingest_find_duplicates.py` (SQL corpus filters, `find_batch_duplicates`, `main`, CLI `--bulk-id`), `batch/ingest_find_duplicates_tier_b.py`
- Test: `tests/integration/test_ingest_find_duplicates.py` (extend), `tests/integration/test_ingestion_cross_bulk.py` (new)

**Interfaces:**
- Corpus filter becomes `i2.status = 'active' OR (i2.status = 'pending' AND i2.ingestion_batch_id IN (SELECT id FROM ingestion_bulks WHERE status = 'open'))` in all three `_BATCH_CORPUS_FILTER_*` strings (the probe side stays `= :batch_id`). Embedding inner joins already exclude images without vectors.
- `main(env, tier, k, bulk_id=None)` resolves the bulk, advances the stage through the repository, and calls `record_proposals(session, bulk.id, tier)`.

- [ ] **Step 1: Tests**: `test_pair_between_two_pending_bulks_is_found_by_the_later_discovery` (A discovered first without B's embeddings, B later: exactly one `tmp_duplicates` row), `test_pair_found_from_both_sides_is_one_row`, `test_promoted_bulk_is_seen_as_active_by_later_bulk`, `test_closed_bulk_images_are_not_in_corpus` (aborted/merged bulk), `test_both_tiers_cross_bulk` (a Tier B band distance pair).
- [ ] **Step 2: FAIL. Step 3: Implement. Step 4: PASS**. Measure (read-only, controller task, not a subagent: `DATABASE_URL_READONLY` on `general`, `EXPLAIN` without `ANALYZE`) that the `IN (SELECT ...)` subquery plan stays index-driven; record the result in the ledger.
- [ ] **Step 5: Commit** `feat(ingestion): duplicate discovery compares against other open bulks`.

### Task 6: Review API, promote, text filter, abort per bulk

**Files:**
- Modify: `Backend/app/repositories/ingestion_repository.py` (`get_active_run` replaced by bulk lookups), `Backend/app/services/ingestion_service.py` (`_resolve_batch_id`, `get_run_status`), `Backend/app/services/ingestion_metrics.py` (batch_id naming only), `batch/ingest_promote.py`, `batch/ingest_text_filter.py`, `repository/ingestion_text_filter.py`, `batch/ingest_abort.py`
- Test: existing `tests/integration/test_ingest_promote.py`, `test_ingest_abort*.py`, `test_ingest_text_filter_*`, `Backend/tests/test_ingestion_service.py`, `test_ingestion_endpoints.py` updated; new `tests/integration/test_ingestion_bulk_lifecycle.py`

**Interfaces:**
- `IngestionService._resolve_batch_id(bulk_id)` uses `IngestionBulkRepository.resolve`; `BulkResolutionError` maps to HTTP: `no_open_bulk`/`unknown_bulk` 404, `bulk_required` 409 with `detail="bulk_required"`, `not_open` 409.
- `get_run_status(bulk_id)` returns the existing fields from the bulk (`run_id` = bulk id, `status` mapped `open→started` for wire compatibility, `stage`, `stats`, `created_at`, `completed_at`) plus `bulk_name`.
- `ingest_promote.main(trigger, run_id, bulk_id=None)`, `ingest_abort.main(env, bulk_id=None)`, `ingest_text_filter` (`bulk_id` in its plan; the existing plan hash includes it): resolve through the repository; promote completes the bulk with `bulks.complete` when no pending image of it remains (all-rejected bulk completes too); abort calls `bulks.abort`. The tracked runs are created with `bulk_id`. Abort deletes only images with that `ingestion_batch_id` (already the query).
- Review queries (`get_tier_candidate_rows`, `list_tier_b_review_page`, promotable check) stay keyed on the bulk's pending images with the other side unrestricted, which already shows cross-bulk pairs; add a label `bulk_name` of the other side to cluster members in Task 8.

- [ ] **Step 1: Tests**: `test_cross_bulk_pair_shows_in_both_reviews_and_one_decision_settles_it`, `test_bulk_with_cross_bulk_unresolved_pair_cannot_promote_the_image`, `test_promote_completes_bulk_when_all_rejected`, `test_abort_leaves_other_bulk_images_files_and_their_pairs`, `test_text_filter_plan_is_per_bulk_and_undo_reopens_for_both`, `test_two_open_bulks_without_id_is_409_bulk_required` (endpoint), plus the existing single-bulk behaviours kept green.
- [ ] **Step 2: FAIL. Step 3: Implement. Step 4: PASS** the touched files, then the whole `tests/integration/` root and `Backend/tests` separately.
- [ ] **Step 5: Commit** `feat(ingestion): promote, abort, text filter and review per bulk`.

### Task 7: Merge, bulk list/start endpoints, schemas

**Files:**
- Modify: `repository/ingestion_bulks.py` (`merge`), `Backend/app/services/ingestion_service.py`, `Backend/app/api/ingestion.py`, `Backend/app/stage_policy.py`, `Backend/app/services/admin_batch_service.py`, `Backend/app/api/admin.py`, `batch/run_wrapper.py`
- Create: `shared/schemas/ingestionbulk.schema.json`, `ingestionbulklist.schema.json`, `ingestionbulkstart.schema.json`; modify `ingestionrunstatus.schema.json` (add optional `bulk_name`, `stage` description gains `format_validation`)
- Modify: `backend_api.md`; regenerate TS, Kotlin, Python types
- Test: `Backend/tests/test_ingestion_bulks_endpoints.py`, `tests/integration/test_ingestion_bulk_merge.py`

**Interfaces:**
- `IngestionBulkRepository.merge(source_id, target_id) -> None`: both `open`, same stage, different ids, no started stage-level or child `batch_runs` row with either `bulk_id` (else `BulkResolutionError("not_open")` with a reason); re-points `images.ingestion_batch_id`, adds the source's stats to the target, sets the source `status='merged'`, `merged_into`, `completed_at`. Never merges after `promoted`.
- Endpoints: `GET /api/ingestion/bulks` (`include_closed` query) returns `{items: [{id, name, status, stage, created_at, completed_at, merged_into, stats, pending_count, tier_remaining, job_running}]}`; `POST /api/ingestion/bulks` body `{limit: int | null, name: str | null}` creates the bulk, claims files by calling `AdminBatchService.trigger_run("ingest_auto_prep", params={"limit":..., "name":...})`, returns `{bulk_id?, run_id, status}` where the bulk id is known once `ingest_auto_prep` creates it, so the route creates the bulk itself first and passes its id; `POST /api/ingestion/bulks/{id}/merge` body `{into: UUID}` returns the target bulk. Existing `/run`, `/pending`, `/clusters/{tier}`, `/review/tier_b`, `/clusters/{tier}/resolve` take an optional `bulk_id` query parameter. Every new route has a `DEV_ONLY` `ROUTE_POLICY` line.
- Admin trigger plumbing: `AdminBatchService.trigger_run(batch_name, params: dict | None = None)`; the `POST /api/admin/batches/{name}/run` body is optional `{bulk_id, limit, name}` (new schema `runtriggerrequest`); `create_run(..., bulk_id=...)` and the spawned command gets `--bulk-id/--limit/--name`; `batch/run_wrapper.py` forwards them to `module.main(...)` only for modules whose `main` accepts them (inspect the signature).

- [ ] **Step 1: Tests**: merge refuses different stage, running job on either side, same id, closed bulk; merge moves images and keeps pair rows; `test_list_bulks_reports_job_running`; `test_start_bulk_creates_bulk_and_triggers_auto_prep`; `test_trigger_with_bulk_id_creates_run_with_bulk_id`; `test_second_stage_job_trigger_on_busy_bulk_is_409`; the wire test (`tests/test_response_wire_contract.py` pattern) for the new models.
- [ ] **Step 2: FAIL. Step 3: Implement + regenerate types + `backend_api.md`. Step 4: PASS**; `git diff` of generated types shows only intended changes; `Backend/tests` green; start the app import check (`python -c "import Backend.app.main"`).
- [ ] **Step 5: Commit** `feat(ingestion): bulk endpoints, merge, admin trigger parameters`.

### Task 8: Frontend: bulk selector on `/ingestion`, start form on Admin

**Files:**
- Modify: `Frontend/memes-frontend/src/pages/IngestionReviewPage.tsx`, `AdminBatchesPage.tsx`, the memes API client, tests `IngestionReviewPage.test.tsx`, `AdminBatchesPage.test.tsx`

**Interfaces:**
- Consumes: Task 7 endpoints and generated types. The `/ingestion` page keeps a `bulkId` (URL query `?bulk=`; default the only open bulk, else the first and a visible selector) and passes it on every call; `tierForStage` already derives the queue from the stage of the **selected** bulk. Cards show name, stage, pending count, remaining, "job running"; a "Merge into…" action offered only for a same-stage open bulk. Cross-bulk members show their bulk name chip. Admin page: a "Start bulk" form (limit, name) calling `POST /api/ingestion/bulks`, and the bulk name on ingestion-related runs.

- [ ] **Step 1: Failing vitest cases**: selector renders two bulks and switching reloads the queue of the chosen one; `bulk_required` 409 shows the selector prompt instead of an error; start form posts limit/name; merge button hidden for a different-stage bulk.
- [ ] **Step 2: FAIL. Step 3: Implement. Step 4:** `tsc -b`, `eslint src/ --max-warnings 0`, `vitest run` all pass. Visual check with the built-in browser on a throwaway test backend is the controller's job at the end (a live backend cannot be used).
- [ ] **Step 5: Commit** `feat(web): bulk selector, start-bulk form`.

### Task 9: `ingest_post_promote` driver

**Files:**
- Create: `batch/ingest_post_promote.py`; modify `environments/batch_registry.yaml` (kind `ingest_post_promote`), `Backend/app/services/admin_batch_service.py` (`DRIVER_CHILD_KINDS["ingest_post_promote"]`), docs inventory later (Task 10)
- Test: `tests/integration/test_ingest_post_promote.py` (children mocked)

**Interfaces:**
- `async def main(trigger: str = "manual", run_id: uuid.UUID | None = None) -> None`, tracked like `description_pipeline` (reuse `run_steps` from `batch/description_pipeline.py` if its shape fits, else a ten-line loop with `report_step`). Steps come from `settings.get("ingestion.post_promotion_steps")`, each resolved through the registry to a module `main`; a busy child is skipped, a failed step fails the driver after the rest ran. `ingestion.post_promotion_auto: true` makes `ingest_promote` trigger the driver (fire-and-forget through the same spawn path as `comics_pipeline_trigger.py`) when it completes a bulk; default false and covered by a test that it is not triggered.

- [ ] **Step 1: Tests**: `test_runs_configured_steps_in_order`, `test_busy_child_is_skipped_not_failed`, `test_failed_step_fails_driver_after_running_the_rest`, `test_auto_flag_off_does_not_trigger`, `test_auto_flag_on_triggers_once_on_completion`.
- [ ] **Step 2: FAIL. Step 3: Implement. Step 4: PASS.**
- [ ] **Step 5: Commit** `feat(ingestion): ingest_post_promote driver`.

### Task 10: Documentation

**Files:**
- Modify: `docs/runbooks/ingestion-pipeline.md` (starting a bulk, several in flight, merge, per-bulk abort, `--bulk-id` everywhere, web UI section), `docs/batches/use-cases/ingestion.md` (sequence and stage diagrams per bulk, remove "One ingestion run per environment at a time" and the re-join gotchas, add cross-bulk review), `docs/batches/inventory.md` (new job, new parameters, Progress lines unchanged), `docs/batches/execution-model.md` (bulk guard), `CLAUDE.md` ingestion block, `docs/image-status.md` only if wording about "the run" appears, `docs/superpowers/specs/2026-11-29-ingestion-bulks-design.md` status to `implementation` then `done`.
- Test: `pytest tests/docs/` stays green.

- [ ] **Step 1:** update each file; grep for "active ingestion run", "joins the active run" and "one ingestion run" and fix every hit. **Step 2:** `pytest tests/docs/` PASS. **Step 3: Commit** `docs: ingestion bulks`.

### Task 11: Whole-branch verification

- [ ] `pytest tests/integration/` (whole root, with the `DATABASE_URL` form above), `Backend` (`cd Backend && pytest`), `pytest batch/tests/`, `pytest tests/rules/`, `pytest tests/sync/`, `pytest tests/docs/`, frontend gate. Record counts in the ledger.
- [ ] An end-to-end integration test `tests/integration/test_ingestion_two_bulks_e2e.py`: two bulks over real tiny images in a temp inbox through hash dedup, validate, (embeddings/OCR faked by inserting rows), discovery, review decisions, promote one, merge-refusal, abort the other; asserts the Review Focus list items 1, 2, 4.

### Task 12: Rollout (controller, after the final review, needs the owner's go-ahead per environment)

Rules for the whole rollout (from the final review):

- **Freeze ingestion from the first migration until the merge.** No `ingest_hash_dedup`, `ingest_auto_prep`, Start bulk,
  promote or abort on any environment in between, from the shell or the Admin page. The main checkout still runs the old
  code: its `ingest_hash_dedup` writes a new `kind='ingestion'` run, moves a file into `BASE_PATH`, then its image insert
  fails on the new foreign key (images.ingestion_batch_id now references ingestion_bulks), leaving an orphan file.
- **Merge only after all three databases are migrated.** `BatchRun.bulk_id` is not a deferred column (unlike `progress`),
  so the new code on an unmigrated database fails every `BatchRun` load (scheduler, Admin page).
- **No open transaction on the tables while migrating.** Alembic runs the whole upgrade in one transaction: `ADD COLUMN` on
  `batch_runs` holds it exclusively while the foreign key change on `images` waits for that table's lock. Check that no batch
  job or long transaction is running (`pg_stat_activity`), and run with a lock timeout so a blocked upgrade fails instead of
  stalling the backends: `PGOPTIONS="-c lock_timeout=10s" alembic upgrade head` (or `SET lock_timeout = '10s'` in the
  session that runs it). On a timeout nothing is applied; retry when the blocker is gone.
- **After the dev migrations, sync handshake H10 reports `alembic_version_differs`** for each environment until prod is
  released with this revision (`deploy/prod/README.md`). Expected; do not "fix" it by stamping.

- [ ] Rehearsal, once, before touching a live database: restore the newest dump of one environment into a scratch database
  (`createdb ocrdb_rehearsal && pg_restore -d ocrdb_rehearsal <dump>`), run the real `alembic upgrade head`, then
  `alembic downgrade e8b3c6a1d742`, then `alembic upgrade head` again against it (DATABASE_URL pointing at the scratch
  database), with the step-1 count check after each upgrade; drop it afterwards. The integration test
  `tests/integration/test_ingestion_bulks_migration.py::test_real_upgrade_downgrade_upgrade_on_a_scratch_database` runs the
  same round trip through the alembic CLI on a database built from the models, but not on real data.
- [ ] Per environment, in order `it`, `metal`, `general`: preflight, `pg_dump -Fc` to `Storage/backups/ocrdb-<date>-<env>.dump`,
  confirm nothing is running, `alembic upgrade head` from `Storage/` with the lock timeout above, then check that
  `SELECT count(*) FROM ingestion_bulks` equals
  `SELECT count(*) FROM (SELECT run_id FROM batch_runs WHERE kind = 'ingestion' UNION SELECT ingestion_batch_id FROM images WHERE ingestion_batch_id IS NOT NULL) u`
  (DISTINCT over the union: an ingestion run that images reference counts once, not twice), preflight again (the recipe in
  `project_batch_progress` memory and the scratchpad `migrate_env.py`). Migrate **before** merging to `main`.
- [ ] Merge to `main` only once all three are migrated, confirm the three backends reload and `GET /api/ingestion/bulks`
  answers on each, lift the ingestion freeze; then the owner's first real two-bulk run on `general`.
- [ ] Note for the owner: a legacy `ingestion` run that was `started` at migration time stays `started` in `batch_runs`
  forever; it is history only (no code reads `kind='ingestion'` rows any more, and it is not in the batch registry, so the
  Admin page and the orphan guard never see it) and its bulk carries the live status.
