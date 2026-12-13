# Use case: ingestion (inbox to active library)

Status: draft (verified 2026-10-10). Operator steps: `docs/runbooks/ingestion-pipeline.md`.
Design: `docs/superpowers/specs/2026-07-24-ingestion-pipeline-design.md` and the follow-ups linked there.

Execution order (Graphviz): [diagrams/ingestion.svg](../diagrams/ingestion.svg) (shows one bulk's flow; the diagram still
says "run" where this page says "bulk", and several bulks can be in flight at once, see [Several bulks](#several-bulks))

Goal: new files dropped in `<BASE_PATH>\inbox\` (`PATH_INGESTION_SOURCE`) become `active`, searchable images, with
exact and near duplicates reviewed by a human first. The files go through in **bulks** (hundreds of images each, table
`ingestion_bulks`), and several bulks can be at different stages at the same time. Spec:
`docs/superpowers/specs/2026-11-29-ingestion-bulks-design.md`.

Files reach the inbox by hand or through `POST /api/uploads` (web Upload page, Android app): uploads keep their sanitised
original name, are written complete (staged in `<inbox>\.uploading\`, which `ingest_hash_dedup` skips as a directory, then
published without ever replacing an existing file) and are answered `duplicate` without being written when the content already
matches any `images.content_hash` or a file in the inbox. Only real images pass (Pillow opens them, format matches the
extension, at most 100,000,000 pixels). A phone WebP whose library copy was converted to JPEG is not seen as a duplicate here
(its `content_hash` was rewritten) and goes through the normal hash and CLIP review. See `backend_api.md` (Uploads) and
`docs/superpowers/specs/2026-11-08-android-ingestion-sync/2026-11-08-b1-inbox-upload-design.md`.

## Phone and web uploads

Verified by `tests/integration/test_upload_to_ingestion.py` (the real upload router and service, then the real Stage 1 and
Stage 1.5 on the test database). Spec: `docs/superpowers/specs/2026-11-08-android-ingestion-sync/2026-11-08-b2-ingestion-pickup-verification-design.md`.

- **Where files land.** `POST /api/uploads` writes into `PATH_INGESTION_SOURCE` (`<BASE_PATH>\inbox\`), the same
  directory a person drops files into. Stage 1 hashes every non-directory entry there, so an upload needs no other hand-off.
  Names are the sanitised original (Unicode and spaces kept, never hidden, never a path); a name taken in the inbox gets
  `_1`, `_2`. If the name is taken in `BASE_PATH` by different content, Stage 1 renames on the move and the `images` row
  carries the final name.
- **`.uploading` and `duplicates/`.** Uploads are staged in `<inbox>\.uploading\` and published in one step, so a scan never sees a
  partial file. Both `.uploading` and `duplicates/` are directories and are skipped by Stage 1 and survive it (a crashed
  upload's leftover stays there until the next upload removes staged files older than an hour).
- **What upload checks, what ingestion checks.** Upload: real image (Pillow opens it, format matches the extension, pixel cap),
  and the content hash is not in `images` (ANY status, including `rejected` and `pending`) and not already in the inbox.
  Ingestion: in-bulk hash duplicates (inbox only), cross-corpus duplicates against `active` and `pending` images of every
  bulk, then Tier A/B CLIP review. Upload is the stricter exact-hash gate; ingestion still covers files that did not come through upload.
- **Duplicates and popularity.** A duplicate is answered `duplicate` and never written, so a phone that re-syncs its album
  adds no file, no `pending` row and no popularity absorption (Stage 1 records absorptions only for copies it sees in the
  inbox). Two uploads of one content, under one or two names, or concurrent, leave one inbox file. A phone WebP whose library
  copy was converted to JPEG is not recognised (hash rewritten) and goes through Tier A/B.
- **Stage 1.5.** Uploaded JPEG/PNG/GIF/BMP/TIFF are `no_op`; a WebP is converted to JPEG there (original in
  `converted_originals/`), as for any file.
- **When the inbox is full or the disk is low.** `503` ("inbox is full, run ingestion", more than 50,000 entries) and `507` (less than
  1 GiB free after the request) both write nothing; clients retry later. The remedy is to run ingestion (`ingest_auto_prep`, then
  review and `ingest_promote`) so Stage 1 moves the files out of the inbox, or free disk space. `503` also covers an unset or
  unusable inbox and a failed database lookup.
- **Not verified here.** A real OneDrive-synced inbox, a live backend and a real phone (epic project E1).
- **Contributors' uploads from prod (auth A6).** On prod, `POST /api/uploads` stays dev-only; a contributor uploads through
  `POST /api/contributions/uploads`, which applies the same per-file checks and the same exact-hash rule (prod `images` of any status,
  any earlier upload contribution, the prod inbox) and stores each file as `<contribution id>.<ext>` in the prod contributions inbox,
  with one `contributions` row of kind `upload` (`fileName`, `sha256`, `size`). The owner's pull (`sync.pull`, step 7 of
  `docs/sync/pull.md`) brings the files into this same inbox as `contrib-<first 8 hex of the id>-<sha256 first 12>.<ext>` (streamed
  through the hidden `.contribpull/` directory, which Stage 1 skips) and deletes the prod copy only after dev verified its sha256. From
  there they are ingested like any other file (a duplicate of a library image is caught by Stage 1 and Tier A/B as usual). Rows and files
  arrive separately: the rows with the pull's table stage, the files with its file stage and only once they are 60 s old, and a file
  can arrive without a row. The owner accepts or rejects the `upload` row on `/admin/contributions`; the decision only answers the
  contributor ("My suggestions") and never moves, deletes or links a file. Design: `docs/superpowers/plans/2026-12-06-a6-uploads-on-prod.md`.

## Sequence (one bulk)

```mermaid
sequenceDiagram
    autonumber
    actor Op as Operator
    participant Auto as ingest_auto_prep (or by hand)
    participant FS as inbox / BASE_PATH
    participant DB as DB (images, ingestion_bulks, batch_runs, tmp_duplicates)
    participant UI as /ingestion review UI

    Op->>FS: drop files into inbox/
    Op->>Auto: admin trigger / Start bulk (limit, name), or run each script
    Auto->>DB: ingest_hash_dedup: take the N oldest inbox files, create the bulk (stage=hash_dedup)
    Auto->>FS: exact dupes to inbox/duplicates/, survivors to BASE_PATH
    Auto->>DB: survivors registered status=pending, content_hash, ingestion_batch_id = bulk id
    Auto->>DB: ingest_validate_formats --bulk-id (stage=format_validation)
    Auto->>DB: build_image_embeddings --status pending --bulk-id
    Auto->>DB: extract_text_from_memes --status pending --bulk-id
    Auto->>DB: build_ocr_lemmas, then the enrichment lane (ingestion.enrichment_steps, default build_tags_from_ocr)
    Auto->>DB: classify_text_heavy, build_ocr_text_embeddings (pending, bulk)
    Auto->>DB: ingest_find_duplicates --tier tier_a --bulk-id (stage=tier_a_review)
    Op->>UI: pick the bulk, review Tier A, keep or reject, submit
    Op->>DB: ingest_find_duplicates_tier_b (stage=tier_b_review)
    Op->>DB: ingest_text_filter (optional: dry run, then --apply; settles clearly different Tier B pairs by OCR text)
    Op->>UI: review Tier B (same page switches queue by the bulk's stage)
    Op->>DB: ingest_promote --bulk-id
    DB-->>DB: pending with no open candidates become active
    DB-->>DB: bulk completed when zero pending remain
    Op->>DB: ingest_post_promote (manual; or automatic with ingestion.post_promotion_auto)
    Note over Op,DB: Descriptions, profiles, duplicates rebuild and crop detection are the post-promotion driver, not ingestion
```

## Bulk stage state machine

```mermaid
stateDiagram-v2
    [*] --> hash_dedup: ingest_hash_dedup creates the bulk
    hash_dedup --> hash_dedup: --bulk-id adds files
    hash_dedup --> format_validation: ingest_validate_formats
    format_validation --> format_validation: --bulk-id adds files
    format_validation --> tier_a_review: ingest_find_duplicates tier_a
    tier_a_review --> tier_b_review: ingest_find_duplicates tier_b
    tier_b_review --> promoted: ingest_promote (some pending resolved)
    promoted --> promoted: re-run as review continues
    promoted --> completed: zero pending left
    hash_dedup --> aborted: ingest_abort
    format_validation --> aborted: ingest_abort
    tier_a_review --> aborted: ingest_abort
    tier_b_review --> aborted: ingest_abort
    hash_dedup --> merged: merge into a bulk at the same stage
    format_validation --> merged: merge
    tier_a_review --> merged: merge
    tier_b_review --> merged: merge
```

`status` is `open`, `completed`, `aborted` or `merged` (the diagram shows the last three as terminal states next to the
stages). Stages only move forward (`IngestionBulkRepository.set_stage`). A bulk with no pending image left is
completed, including one whose images were all rejected. Image states: `pending` then `active` (promoted) or `rejected` (moved to
`BASE_PATH/rejected/`, reversible with `undo-reject` while still rejected).

## Duplicate tiers

| | Tier A | Tier B |
|---|---|---|
| Question | Which new images are near-identical to something? | Which are similar enough that a human should look? |
| Outer threshold | `clusterize.PROXIMITY_THRESHOLD` (0.05) | `settings.DUPLICATES.THRESHOLD` (0.12) |
| Probes per call | general CLIP, tight CLIP safety net, OCR-text embedding | same three |
| OCR-text probe threshold | fixed 0.10, never derived from the tier | fixed 0.10 |
| Corroboration | OCR-text candidates need lemma overlap (coefficient 0.2, at least 3 lemmas) | same |
| Search space | the bulk, the active corpus and the pending images of every other open bulk that has embeddings | same |

## Jobs and how to run them

| Stage | Script | Shell | Admin |
|---|---|---|---|
| 1 | `ingest_hash_dedup` (`--limit N --name X` starts a bulk from the N oldest inbox files; `--bulk-id` adds files, only before duplicate discovery) | yes | no (only through `ingest_auto_prep` / Start bulk) |
| 1.5 | `ingest_validate_formats` (`--bulk-id`) | yes | no |
| 2 | embeddings, OCR, lemmas, text-heavy, OCR-text embeddings (all `--status pending`, optional `--bulk-id`; without it: pending images of open bulks at `format_validation` or later) | yes | all five are registered, but the admin path runs with the default status `active`, not `pending` |
| 2 (lane) | `ingestion.enrichment_steps` (default `build_tags_from_ocr --status pending --incremental --bulk-id`), run by `ingest_auto_prep` after the lemmas | yes | through `ingest_auto_prep` |
| 2 to Tier A | `ingest_auto_prep` runs everything above through Tier A (`--bulk-id` resumes a bulk from format validation on, without hash dedup; `--limit`, `--name` start one) | yes | yes (optional body `{bulk_id, limit, name}`; the **Start bulk** form) |
| 3 | `ingest_find_duplicates_tier_b` (`--bulk-id`) | `ingest_find_duplicates --tier tier_b` | yes |
| 3.5 (optional) | `ingest_text_filter` (`--bulk-id`; dry run; `--apply --plan-hash` and `--undo --run-id` are shell only) | yes | yes, dry run only |
| 4 | `ingest_promote` (`--bulk-id`) | yes | yes |
| 5 | `ingest_post_promote` (no bulk; `ingestion.post_promotion_steps`; automatic only with `ingestion.post_promotion_auto`, default off) | no | yes |
| Undo | `ingest_abort` (`--bulk-id`) | yes | no |

`--bulk-id` is optional with exactly one open bulk and required (`bulk_required`) with several. Stage 1 records each
dropped copy as a popularity absorption into its keeper; `ingest_abort` reverses edges pointing into surviving images.

Nothing here is on the scheduler. `ingest_auto_prep` was designed for a 15 minute tick (spec 2026-08-14) and then
removed from `scheduler.jobs`; `settings.yaml` still carries a comment saying so.

## Gotchas

- **Order matters**: embeddings before `ingest_find_duplicates` (inner join on `embeddings`: an image without a vector
  is silently skipped and can be promoted unreviewed). OCR before Tier A. `build_ocr_text_embeddings` after
  `classify_text_heavy`.
- **Adding files**: `--bulk-id` on `ingest_hash_dedup` adds files only while the bulk is at `hash_dedup` or
  `format_validation` and no tracked job runs on it; later it is refused and a new bulk is the way. This is what removed the
  old "candidates found after the run reached `tier_b_review` do not surface" problem. After adding, rerun the downstream
  steps for the bulk. `ingest_auto_prep --bulk-id` resumes without adding files (a resume never claims more of the inbox).
- **Hash keepers are active images and pending images of open bulks**: a pending image left in a closed bulk is not a
  keeper, so a later copy of that file is ingested instead of dropped into `duplicates/`.
- **An empty start keeps no bulk**: a start that registers no image (empty inbox, only exact duplicates) aborts the bulk it
  just created, so no empty open bulk makes later unqualified commands ask for `--bulk-id`. A start that fails after
  registering some images keeps its bulk open (abort moves the files back, or resume it).
- **Promote needs Tier B discovery**: `ingest_promote` refuses a bulk before `tier_b_review` (`not_ready`, HTTP 409 from the
  Admin trigger), and the Admin page has no default bulk for promote, Tier B and text filter (Run is disabled until one is
  picked).
- **Bulk guard**: one stage-level job (`ingest_auto_prep`, Tier B, text filter, promote) per bulk, enforced by a partial
  unique index on `batch_runs(bulk_id)`; the untracked file-moving scripts (`ingest_hash_dedup`, `ingest_validate_formats`,
  `ingest_abort`) take an advisory lock keyed on the bulk id instead, so a shell run excludes a tracked job on the same bulk.
  `ingest_abort` also takes the global inbox lock of `ingest_hash_dedup` and refuses while a tracked job runs on the bulk;
  a merge takes both bulks' locks (busy: 409).
  The per-kind rule stays, so two bulks' preps run one after the other (see [Several bulks](#several-bulks)).
- **Abort across bulks**: aborting bulk A deletes its pending images. A copy that was dropped or rejected into one of them
  (from any bulk) loses its popularity edge with the keeper (FK cascade), and pair rows of other bulks' images against the
  deleted ones go too. Nothing else of another bulk is touched.
- **Review decisions are not scoped to the selected bulk** (single-owner tool): a cross-bulk pair shows in both bulks and one
  decision settles it for both.
- **`ingest_auto_prep` vs tracked children**: if one of its tracked children (embeddings, OCR, lemmas, text-heavy,
  OCR-text embeddings) is already running, for example triggered from the admin page, the driver prints that and
  ends the tick quietly instead of running Tier A on images that still lack coverage. Trigger it again once the
  other run has finished.
- **Abort does not undo WebP conversion**; the original stays in `converted_originals/`.
- After promotion, run `ingest_post_promote` (default steps `rebuild_duplicates`, `detect_recut_crops` and
  [`description_pipeline`](descriptions-and-profiles.md)), or those jobs by hand, plus the other tagging jobs; `rebuild_duplicates`
  makes Explore, Duplicates show the new relationships (`tmp_duplicates` already has them, but `tmp_clusters` is rebuilt by
  `clusterize`).

## Several bulks

- **Start**: `ingest_hash_dedup --limit N --name X` (or `ingest_auto_prep` without `--bulk-id`, or Start bulk on the Admin
  page) claims the N oldest top-level inbox files by moving them out; a second start sees the rest. Without `--limit` the whole
  inbox is one bulk.
- **Pick**: omitted `--bulk-id` / `bulk_id` means the only open bulk; with several it fails with `bulk_required`. `/ingestion` has
  a bulk selector (name, stage, images, remaining to review, job running); `GET /api/ingestion/bulks`.
- **Cross-bulk duplicates**: discovery compares a bulk against `active` images and the pending images of other open bulks
  with embeddings. Of two bulks, the one whose discovery runs later sees the other's images (pending or already active), so no
  pair slips between them and `ingest_promote` needs no cross-bulk precondition. The tier of a pair comes from its distance
  band, not from either bulk's stage; a bulk's queue shows the band of its own stage. The pair row carries the settlement
  (`tier_b_reviewed_at`, `tier_b_auto_kept_run`), so a decision, a text-filter settlement or its undo applies to both bulks,
  and the promote check holds an image back for an unresolved pair found from another bulk.
- **Merge**: `POST /api/ingestion/bulks/{id}/merge {into}`, both open, same stage (not `promoted`), no job (started run attached to the bulk) on
  either; images and stats move, the source becomes `merged`.
- **Parallelism**: the per-kind rule stays (one `ingest_auto_prep`, one OCR, one embeddings run at a time), so bulk B's prep
  queues behind bulk A's prep, not behind A's review. Each bulk has a companion `batch_runs` row of kind `ingestion_bulk`
  (completed, not in the registry, so invisible to Admin) so metrics and absorption foreign keys hold.
- **Migration**: every old `ingestion` run (and every run id an image referenced) became a bulk with the same id; the old
  rows stay in `batch_runs` as history (a run that was `started` stays `started` for good: harmless, nothing reads those
  rows and the bulk carries the status).

### Applying the migration

Revision `b7d2e9a4c316`; full recipe in Task 12 of `docs/superpowers/plans/2026-11-29-ingestion-bulks.md` and in the
runbook (`docs/runbooks/ingestion-pipeline.md`, "Applying the bulks migration"). In short: freeze ingestion from the first
migration until the merge (old code writing a `kind='ingestion'` run hits the new foreign key after moving a file); merge
only once all three databases are migrated (`batch_runs.bulk_id` is read on every run load); migrate with nothing running
and `PGOPTIONS="-c lock_timeout=10s"`; check the bulk count against the distinct union of `ingestion` runs and referenced
run ids; expect sync handshake H10 to report `alembic_version_differs` until prod is released with this revision.

## Review metrics

Two panels on `/admin/batches` ("Ingestion duplicates: Tier A / Tier B", processes `ingest_tier_a` / `ingest_tier_b`) count, per
ingestion bulk (the bulk id is the metric's batch id; the companion `ingestion_bulk` run row backs the foreign key), what the owner decides about the detector's proposals (screenshot recut epic, M2a). One event per image and tier:

| Event | Recorded by | Meaning |
|---|---|---|
| `proposed` | `ingest_find_duplicates` (each tier call) | the pending image is in that tier's review queue (a candidate pair in the tier's band) |
| `rejected` | review `reject` | the owner confirmed a duplicate; it also closes the image's open proposal in the other tier (unless it was kept there), so a rejected image never stays pending; `undo_reject` retracts both |
| `kept` | review `keep`, or `ingest_promote` for a proposed image nobody decided | the owner left the image in the library |

Rates: `reject_share`, `decided_share`, `pending` (see `backend_api.md`). Caveats: `kept` includes the winner of a true duplicate
group, so `reject_share` is a share of decisions, not a precision; the images of an aborted bulk stay pending in the counts; a metrics write that
fails is logged and skipped (the review decision is never affected), so a count can be one short. The library `/duplicates`
page is not measured yet (M2b).

## Related UI/API

`GET /api/ingestion/bulks`, `GET /api/ingestion/bulks/{id}`, `POST /api/ingestion/bulks`, `POST /api/ingestion/bulks/{id}/merge`,
`GET /api/ingestion/run`, `GET /api/ingestion/pending`, `GET /api/ingestion/clusters/{tier}` (the last three take `bulk_id`),
`POST /api/ingestion/images/{image_id}/undo-reject`. Authoritative reference: `backend_api.md`.
