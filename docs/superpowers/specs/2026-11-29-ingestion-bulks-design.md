# Ingestion bulks: several ingestion batches in flight at once

status: implementation
Plan: `docs/superpowers/plans/2026-11-29-ingestion-bulks.md`
Originates from: `docs/superpowers/specs/2026-07-24-ingestion-pipeline-design.md` (the single-run pipeline this evolves).
Related: `docs/superpowers/specs/2026-11-26-ingestion-tier-b-text-filter-design.md`,
`docs/superpowers/specs/2026-11-23-batch-progress-reporting-design.md` (progress per job stays as is).

## Intent

Today the whole inbox goes through ingestion as one unit: one `ingestion` run, one stage, and a second
run cannot start until the first is promoted or aborted (the 12k-image `general` ingestion held the
pipeline for days, most of it waiting on review). The owner wants the realistic shape instead: **bulks of
hundreds of images**, several of them at different stages at the same time. While bulk A waits for human
review, bulk B is being prepped (hash, formats, embeddings, OCR) and bulk C is being promoted. Per-image
status is out: Tier A cross-checks the ingested images against each other, so the bulk is the smallest
sensible unit.

## Decisions (owner, 2026-11-29)

- Bulks are **operator-driven**: the operator starts a bulk when they want one, even while another is in
  progress. Note for later: automatic cutting (a scheduler taking the next N inbox files) belongs to the time
  there are several contributors; this spec must not make it impossible (a bulk is created by one function
  with a file limit, so a scheduler can call it).
- A **first-class bulk** (its own table), not "many `ingestion` runs" (approach B below).
- Bulks at the same stage can be **merged**. Human review stays per bulk: two bulks at one stage are reviewed
  one after another, not mixed in one queue.

## Goals / non-goals / anti-goals

Goals
- Any number of open bulks, each with its own stage, image set, review queue, abort and promote.
- No duplicate escapes review because its twin sits in another in-flight bulk.
- Cheap analytical steps run before promotion without holding up review; post-promotion work (statistics,
  duplicates rebuild, crop detection, descriptions) is one click per completed bulk.
- Existing data migrates without rewriting images: the current ingestion run becomes a bulk with the same id.

Non-goals
- Per-image stage; automatic bulk cutting; running two copies of one job kind at once (OCR, embeddings and
  the other heavy children keep their one-active-per-kind rule, so two bulks' OCR queue behind each other;
  parallelism is *across stages*, which is where the waiting time is).
- Changing what the duplicate probes or the text filter decide.

Anti-goals (failures even if it "works")
- An image promoted while an unreviewed candidate exists against an image of **another** bulk.
- A job touching a bulk's files while another job still moves them (hash dedup / format validation against
  OCR or promote).
- A bulk's abort or merge reaching images of a different bulk.

## Approaches considered

- **A. Many `ingestion` runs at once.** Relax the one-active-per-kind index for kind `ingestion`. Smallest
  change, but the run row keeps mixing the long-lived review state with job tracking (`ingest_auto_prep`
  already needs a separate kind to avoid being mistaken for an orphan), and a merge means rewriting runs.
- **B. An `ingestion_bulks` table (chosen).** The bulk owns lifecycle and review state; `batch_runs` goes back
  to tracking job executions, each tagged with its bulk. Merge is a re-point. Costs one migration and a
  parameter on every script and endpoint that today asks for "the active run".
- **C. Per-image stage.** Rejected by the owner: Tier A needs the images together.

## Data model

New table `ingestion_bulks` (Storage/models.py, one Alembic migration):

| Column | Meaning |
|---|---|
| `id` UUID PK | the bulk id; for migrated rows it equals the old `ingestion` run's `run_id` |
| `name` text null | operator's label (default: `bulk-<date>-<n>`) |
| `status` | `open`, `completed`, `aborted`, `merged` |
| `stage` | `hash_dedup`, `format_validation`, `tier_a_review`, `tier_b_review`, `promoted` (same values and forward-only rule as today's run stage) |
| `created_at`, `completed_at` | |
| `merged_into` UUID null FK to `ingestion_bulks.id` | set when `status = merged` |
| `stats` JSONB | the accumulated Stage 1 counters the run's `stats` holds today |

Other changes:
- `images.ingestion_batch_id`: the column name stays (to limit churn; docs say "bulk"), its FK moves from
  `batch_runs.run_id` to `ingestion_bulks.id`, `ON DELETE SET NULL` as today.
- `batch_runs.bulk_id` UUID null FK `ingestion_bulks.id` (indexed): which bulk a job execution worked on.
  Shown on the Admin batch page next to the run.
- Migration backfill: one bulk per existing `batch_runs` row of kind `ingestion` **and per `run_id` any image
  references** (so the FK retarget cannot fail on an orphan reference) (`started` maps to `open`,
  `completed` to `completed`, `aborted` and `failed` to `aborted`; stage and stats copied; id reused). The old
  rows stay in `batch_runs` as history; new bulks write no `ingestion` rows. Backups first, `it` and `metal`
  before `general` (the rollout recipe of the progress feature).
- A bulk-level guard so two stage-level jobs never work on one bulk: a partial unique index on
  `batch_runs(bulk_id)` where `status = 'started'` and `kind` is one of the tracked stage-level kinds
  (`ingestion_auto_prep`, `ingest_find_duplicates_tier_b`, `ingest_text_filter`, `ingest_promote`).
  Children of a driver (embeddings, OCR, ...) carry the `bulk_id` but are not in the set, or they would collide
  with their own driver. The untracked file-moving scripts (`ingest_hash_dedup`, standalone
  `ingest_validate_formats`, `ingest_abort`) take a Postgres advisory lock keyed on the bulk id instead (my call),
  so a shell run of them also excludes a tracked job on the same bulk. `ingest_post_promote` has no bulk. This closes today's "do not run promote while a re-join
  runs" gotcha. *Builder's call:* the exact mechanism (index, or a check in `tracked_run`), if the index
  predicate proves awkward.
- `sync/registry.py` needs an entry for `ingestion_bulks` (same class as `batch_runs`, i.e. dev only) and
  `python -m sync.render --write`. `images.ingestion_batch_id` is already `nullify`-ed and left out of the digest
  there, so prod needs no FK change.

## Behaviour

### Starting a bulk (Stage 1)

`ingest_hash_dedup` gets `--limit N` and `--name`, and takes the **N oldest** top-level inbox files (by mtime,
then name; `.uploading/` and `duplicates/` are skipped as today). Moving survivors to `BASE_PATH` and duplicates to
`inbox/duplicates/` is what claims them, so a second start sees only what is left. The existing advisory lock still
serialises concurrent starts. Without `--limit`, the whole inbox (today's behaviour) becomes one bulk.

Re-join: `--bulk-id` adds files to an existing bulk, allowed only while its stage is `hash_dedup` or
`format_validation` (before any duplicate discovery); otherwise start a new bulk. This removes the
"candidates found after the run reached tier_b_review do not surface" gotcha.

Exact-hash dedup compares against `active` **and `pending` images of every open bulk** (today: active only;
"open" added by the final review, see Deviations), so two bulks cannot both register the same file. Absorptions into a pending keeper behave as for any keeper.

### Prep and the enrichment lane

- `ingest_auto_prep` takes `--bulk-id`. Without one it starts a new bulk (with `--limit`/`--name`) and runs
  the whole chain, so "one click" stays one click. With one it resumes that bulk (every step is idempotent; as built,
  from format validation on, without hash dedup).
  Its one-active-per-kind rule stays: bulk B's prep waits while A's prep runs (heavy OCR/embedding work is
  deliberately one at a time), but not while A waits for review.
- The `--status pending` jobs (embeddings, OCR, lemmas, text-heavy, OCR-text embeddings) accept `--bulk-id`.
  Without it they cover pending images of bulks whose stage is `format_validation` or later, never a bulk still in
  `hash_dedup`/`format_validation` mid-run (format validation renames and converts files).
- **Pre-promotion enrichment lane** (parallel to review): after the OCR step, `ingestion.enrichment_steps`
  (setting, default `[build_tags_from_ocr]`) run for the bulk without gating Tier A/promotion. My call:
  descriptions and profiles stay after promotion (LLM time on images that may be rejected is wasted); the list
  is a setting so the owner can add steps once the jobs support `--status pending` for them.

### Duplicate discovery across bulks

`ingest_find_duplicates` (both tiers) compares a bulk's images against `active` images **and pending images of
all other open bulks that have embeddings** (today: active plus the same bulk). Any pair is therefore found by
whichever bulk runs discovery last, since both have embeddings by then (both OCR-text and CLIP probes), or by the
later bulk comparing against the earlier one once it is `active`. `tmp_duplicates` rows are per pair, so a pair
found from both sides is one row (`ON CONFLICT DO NOTHING`).

Why no pair can slip through (reasoned, to be pinned by a test): discovery of a bulk runs only after that bulk's own
embeddings exist. Of two bulks, the one whose discovery runs *later* sees the other's images, as pending (if still
pending) or as `active` (if already promoted). So "both past discovery with no row between them" cannot happen,
and `ingest_promote` needs no cross-bulk precondition.

Tier and stage of a cross-bulk pair (my call): the tier of a pair comes from its **distance band**, not from either
bulk's stage. A bulk's queue shows the pairs of the band its own stage reviews (`tier_a_review` shows the Tier A band,
`tier_b_review` the Tier B band), as today. The settlement lives on the row (`tier_b_reviewed_at`,
`tier_b_auto_kept_run`), so a decision, a text-filter settlement or its undo by either bulk applies to both. The
promote check already uses the Tier B threshold regardless of stage, so a bulk in `tier_a_review` is also held back by
an unresolved Tier B pair found from another bulk.

Review of a cross-bulk pair: the pair is visible from **both** bulks (the review already shows the other side
whatever its bulk; it is labelled with its bulk name). A decision on one image settles the pair row for both, so
it is reviewed once, by whichever bulk's reviewer gets there first. The promote rule is unchanged: an image is
promoted only with no unresolved pair left, whichever bulk the other member is in. Tier B text filter runs per bulk
and tags its undo run as today.

### Merge

`POST /api/ingestion/bulks/{id}/merge {into}`: allowed when both are `open`, at the **same stage**, and no
stage-level job is running on either. It re-points the source's images to the target, adds the stats, sets the
source `merged`/`merged_into`. Nothing else moves (pairs are per image, so review state survives). Merging after
`promoted` is refused. Merged bulks are listed until the operator hides them (history).

### Completion, abort and promote

Completion (my call): a bulk with no pending image left is `completed`, including one whose images were all
rejected; a merged source gets `completed_at` at merge time. The Admin trigger for a bulk-level job always sends the
selected bulk, so `bulk_required` is an API/shell error only. A copy dropped to `duplicates/` because its keeper sat
in a pending bulk is lost if that bulk is aborted, exactly as today within one run (accepted, documented).

`ingest_abort` and `ingest_promote` take `--bulk-id` (required when more than one bulk is open, else the single
open one). Abort never touches another bulk's images; images of other bulks that were compared against the aborted
bulk lose only their pair rows (cascade, as today). A bulk completes when it has no pending image left, as today.

### Post-promotion

- `build_statistics` already runs after every wrapped batch, so every promote refreshes it; no new work.
- New admin-triggerable driver `ingest_post_promote` (kind `ingest_post_promote`, manual): runs the steps of
  `ingestion.post_promotion_steps` (setting, default `[rebuild_duplicates, detect_recut_crops, description_pipeline]`),
  each self-tracked, busy children skipped, a failed step skips only its dependents. These jobs work on the active
  corpus, not on a bulk, so the driver takes no bulk; the bulk card on the Admin page just offers the button once
  the bulk is `completed`. Automatic triggering on completion is a settings flag, **default off**.

## API and UI

- `GET /api/ingestion/bulks` (open and recent), `GET /api/ingestion/bulks/{id}`, `POST /api/ingestion/bulks`
  (`{limit, name}`, claims files, starts auto-prep), `POST /api/ingestion/bulks/{id}/merge`.
- Existing `/api/ingestion/run|pending|clusters|review` take `bulk_id` (the service already accepts one);
  omitted with exactly one open bulk means that bulk; omitted with several is `409 bulk_required`. `/run` keeps its
  response shape and gains `bulk` info (name, stage). New routes get `ROUTE_POLICY` lines (`DEV_ONLY`) and the shared
  schemas are regenerated for TS, Kotlin and Python; `backend_api.md` updated.
- `/ingestion` page: a bulk selector (cards: name, stage, images, remaining to review, "job running"); the queue
  shown is the selected bulk's, chosen by *its* stage. Admin batches page: a "Start bulk" form (limit, name) and the
  bulk tag on each ingestion-related run. Admin triggers carry an optional `bulk_id` in the request body into the
  detached subprocess (*builder's call* on the exact plumbing, following how existing triggers pass arguments).

## Constraints

- Migration is additive plus one FK retarget; applied to `it`, `metal`, `general` with dumps first and **before
  the merge** (dev backends reload from the main checkout).
- No private text in logs or metrics (bulk names are operator labels and may appear; file names and OCR text may not).
- Runbook, `docs/batches/use-cases/ingestion.md`, `docs/batches/inventory.md`, `execution-model.md` and the CLAUDE.md
  ingestion block are updated in the same change; the old single-run sentences ("One ingestion run per environment
  at a time") are removed.

## Left to the builder

Exact guard mechanism (index vs check); how admin triggers pass `bulk_id`; the batching of the inbox claim for very
large inboxes; the Tier A/B repository queries' change from `ingestion_batch_id = :batch` to "this bulk, or any other
open bulk, or active" (performance on `general`'s corpus must be measured read-only before and after); whether any
other caller of `get_active_run(kind="ingestion")` exists beyond the scripts, the service, the metrics and the text
filter (grep before changing).

## Test focus

- Two bulks, one duplicate pair split across them: found and reviewable from both, promoted from neither until
  resolved; decided once.
- Same file claimed by two bulks: registered once.
- A job refuses a bulk that has a stage-level job running; merge refuses different stages and running jobs; abort of
  one bulk leaves the other's images, files and pairs intact.
- Pending-status enrichment never touches a bulk still in `hash_dedup`.
- Migration on a copy with a started, a completed and an aborted run; image rows unchanged.

## Deviations from the plan as built

- **Companion run row (R6).** `process_events.batch_run_id` and `popularity_absorptions.batch_run_id` have foreign keys to
  `batch_runs`, and a bulk id has no row there. Creating a bulk therefore also inserts a `batch_runs` row of kind
  `ingestion_bulk`, `status = completed`, with `run_id` equal to the bulk id (not in the registry, invisible to Admin).
- **`ingest_auto_prep` creates its run before the bulk exists (R1).** The run is attached afterwards with
  `BatchRunRepository.set_bulk` (the per-bulk guard index applies to that UPDATE; a conflict is a `BatchAlreadyRunningError`).
- **`POST /api/ingestion/bulks` does not pre-create the bulk (R7).** It triggers `ingest_auto_prep` with `{limit, name}` and no
  `bulk_id`; the job creates the bulk. The response is `{run_id, status}` and the page refreshes the bulk list.
- **An empty start keeps no bulk.** A start that registers no image (empty inbox, only exact duplicates) aborts the bulk it
  created, so no empty open bulk makes unqualified commands fail with `bulk_required`.
- **`ingest_abort` is not a tracked run.** It takes the bulk's advisory lock (`acquire_bulk_lock`), as do
  `ingest_hash_dedup` and `ingest_validate_formats` and the tracked stage jobs while they work, and (final review) the
  global inbox lock of `ingest_hash_dedup` (`acquire_run_lock`), and refuses while a started run is attached to the bulk.
  A hash dedup join refuses that too, and a merge takes both bulks' advisory locks (busy: `BulkResolutionError` `busy`, 409).
- **Per-kind uniqueness stays (R5).** Only one `ingest_auto_prep` (and one OCR, embeddings, promote ... run) at a time, across
  bulks; the per-bulk index is an additional guard, not a replacement. Parallelism is across stages.
- **`ingest_hash_dedup` is no longer run-tracked.** The `ingestion` run row is gone; bulk state and stats live on
  `ingestion_bulks` (progress still goes through `report_progress`).
- **Order of execution.** The plan's Task 5 (duplicate discovery per bulk) ran before Task 4 (auto-prep), because auto-prep passes
  the bulk id to `ingest_find_duplicates` (R2). `ingest_abort` takes the bulk lock (R3).
- **Review decisions are not scoped to the selected bulk.** `bulk_id` on `POST /clusters/{tier}/resolve` is only validated;
  a cross-bulk pair shows an image of another bulk and deciding it settles the pair for both (single-owner tool).
- **Cross-bulk side effect of abort.** Aborting a bulk deletes its pending keepers; copies absorbed into them, also from other
  bulks, lose their popularity edge by FK cascade (as within one run before; documented, not prevented).
- **The `--status pending` scope** is the open bulks at `format_validation` or later (`PENDING_SCOPE_STAGES`), rather than
  "never a bulk mid-run"; `--bulk-id` names one bulk directly. `build_tags_from_ocr` gained `--status pending`.
- **`ingest_post_promote` is a normal Admin row.** No bulk card offers it once a bulk is `completed`; it is a plain registry row
  on Admin -> Batches. Only `ingest_auto_prep` takes `limit`/`name` (the other bulk-level triggers take `bulk_id` only).
- **Admin bulk dropdown (final review).** It shows whenever at least one bulk is open. `ingest_auto_prep` defaults to "New
  bulk"; Tier B, text filter and promote have no default ("Choose a bulk", Run disabled until one is picked).
- **Graphviz diagram** (`docs/batches/diagrams/ingestion.svg`) was left as it is (it shows one bulk's flow, with "run" wording).
- **No bulk-name chip on a cross-bulk review member.** The design says the other side of a cross-bulk pair "is labelled with
  its bulk name"; that chip was not built (the generated review member type carries no bulk name). The member is shown as
  any other candidate; the bulk selector and the bulk's own queue are the only bulk labels.
- **Hash keepers (final review).** Exact-hash dedup compares against `active` images and the `pending` images of **open**
  bulks only, not of every bulk: a pending image left in a closed bulk is out of every review, promote and abort path, so
  counting it as the keeper would drop every later copy of that file into `duplicates/` for good. A start that fails after
  registering images keeps its bulk open (abort or resume it) instead of aborting it.
- **Resume never runs hash dedup (final review).** `ingest_auto_prep --bulk-id` resumes from format validation; adding files to a
  bulk is an explicit `ingest_hash_dedup --bulk-id` run (otherwise a bulk started with a limit whose prep failed would absorb
  the rest of the inbox on resume).
- **Promote needs Tier B discovery (final review).** `ingest_promote` refuses a bulk unless its stage is `tier_b_review` (or
  `promoted`, after a partial promote): `BulkResolutionError` `not_ready`, HTTP 409. Before Tier B discovery only the Tier A
  band has pairs, so promoting would make every image without a Tier A pair active unreviewed.
- **Backfill stage (final review).** A run of another kind that images reference becomes a bulk at stage `promoted`, not a
  copy of that run's own stage (which is no bulk stage).
