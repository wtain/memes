# Batch execution model

Status: draft (verified 2026-10-11)

How a batch job is started, tracked, locked and chained. Files: `batch/run_wrapper.py`, `batch/run_tracking.py`,
`batch/registry.py`, `repository/batch_runs.py`, `Backend/app/scheduler.py`, `Backend/app/batch_subprocess.py`,
`Backend/app/services/admin_batch_service.py`, `Backend/app/api/admin.py`.

Image statuses (`--status active|pending|cut_proposed`) are defined in `docs/image-status.md`; this document does not redefine them.

## 1. The contract a "wrappable" job must satisfy

```python
async def main(trigger: str = "manual", run_id: uuid.UUID | None = None, ...) -> None:
    if run_id is not None:                       # admin path: row already exists
        async with finish_existing_run(run_id): ...
    else:                                        # scheduler or CLI: create the row
        async with tracked_run(kind="<kind>", trigger=trigger): ...
```

`tracked_run` creates a `batch_runs` row (`status=started`), yields its id, then marks it `completed` or `failed`
(error text stored). `finish_existing_run` does the same for a row the caller already created. `record_stats` merges
extra stats into the row. Any extra `main()` parameters (`incremental`, `status`, `limit`, `chain`) keep their defaults
when started through the wrapper, because `run_wrapper` calls only `module.main(trigger=..., run_id=...)`.

Admin-triggered runs: the backend commits the row before spawning the child. If the child cannot start (spawn error) or exits
non-zero while the row is still `started` (argparse, `load_env` or import failure, hard kill), `spawn_and_track`'s
`on_abnormal_exit` callback marks the row `failed` (`orphaned: ...`), only from `started`, so a finished run is never
overwritten. For a driver (`description_pipeline`, `comics_pipeline`, `recut_pipeline`) the callback also fails the still-`started`
rows of its steps created since the driver began (`DRIVER_CHILD_KINDS` in `admin_batch_service.py`): they ran in the driver's process
and would otherwise block the next run of that step as busy. A backend restart while a child runs, or a kill of both, is not covered for non-scheduled kinds: that row
stays `started` and blocks the kind (409) until fixed by hand; only scheduled kinds are recovered, by the scheduler.

Consequence: you cannot pass `--limit`, `--status`, `--full` and similar from the admin page or the scheduler.

## 2. Start paths

Summary diagram (Graphviz): [diagrams/job-start-paths.svg](diagrams/job-start-paths.svg)

```mermaid
sequenceDiagram
    autonumber
    participant Op as Operator (UI)
    participant API as POST /api/admin/batches/{name}/run
    participant Svc as AdminBatchService
    participant DB as batch_runs
    participant Sub as subprocess: batch.run_wrapper
    participant Job as module.main()

    Op->>API: trigger "build_ocr_lemmas"
    API->>Svc: trigger_run(name)
    Svc->>Svc: registry lookup (404 if unknown)
    Svc->>DB: create_run(kind, trigger=manual)
    alt row for this kind already started
        DB-->>Svc: unique index violation
        Svc-->>Op: 409 already running
    else free
        Svc->>DB: COMMIT early (child must see the row)
        Svc->>Sub: Popen(--script --env --trigger manual --run-id)
        Svc-->>Op: 200 {run_id, status: running}
        Sub->>Job: main(trigger, run_id)
        Job->>DB: finish_existing_run -> completed / failed
        Sub->>Sub: refresh statistics snapshot (best effort)
    end
```

```mermaid
sequenceDiagram
    autonumber
    participant Life as Backend lifespan
    participant Loop as _job_loop (one asyncio task per job)
    participant DB as batch_runs
    participant Sub as subprocess: batch.run_wrapper
    Life->>Loop: start_scheduler() if SCHEDULER.ENABLED
    Loop->>DB: most recent run of kind
    Loop->>Loop: sleep(remainder of interval)  (restart-safe)
    loop every interval_minutes
        Loop->>DB: active run of kind?
        alt none
            Loop->>Sub: Popen(--trigger scheduled)  (no --run-id)
            Sub->>DB: tracked_run creates its own row
        else active and younger than max_runtime
            Loop->>Loop: skip this tick
        else active and older than max_runtime
            Loop->>DB: mark failed "orphaned", then spawn
        end
    end
```

Details that matter in practice:

- **The scheduler lives inside each backend process.** Three environments mean three independent schedulers on three
  databases. The Docker image runs several workers without a cross-worker lock, hence `scheduler.enabled: false` in
  the common settings.
- **The job list can differ per environment.** `general` appends `export_ratings` (daily) and `import_judgments`
  (weekly) to the common list through `settings.general.yaml` (Dynaconf merge), so `general` runs four scheduled
  jobs and `metal` and `it` two. Both extra modules follow the wrapper contract above (`main(trigger, run_id)`,
  kind equal to `batch_run_kind`) and check `APP_ENV` against the gold corpus's environment, so started anywhere
  else they finish as a no-op (`skipped: true`) instead of writing files.
- **Children outlive the backend.** `spawn_and_track` uses `subprocess.Popen` plus a daemon waiter thread, so a
  backend reload or shutdown never kills a running job (and shutdown does not block on it).
- **Logs**: `logs/<env>/<script>_<timestamp>.log`, one file per invocation, stdout and stderr together, UTF-8 forced.
  There is no stored link from a `run_id` to its log; correlate by script name and `created_at`.
- **Registry is re-read on every call**: editing `environments/batch_registry.yaml` takes effect without a restart.
  A `batch_registry.<APP_ENV>.yaml` overlay is supported by the loader, but none exist today.
- **The admin API only lists registry kinds**: `GET /api/admin/batches/runs` filters to `kind in registry`. Runs of
  `ingestion` (historic rows), `ingestion_bulk` (companion rows, see section 3) and `fix_image_formats` and similar unregistered kinds do not show up there.
- **Statistics refresh**: after any wrapped job succeeds (except `build_statistics`), the wrapper calls
  `refresh_snapshot()`. Failures are logged and swallowed. Jobs started straight from a shell bypass this.

## 3. Concurrency: one active run per kind

A partial unique index on `batch_runs` allows one `started` row per `kind`. `create_run` surfaces a violation as
`BatchAlreadyRunningError`. Who handles it:

| Caller | Behaviour |
|---|---|
| Admin endpoint | HTTP 409 |
| Scheduler | Pre-checks `get_active_run`, so normally skips the tick |
| Chained call (`rebuild_duplicates` to `clusterize`, `move_flagged` to `unregister_deleted_images`, `build_concept_embeddings` to `tag_images_from_concepts`) | Prints "Skipping chained ..." and continues |
| `description_pipeline` children | Step becomes `skipped_busy`, not a failure |
| `ingest_auto_prep` children | Prints that the child is busy and ends the tick quietly (run completes); the next trigger resumes. Running Tier A over images that still lack lemma/OCR-text coverage would weaken review |
| Comics build trigger (`POST /api/comics/{id}/build` starting `comics_pipeline`) | Busy run is swallowed with an INFO log; the built image waits for the next run |
| Direct CLI | Raises |

**Per-bulk guard (ingestion bulks).** Several ingestion bulks (`ingestion_bulks`) can be open at once, so the per-kind rule
is not enough to keep two jobs off one bulk. `batch_runs.bulk_id` records which bulk a run worked on, and a second partial
unique index, `ix_batch_runs_one_stage_job_per_bulk` on `batch_runs(bulk_id)` where `status = 'started'` and `kind` is a
stage-level kind (`STAGE_LEVEL_KINDS` in `Storage/models.py`: `ingestion_auto_prep`, `ingest_find_duplicates_tier_b`,
`ingest_text_filter`, `ingest_promote`), allows one started stage-level run per bulk (violation: `BatchAlreadyRunningError`,
HTTP 409 from the admin trigger). A driver's children (embeddings, OCR, ...) carry the `bulk_id` but are not in the set, or
they would collide with their driver. `ingest_auto_prep` creates its run before the bulk exists, so it attaches the bulk
afterwards (`BatchRunRepository.set_bulk`, which the same index guards). The untracked file-moving scripts
(`ingest_hash_dedup`, `ingest_validate_formats`, `ingest_abort`) take a Postgres advisory lock keyed on the bulk id
(`batch/utils/bulk_lock.py`, `acquire_bulk_lock`) instead, as do the tracked stage jobs while they work, so a shell run of
one excludes a tracked job on the same bulk. `ingest_abort` is not a tracked run: it takes the bulk lock plus the global
inbox lock of `ingest_hash_dedup` (`acquire_run_lock`, so a start never hashes files an abort is moving back) and refuses
while a started run is attached to the bulk; a hash dedup join refuses that too. A merge takes both bulks' advisory locks
(busy: 409). The 409 of the admin trigger names the refusing index (per bulk or per kind). The
per-kind index is unchanged, so only one `ingest_auto_prep` (and one OCR run, ...) runs at a time across bulks.

**Companion row.** Metrics events and popularity absorptions have a foreign key to `batch_runs`, and a bulk is not a job
run, so creating a bulk also inserts a `batch_runs` row of kind `ingestion_bulk` with `run_id` equal to the bulk id, status
`completed`. It is not in the registry (invisible to Admin) and never `started`, so it never blocks anything.

Orphan recovery exists only in the scheduler's tick (`max_runtime_minutes`). A run started from the CLI or admin that
dies leaves a `started` row that blocks that kind until someone fails it or the scheduler's guard fires. For kinds not
on the schedule, that means manual cleanup in `batch_runs`.

## 4. Chaining

```mermaid
flowchart LR
    RD[rebuild_duplicates] -->|chain| CL[clusterize]
    MF[move_flagged] -->|chain| UD[unregister_deleted_images]
    UD -->|chain, no run row of its own| RS[remove_singletons]
    CE[build_concept_embeddings] -->|chain| TC[tag_images_from_concepts]
    AP[ingest_auto_prep] -->|in process| STEPS[hash dedup, validate, embeddings, OCR,<br/>lemmas, text-heavy, OCR-text emb., Tier A]
    DP[description_pipeline] -->|in process, each child self-tracks| KIDS[10 steps]
```

All four automatic chains can be turned off from the CLI with `--no-chain` (`ingest_auto_prep` and
`description_pipeline` have no such switch). The chained child inherits the parent's `trigger` value and is tracked
under its own kind. `remove_singletons` has no run row; it prints metrics only.

Driver differences:

| | `ingest_auto_prep` | `description_pipeline` |
|---|---|---|
| Order semantics | Strict chain over one bulk (a new one without `bulk_id`, else the given one); stops quietly when a tracked child is already running, and keeps no bulk when nothing was registered | Dependency graph; a failure only skips dependents |
| Child tracking | Steps are in-process calls. Tracked ones (embeddings, OCR, lemmas, text-heavy, OCR-text embeddings) write their own rows; hash dedup (untracked, keeps its state on the bulk row), validate and Tier A are separate. A `BatchAlreadyRunningError` from a child ends the tick quietly | Each child self-tracks under its own kind; a busy child is `skipped_busy` |
| Result recording | Driver row only | `stats.steps` with `ok / failed / skipped_dependency / skipped_busy / skipped_not_configured` |
| Failure | First real error aborts the run (a busy child is not an error) | Run fails at the end if any step failed |

## 5. Quick reference: starting things

```powershell
# direct (shell)
$env:PYTHONIOENCODING = "utf-8"
python -m batch.build_ocr_lemmas --env metal --incremental

# via the running backend (needs its port; see environments/Environments.md)
curl -X POST http://localhost:8081/api/admin/batches/build_ocr_lemmas/run
curl http://localhost:8081/api/admin/batches/runs?limit=5
```

Never bind your own server to the metal/general/it ports to test this; they are always occupied.

## 6. Progress reporting

A tracked run can tell the Admin page how far it is. The value lives in the nullable JSONB column `batch_runs.progress`
(separate from `stats`, overwritten whole on every write): `label`, `unit`, `done`, `total`, `rate_per_min`, an optional
`step` (drivers only) and the server's `updated_at`. Design: `docs/superpowers/specs/2026-11-23-batch-progress-reporting-design.md`.

- **How a job reports.** `tracked_run` and `finish_existing_run` set a context variable (`current_run_id`, in
  `batch/utils/run_progress.py`), so code finds its run without an id being passed around. `ProgressTracker(total, label=..., unit=...)`
  calls `report_progress` from `mark_done` (its console output is unchanged). A loop with no tracker calls
  `report_progress(label, unit, done, total, rate_per_min)` itself. A driver calls `report_step(index, count, label)` before each
  step; `description_pipeline`, `recut_pipeline` and `comics_pipeline` (through `run_steps`) and `ingest_auto_prep` do. Each
  child still reports its own bar on its own row.
- **Throttle.** One write per run per `batch_progress.min_interval_seconds` (10). The first report, the first report with
  `done >= total` and every step report always pass (later reports with `done >= total` follow the interval). A new step
  index clears the driver row's previous counts. At most one write is in flight per run and the latest value wins.
  `batch_progress.enabled: false` turns reporting into a no-op.
- **Best effort.** Both functions are synchronous, never raise and do nothing without a current run or a running event loop.
  The write is one `UPDATE ... WHERE status = 'started'` on its own short session, so it never touches a finished run; a failed
  write is logged without data and dropped. On exit the tracking context drains the in-flight write (5 s at most) so the last
  value lands.
- **What is stored.** Counts, a `unit` from the closed list `images`, `pairs`, `descriptions`, `profiles`, `files`, `items`
  (anything else becomes `items`) and a label chosen by the code. Never a file name, id, path or text.
- **Finished runs** keep their last progress; the badge says whether the run is still going.
- **Admin page.** A `started` run with progress shows a bar with `done / total` and the percentage (a count only when `total` is
  unknown), the rate and an ETA computed in the browser from `rate_per_min`, the driver's "step N of M: label" and "updated ... ago".
  When `updated_at` is older than 300 s (a constant of the page, `STALE_AFTER_MS`) the line turns amber and reads "no update
  for N min": a hint, not a state. The runs list returns `progress` as `null` for a stored value that is partial or malformed.
- **Jobs started from a shell** outside `tracked_run` (no run row) report nothing. A job that does not report simply shows no bar.
- **Deploy order.** `BatchRun.progress` is mapped `deferred` (only `BatchRunRepository.get_run` and `list_runs` load it), so
  run tracking keeps working on a database without the column; only the Admin runs list and the progress writes fail until
  `alembic upgrade head`. Migrate each live environment (metal, general, it; prod when its code ships) BEFORE merging into the
  main checkout, because the `--reload` backends pick up the new code at merge.
- **Limitations.** The write is a task on the job's event loop, so it only runs when the loop yields. A synchronous loop with
  no `await` (for example `hash_incoming_files` in `batch/ingest_hash_dedup.py`, or `TagsSaver.add_tag` in
  `build_tags_from_ocr`) never yields: its reports are made, but only the final value is written after the loop ends, so the
  bar shows no live movement. A loop that wants live progress must await something between reports (for example
  `await asyncio.sleep(0)`).

## Business metrics

`process_events` (one row per process, event and subject, kept forever) records the outcome of a process on one subject, for
example a recut proposal being proposed, approved or rejected. Process code calls `BusinessMetricsService.record(process,
event, batch_run_id, subject_id)` in the same transaction as the state change; recording is idempotent per subject and event, and a subject cannot carry both `approved` and `rejected` (`ConflictingEventError`).
The allowed processes, events and rate formulas live in the `PROCESSES` registry in
`Backend/app/services/business_metrics_service.py`. Counts and rates per batch run are computed on request by
`GET /api/admin/batches/metrics` and shown as the "Recut outcomes" panel on `/admin/batches`; nothing is stored. A decision is
attributed to the detection run that produced the proposal. Design: `docs/superpowers/specs/2026-10-17-screenshot-recut/2026-10-18-m1-business-metrics-design.md`.
