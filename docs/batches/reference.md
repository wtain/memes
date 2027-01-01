# Batch jobs: per-script reference

Long notes on each batch job, moved here from `CLAUDE.md`. Paths are relative to the repository root.
"Rules engine" and "Configuration" refer to the sections of that name in `CLAUDE.md`.

## Batch pipeline (execution order)

Keep this list in sync: when you add a new batch script under `batch/`, or
materially change an existing one's CLI/config surface, update its entry
here in the same change.

`docs/batches/` is the map of all batch jobs: `inventory.md` (every script, with its
tracked kind and whether it is admin-triggerable or scheduled, per environment),
`execution-model.md` (wrapper, registry, scheduler, locks, chaining) and `use-cases/`
(diagrams of the execution order for ingestion, tagging, descriptions, duplicates,
mark-and-move cleanup, ...). Update `inventory.md` too when you add a script or change its
registry or scheduler status.

```
extract_text_from_memes    → registers images + EasyOCR (EN/ES/RU). Run-tracked and admin-triggerable
                              from /admin/batches (always --status active there), manual-trigger only.
                              Skips hidden files (names starting with a dot, metric skipped.hidden), such as the
                              temporary .comics-build-* file of a comics build
                              An image whose OCR runs out of memory (host or CUDA) is logged with its file name, skipped and
                              left unprocessed, so the next run retries it (metric skipped.out_of_memory); nothing of it is
                              stored, in any language. 5 such images in a row stop the run (after committing what was done):
                              the memory problem is real (other OCR jobs, the GPU), free it and run again
                              The count is saved in the run's stats as skipped_out_of_memory (only when not zero)
                              With --status pending --bulk-id it is also set (not added, so a retry that fixes it clears it) as
                              ocr_skipped_out_of_memory on the ingestion bulk's stats, which the /ingestion page lists
build_image_embeddings     → CLIP 512-dim vectors. Run-tracked and admin-triggerable (always incremental,
                              --status active there; a full rebuild stays shell-only), manual-trigger only. --status also takes cut_proposed
                              (recut cuts: --status cut_proposed --incremental, shell only)
rebuild_duplicates         → near-duplicate candidate pairs; HNSW-assisted KNN, not a full cross
                              join — see
                              docs/superpowers/specs/2026-07-25-duplicate-clustering-incremental-design.md.
                              Issues three probes per run: the general CLIP probe (incremental by
                              default -- only images with no existing tmp_duplicates row for that
                              probe's distance_source are re-probed), a tight CLIP "safety net"
                              probe for text-heavy-vs-text-heavy pairs, and an OCR-text-embedding
                              probe for text-heavy-vs-text-heavy pairs — see
                              docs/superpowers/specs/2026-09-18-text-embedding-duplicate-matching.md.
                              The safety-net probe is deliberately NOT incremental -- it always
                              re-probes every active text-heavy image on every run, relying
                              entirely on ON CONFLICT DO NOTHING for idempotency; this is the
                              single most load-bearing invariant in that feature (sharing an
                              incremental marker with the general probe would silently and
                              permanently disable the safety net for affected images), so don't
                              "simplify" it into sharing the general probe's incremental marker.
                              The OCR-text probe additionally requires a lexical-overlap
                              corroboration check against ocr_lemmas before inserting a candidate
                              (MIN_LEMMA_OVERLAP_COEFFICIENT=0.2, MIN_LEMMA_COUNT_FLOOR=3) -- see
                              docs/superpowers/specs/2026-09-19-ocr-lemma-overlap-corroboration.md.
                              --full clears active-library pairs and re-probes everything;
                              --k/--threshold override settings.DUPLICATES.K/THRESHOLD (the general
                              CLIP probe's threshold only -- the safety-net and OCR-text
                              thresholds are fixed module constants). A recut source/cut pair
                              (an image_cuts row with both ids) is never inserted as a candidate,
                              in either duplicate job (_EXCLUDE_RECUT_PAIR in find_duplicates). Chains
                              into clusterize when it finishes (--no-chain to skip); both are
                              independently admin-triggerable from /admin/batches, manual-trigger
                              only (not scheduled).
clusterize                 → optimize cluster index; admin-triggerable from /admin/batches,
                              manual-trigger only. The library /duplicates review's business metrics
                              (process library_duplicates, M2b) are attributed to its latest completed run.
                              Union-find over tmp_duplicates pairs, gated
                              per distance_source: clip-sourced pairs below PROXIMITY_THRESHOLD
                              (0.05), ocr_text-sourced pairs below the separate
                              PROXIMITY_THRESHOLD_OCR_TEXT (0.05, independently configured, not
                              coupled to the CLIP constant even though they're numerically equal
                              today). ocr_text-sourced pairs are trustworthy here specifically
                              because batch/rebuild_duplicates.py's/batch/ingest_find_duplicates.py's
                              own OCR-text probes already require a lexical-overlap corroboration
                              check (against ocr_lemmas) before inserting a row at all — see
                              docs/superpowers/specs/2026-09-19-ocr-lemma-overlap-corroboration.md.
                              (A 2026-09-18 live-rollout finding briefly disabled ocr_text
                              auto-clustering entirely before that corroboration check existed --
                              see docs/superpowers/specs/2026-09-18-text-embedding-duplicate-matching.md's
                              "Known limitation" section for that incident.) Then shapes the
                              result: clusters bigger
                              than settings.CLUSTERING.SPLITTING.MAX_CLUSTER_SIZE are recursively
                              re-clustered at progressively tighter thresholds (stepping down by
                              .DECREMENT until a group is small enough, the next threshold would
                              drop below .FLOOR, or a tightening step severs every remaining edge
                              among the group's members at once (see
                              docs/superpowers/specs/2026-09-20-clusterize-oversized-cluster-data-loss.md)
                              — whichever comes first; in any of the latter two cases the cluster
                              is accepted oversized rather than split further); any member left
                              with no surviving edge at a given threshold is dropped as an implicit
                              singleton instead of being written out as a size-1 cluster.
                              settings.CLUSTERING.SPLITTING.ENABLED: false restores the original
                              behavior (every union-find cluster written out as-is, however large;
                              singletons can't occur since the algorithm only creates clusters from
                              a connected pair). See environments/settings.yaml's `clustering`
                              block for defaults.

build_tags_from_ocr        → rule-based tags from OCR text
build_ocr_lemmas            → per-image lemma index for smart search (see
                               docs/superpowers/specs/2026-07-21-smart-search-design.md) and, since
                               2026-09-19, for the OCR-text duplicate-matching corroboration check
                               (see docs/superpowers/specs/2026-09-19-ocr-lemma-overlap-corroboration.md).
                               --incremental skips images already indexed for this pipeline.
                               --status defaults to active; --status pending covers an in-flight
                               ingestion batch -- also chained automatically as part of
                               ingest_auto_prep (see Ingestion below). --status pending requires
                               --incremental (a full reprocess deletes the ENTIRE table
                               unconditionally, not just pending-status rows).
build_description_note_lemmas → per-image lemma index for human description notes (see
                              docs/superpowers/specs/2026-08-20-description-notes-design.md);
                              admin-triggerable from /admin/batches, manual-trigger only, not
                              scheduled
build_description_lemmas   → per-description lemma index for Ollama descriptions, indexed as English
                              (see docs/superpowers/specs/2026-10-01-description-notes-search-similarity-tagging-design.md);
                              incremental by construction; feeds smart search, with rows of rejected
                              descriptions excluded at query time; admin-triggerable from
                              /admin/batches, manual-trigger only, not scheduled; --status pending
                              is not supported
build_description_note_embeddings → SBERT embeddings (bge-large-en-v1.5, 1024-dim) for
                              non-empty description notes; admin-triggerable from
                              /admin/batches, manual-trigger only, not scheduled
build_image_descriptions   → multi-prompt Ollama LLM descriptions (optional), one row per
                              (image, prompt) pair; configurable prompts/models/context size
                              per environment; incremental with its own commit interval;
                              permanently-failed pairs are skipped by default (--retry-failed
                              to re-attempt, --reset to clear everything, --limit to cap a run). Transient errors (out of memory, connection)
                              are not recorded as failures and 3 in a row stop the run (it fails, nothing lost); what was
                              described is committed however the loop ends (Ctrl+C, abort; a hard kill still loses <= batch_size).
                              Run-tracked (kind build_image_descriptions, stats include
                              images_selected/images_remaining) and admin-triggerable from
                              /admin/batches (no --limit there: one trigger covers the whole backlog),
                              manual-trigger only, not scheduled. Always active images only.
                              See docs/superpowers/specs/2026-07-13-multi-prompt-image-descriptions-design.md
                              and docs/superpowers/specs/2026-07-15-image-description-failure-tracking-and-context-size.md
build_image_description_embeddings → SBERT embeddings (bge-large-en-v1.5, 1024-dim), one per
                              Ollama description; used only by /similar?source=description (NOT by
                              duplicates). Run-tracked (kind build_image_description_embeddings) and admin-triggerable from
                              /admin/batches, manual-trigger only, not scheduled; no --status pending.
                              See docs/data-flow.md.
build_tags_from_descriptions → ConceptTagger tags from descriptions (same vocabulary/profile as
                              build_tags_from_ocr, source "Ollama"; each description tagged on its own
                              as "en", tags unioned per image; no OCR confidence/language filters).
                              --incremental selects images with no Ollama tag or whose newest
                              description is newer than their newest Ollama tag, and rewrites those
                              images' Ollama tags from all their non-rejected descriptions (rejected
                              feedback excluded; any feedback change in the API deletes the image's
                              Ollama tags so the next run rebuilds them). Full run
                              (no --incremental) deletes every Ollama tag first. See
                              docs/data-flow.md for which signals feed which consumers.
build_tags_from_notes      → ConceptTagger tags from human description notes (same vocabulary/profile as
                              build_tags_from_ocr, source "Note", language=None). --incremental selects
                              notes with no Note tag or edited after their newest Note tag and rewrites
                              those images' Note tags; full run (no --incremental) deletes every Note
                              tag first. Clearing a note deletes its Note tags immediately. The CLI default is a FULL
                              run (pass --incremental for staleness mode), while main() and the admin
                              trigger default to incremental. On `it` (no tagging vocabulary files) it
                              cannot run, same as the other ConceptTagger jobs.
                              admin-triggerable from /admin/batches, manual-trigger only, not scheduled.
description_pipeline      → one admin-triggerable driver (manual-trigger only, not scheduled) that refreshes the
                              description and tagging data: build_tags_from_ocr, build_description_note_lemmas,
                              build_description_note_embeddings, build_tags_from_notes, build_image_descriptions
                              (capped per run by image_descriptions.max_per_run, unset = unlimited; re-trigger until
                              the backlog is empty), then build_image_description_embeddings, build_description_lemmas
                              and build_tags_from_descriptions (all need the describe step), build_meme_profiles and
                              build_meme_profile_embeddings (build_meme_profiles needs the describe step and build_meme_profile_embeddings needs build_meme_profiles). Active images only, so new images join after ingest_promote. A failed
                              step only skips the steps that need it; each child self-tracks under its own kind and an
                              already-running child is skipped, not failed. Excludes tag_images_from_concepts,
                              detect_entities_and_tag and concept drafting. See
                              docs/superpowers/specs/2026-10-01-description-tagging-pipeline-driver-design.md.
ingest_post_promote       → post-promotion driver (ingestion bulks): runs the registry names in settings
                              ingestion.post_promotion_steps (default rebuild_duplicates, detect_recut_crops,
                              description_pipeline) on the active corpus, each called in process with run_id=None so it
                              self-tracks under its own kind. A busy child is skipped_busy; an unknown name or an ingest_*
                              job is recorded as a failed step; a failed step never stops the rest and fails the driver at
                              the end. Admin-triggerable from /admin/batches, not scheduled; ingest_promote starts it once,
                              after its commit, when it completed a bulk and ingestion.post_promotion_auto is true (default
                              false; best effort through Backend/app/services/batch_trigger.py, a busy run or a failure to
                              start never fails the promote). See docs/superpowers/specs/2026-11-29-ingestion-bulks-design.md.
comics_pipeline            → multi-image comics (C5): the after-build driver. POST /api/comics/{id}/build starts it after its
                              commit (best effort, same spawn path as /admin/batches, a busy run is swallowed), and it is
                              admin-triggerable; manual-trigger only, not scheduled. Runs extract_text_from_memes,
                              build_image_embeddings --incremental, build_ocr_lemmas --incremental, build_tags_from_ocr
                              --incremental, classify_text_heavy and build_ocr_text_embeddings; children self-track, a failed
                              step skips only its dependents, ocr_tags is skipped_not_configured where there is no tagging
                              vocabulary (`it`). Descriptions and profiles stay in description_pipeline. The comics build
                              serialises byte-identical outputs with an advisory lock on the content hash. See
                              docs/batches/use-cases/comics-build.md and comics-rollout.md (migrations d7a3b9c5e214, f3a8c1d6b952, a9d3e6b1c847).
detect_comics_candidates   → multi-image comics (C9, migration a9d3e6b1c847): stores open suggested groups in comics_candidates (and
                              comics_candidate_images): active, unflagged images in no comics and with no live recut cut, with an embedding, whose
                              file name timestamps (YYYYMMDD_HHMMSS, or 13-digit epoch milliseconds; never compared across
                              shapes) are at most comics_candidates.gap_seconds apart and whose CLIP distance is within
                              [min_distance, max_distance]; distances only for pairs inside the time window; connected
                              components of 2..max_group images (larger ones are batch saves, dropped). A group that exists
                              or shares two images with a dismissed/accepted candidate is skipped; max_candidates_per_run
                              keeps the strongest. Run-tracked, admin-triggerable from /admin/batches, manual-trigger only,
                              not scheduled; changes only the two candidate tables. See docs/batches/use-cases/comics-candidates.md.
suggest_concept_looks      → concept looks (general only, registered in batch_registry.general.yaml, migration a7c3e1f9b2d4): groups active images whose CLIP vector is within
                              concepts.looks.cluster_distance of a group's running centre (densest first), keeps groups with at
                              least min_distinct different images, and stores them in look_suggestions /
                              look_suggestion_images with their neighbour share. Replaces pending suggestions only; skips a
                              group an existing look covers or a dismissed one. Run-tracked, manual-trigger only, no flags
                              besides --env; about 40,000 images take a few minutes on CPU. See
                              docs/superpowers/specs/2026-12-23-concept-looks-design.md
build_concept_embeddings   → concept CLIP embeddings + mappings; also runs tag_images_from_concepts
                              automatically afterward (--no-chain skips this); both are
                              admin-triggerable, manual-trigger only, not scheduled

# Progress reporting: a run-tracked batch reports how far it is to the Admin page (batch_runs.progress, best effort,
# see docs/batches/execution-model.md "Progress reporting"). A loop with a tracker passes its label and unit:
# `ProgressTracker(total, label="<script>", unit="images")`; a loop without one calls `report_progress(label, unit, done,
# total, rate_per_min)` from batch/utils/run_progress.py; a driver calls `report_step(index, count, label)` before each step.
# `unit` comes from the closed list images/pairs/descriptions/profiles/files/items (else it is stored as items); label and
# step label are fixed strings chosen by the code, never a file name, id, path or text. Update inventory.md's Progress line.

# Maintenance (run as needed)
detect_file_duplicates     deduplicate_ocr_texts     move_flagged     unregister_deleted_images
detect_entities_and_tag    tag_images_from_concepts  build_bow          remove_singletons
fix_image_formats          classify_text_heavy       build_ocr_text_embeddings   check_image_popularity

check_image_popularity      → reports drift of the cached images.popularity against the value derived from the open
                               popularity_absorptions edges, floored at 1 for any image that is not itself absorbed (the expected value
                               includes `adjustment` edges, the signed manual "set popularity to N" edges written by
                               PUT /api/images/meme/{id}/popularity and the set-popularity control in the details
                               page's popularity block, see
                               docs/superpowers/specs/2026-10-26-meme-popularity/2026-10-29-p4-manual-adjustment-design.md);
                               --fix rewrites the cache to the expected value. Shell only
                               (not run-tracked, not admin-triggerable, not scheduled). See
                               docs/superpowers/specs/2026-10-26-meme-popularity/2026-10-26-p1-data-model-and-absorption-rules-design.md.

rename_rejected_namesakes   → one-off cleanup before images.filename gets a unique index: a rejected image's file is gone but its
                               row kept the name, and a re-ingested file was registered under it. Renames the rejected row
                               (database only) to <stem>.rejected-<first 8 hex of id><ext>; the non-rejected row keeps the
                               name (among rejected rows only, the oldest). A group with several non-rejected rows is reported,
                               not renamed. Dry run by default, --apply writes in one transaction; idempotent. Shell only (not
                               run-tracked, not admin-triggerable, not scheduled). See
                               docs/superpowers/specs/2026-12-20-unique-image-filename.md.

detect_file_duplicates      → byte-identical files: keeps the oldest, flags the rest, and records the keeper as
                               the winner of each flagged copy's popularity absorption (metrics key
                               popularity_skipped). Flagging with `duplicateOf` (mark_flagged, the /duplicates page,
                               the review-duplicates command) records the same edge. A flag WITHOUT duplicateOf never changes popularity
                               (the owner can set the number from the meme details page instead). Reasons: duplicate_review -> source
                               cluster_review, agent_review -> agent_review, any other reason with duplicateOf is
                               a 422. Unflagging reverses cluster_review / agent_review / file_duplicates edges.

move_flagged                → also runs unregister_deleted_images automatically afterward,
                               reconciling the DB with whatever was moved; --no-chain skips this. An image flagged
                               `comics_source` (an unkept panel of a built comics) that still has a comics panel is moved to
                               BASE_PATH/comics-sources/<comics name>/ instead of excluded/ (counter moved_to_comics_sources
                               besides moved; without a panel it falls back to excluded/). Unflagging such an image through
                               the API is refused (409 comics_source_flag). See docs/batches/use-cases/comics-build.md.
unregister_deleted_images   → also runs remove_singletons automatically afterward, deleting
                               tmp_clusters rows for clusters its cascade-deletes reduced to a
                               single member; --no-chain skips this. It also deletes flagged
                               `cut_proposed` images whose file is gone (rejected recut cuts),
                               never an unflagged one.
                               Aborts (run fails, nothing deleted) when BASE_PATH is missing or empty, or when >= general.unregister_min_guarded_count
                               rows and more than general.unregister_max_delete_fraction of them would go; --allow-mass-delete bypasses the fraction check.
fix_image_formats           → retroactively applies ingest_validate_formats' fix logic to
                               the existing corpus (default --status active); safe to
                               re-run, already-fixed images are no-ops. Admin-triggerable from
                               /admin/batches (manual-trigger only, not scheduled; always the
                               default --status active there). Also the only path that
                               backfills Image.width/height (see
                               docs/superpowers/specs/2026-09-14-image-dimension-capture.md) --
                               images registered directly via extract_text_from_memes.py's
                               register_image() (bypassing the ingestion pipeline) need this
                               re-run too, since they never pass through apply_format_fix().
detect_recut_crops          → screenshot recut, crop detection (R2): for each active image with a flat margin around
                               the meme (margin trim, removing 7% to 75% of the area), stores one `detected`
                               `image_cuts` proposal with the box in source pixels. Creates no files, changes no image
                               status and records no metric event (create_recut_cuts does). Skips the frozen evaluation corpus, flagged
                               images, images that already have a live cut or are themselves a cut, and sources rejected
                               for the same detector version. Each checked image is remembered in
                               image_processing_status under `recut_detect_v<detector version>`, so a re-run sees only
                               new images and a new detector version checks all again (an unreadable file is recorded `failed` and is not
                               retried under the same version; 20 unreadable files in a row stop the run; animated and
                               EXIF-rotated images get no proposal). Run-tracked (kind
                               detect_recut_crops, stats images_selected/proposed/no_cut/clipped_text/unreadable/images_remaining) and
                               admin-triggerable from /admin/batches, manual-trigger only, not scheduled; `--limit`.
                               Settings: `recut.*`. The OCR clipping guard exists but is off (ocr_overlap_max 1.0). See
                               docs/superpowers/specs/2026-10-17-screenshot-recut/2026-10-24-r2-crop-detection-design.md.
refresh_recut_cuts          → screenshot recut, refresh stale (R3c): replaces the stale derived data a cut inherited from its source by running, in
                               dependency order, `extract_text_from_memes --refresh-stale` (rewrites the cut's OCR from its file and deletes its classification
                               and OCR-text embedding rows), `classify_text_heavy` and `build_ocr_text_embeddings --status cut_proposed`, `build_ocr_lemmas` and
                               `build_tags_from_ocr --refresh-stale`, `build_image_descriptions --refresh-stale` (then the normal runs of the description
                               embeddings and lemmas jobs fill what the replaced descriptions cascaded away), `build_tags_from_descriptions --refresh-stale`,
                               and `build_meme_profiles --status cut_proposed` with the profile embeddings. A job skips an image whose upstream rows are still
                               stale; a failed image keeps its stale rows and is retried; nothing is deleted before its replacement is written. Each
                               `--refresh-stale` flag conflicts with `--reset`/`--incremental`/`--retry-failed` and ignores `--status`. Admin-triggerable from
                               /admin/batches, manual-trigger only, not scheduled (run through `recut_pipeline`, R7). Every refresh mode selects `cut_proposed`
                               images only: a cut approved before its refresh has run stays stale (run the refresh before approving). See
                               docs/superpowers/specs/2026-10-17-screenshot-recut/2026-10-26-r3c-refresh-stale-design.md.
recut_pipeline              → screenshot recut driver (R7): runs `create_recut_cuts` (capped by the optional `recut.max_cuts_per_run`),
                               `build_image_embeddings --status cut_proposed --incremental` and `refresh_recut_cuts`, so the cuts of the
                               `detected` proposals become reviewable with one job. Detection (`detect_recut_crops --limit`) stays a separate
                               manual step because it decides how large the review queue gets. The steps are independent; a failed step does
                               not stop the others and the driver then fails; each child self-tracks under its own kind and a busy child is
                               skipped. Admin-triggerable from /admin/batches, manual-trigger only, deliberately not scheduled (review, not
                               detection, is the bottleneck; revisit once the first pass is reviewed). See
                               docs/superpowers/specs/2026-10-17-screenshot-recut/2026-10-29-r7-operations-and-evaluation-design.md.
                               The review page also adjusts a box (R6, POST /api/recut/proposals/{id}/adjust): the cut is
                               rebuilt inside the request, so the backend image carries Pillow and
                               batch/utils/{__init__,recut_cut,file_hash}.py (Dockerfile.backend, .dockerignore) and writes
                               cut files into BASE_PATH; every approval also copies the source to BASE_PATH/pre-cuts/. See
                               docs/superpowers/specs/2026-10-17-screenshot-recut/2026-10-30-r6-box-adjustment-design.md.
tools/rollout_preflight → read-only readiness check before the recut migrations (shell only, not a batch job): `python -m tools.rollout_preflight --env {metal,general,it}` with `DATABASE_URL_READONLY` in the shell; it refuses a role that can write. See docs/batches/use-cases/screenshot-recut-rollout.md (the comics migrations: docs/batches/use-cases/comics-rollout.md).
tools/discovery_report  → read-only report of memes that keep coming back through ingestion (with their impressions and saves) and of searches that found little or that ended without a save (the `misses` view, S6); guest searches and impressions are left out unless `--include-guests` (shell only, not a batch job): `python -m tools.discovery_report {memes,queries,misses} --env {metal,general,it}` with `DATABASE_URL_READONLY` in the shell; it refuses a role that can write and prints query text to the terminal only; the same three views are browsable at `/admin/discovery` (S7). See docs/discovery-report.md.

create_recut_cuts           → screenshot recut, cut and copy (R3a): turns each `detected` image_cuts proposal, highest
                               confidence first, into a cut file in BASE_PATH (same format as the source: JPEG at
                               recut.jpeg_quality keeping the subsampling, PNG as PNG), a `cut_proposed` images row, copies
                               of the derived data (group 1 as is; group 3 with stale = true, OCR boxes shifted into the cut;
                               group 2 is left for build_image_embeddings, classify_text_heavy and build_ocr_text_embeddings with --status cut_proposed (R3b; the
                               last two after the OCR refresh, see docs/image-status.md); the YOLO and CONCEPT tags wait for the next full run once the cut is active), image_cuts.state
                               `proposed` and the `proposed` metric event, one transaction per cut (a failure leaves no
                               row and no file). A proposal that cannot be cut ends `failed` with image_cuts.failure_reason
                               (source_missing, source_changed, unreadable, write_error); 20 failures in a row stop the run.
                               Skips sources that are not active, flagged or in the frozen corpus (the proposal stays
                               `detected`). Run-tracked (kind create_recut_cuts, stats
                               proposals_selected/cut/skipped/failed/proposals_remaining) and admin-triggerable from
                               /admin/batches, manual-trigger only, not scheduled; `--limit`; `--retry-failed` (shell only) first puts `failed`
                               proposals back to `detected`, for after a drive or database outage. See
                               docs/superpowers/specs/2026-10-17-screenshot-recut/2026-10-25-r3a-cut-and-copy-design.md.
classify_text_heavy         → computes the text-heavy classifier (coverage ratio, background
                               color uniformity, ink-color consistency) for images with OCR text
                               and real dimensions, storing both the raw signals and the result in
                               image_classifications. Admin-triggerable from /admin/batches,
                               manual-trigger only, not scheduled. --status defaults to active
                               (the existing corpus); --status pending covers an in-flight
                               ingestion batch -- also chained automatically as part of
                               ingest_auto_prep (see Ingestion below). --status cut_proposed (shell only) covers recut cuts, after the
                               cut's OCR refresh. Uses ProgressTracker, so
                               when run interactively on Windows it needs PYTHONIOENCODING=utf-8
                               set first -- see the ProgressTracker gotcha below. See
                               docs/superpowers/specs/2026-09-15-text-heavy-classifier.md.
build_ocr_text_embeddings   → computes sentence embeddings (paraphrase-multilingual-MiniLM-
                               L12-v2, 384-dim) for the OCR text of every text_heavy-classified
                               image, storing them in ocr_text_embeddings. Consumed by
                               rebuild_duplicates/ingest_find_duplicates for text-heavy-vs-
                               text-heavy duplicate matching (see
                               docs/superpowers/specs/2026-09-18-text-embedding-duplicate-matching.md)
                               -- see docs/superpowers/specs/2026-09-17-ocr-text-embeddings.md for
                               the embedding computation itself. Admin-triggerable
                               from /admin/batches, manual-trigger only, not scheduled. --status
                               defaults to active; --status pending covers an in-flight
                               ingestion batch -- also chained automatically as part of
                               ingest_auto_prep (see Ingestion below). --status cut_proposed (shell only) covers recut cuts, after the cut's OCR refresh and
                               classify_text_heavy.
build_taxonomy_similarity   → regenerates batch/data/taxonomy/similarity.json for the meme-from-text
                               vocabulary keys from the 25 hand-curated near-synonym pairs in
                               batch/data/taxonomy/similarity_overrides.yaml, plus any within-axis embedding
                               neighbours above settings.TAXONOMY.SIMILARITY_THRESHOLD (0.9, so currently
                               none: definition cosines max out at 0.81 and auto-neighbours were noise).
                               Still needs a live Ollama with settings.TAXONOMY.EMBEDDING_MODEL for the
                               model digest and definition embeddings. Manual-run only, no DB, not
                               run-tracked, not admin-triggerable. Re-run after any change under
                               batch/data/taxonomy/. A vocabulary/axis change needs a `version` bump in
                               taxonomy.yaml and `python -m taxonomy.lock` first; editing
                               similarity_overrides.yaml needs only a regenerated similarity.json (no
                               version bump, no lock refresh, no re-extraction) --
                               tests/taxonomy/test_shipped_similarity.py fails when it is stale. See
                               docs/superpowers/specs/2026-10-02-meme-from-text/2026-10-02-p1-taxonomy-and-data-model-design.md.

build_meme_profiles         → extracts the meme-from-text profile (situation, emotion, stance, topic, tone,
                               "use when") for every active image with none or a stale one, with one
                               schema-constrained Ollama call per image: text-first (note, non-rejected
                               descriptions, filtered OCR) with a vision fallback only when there is no usable
                               text (meme_profiles.min_text_chars). Staleness is derived: taxonomy version,
                               prompt version (auto-derived from the prompt text), model or input fingerprint
                               differs; human-verified profiles are never rewritten (reported as needing
                               review). Run-tracked, admin-triggerable from /admin/batches, manual-trigger only,
                               not scheduled; also a description_pipeline step capped by
                               meme_profiles.max_per_run. --reset keeps human-verified profiles; --retry-failed
                               re-attempts permanently failed images; --limit caps a run. Needs
                               meme_profiles.text_model (metal and general only; `it` exits cleanly with "not
                               configured"). An answer with no situation, no use-when and no axis values counts as
                               a failed extraction (retried once, then recorded as failed, re-attempted with
                               --retry-failed). Failures carry a context (input fingerprint, prompt version,
                               model) and are skipped only while it is unchanged, so new inputs or a new prompt
                               or model retry them automatically; connection errors and a missing model are not
                               recorded as failures and three in a row stop the run. See
                               docs/superpowers/specs/2026-10-02-meme-from-text/2026-10-03-p2-meme-profile-extraction-design.md.
build_meme_profile_embeddings → embeds each profile's situation_text with the Ollama-served model from
                               settings taxonomy.embedding_model into meme_profile_situation_embeddings;
                               re-embeds when the stored vector's model name or digest differs. Run-tracked,
                               admin-triggerable, manual-trigger only; the second description_pipeline step
                               after build_meme_profiles. --reset deletes every situation embedding.
                               Both meme-profile jobs accept --ids-file PATH (JSON list or one UUID per line,
                               at most 20000) to restrict them to those images; --reset then only resets those.

python -m evaluation        → meme-from-text evaluation harness (P6): frozen 1,500-image corpus,
                               60 reviewed queries, human judgments and stored baselines under
                               evaluation/gold/ (committed; sheets, pools and thumbnails stay in
                               evaluation/work/, gitignored). Commands: build-corpus, build-pools --round N,
                               sheet --round N, import-judgments, run --retriever {random,lexical_and,
                               lexical_or,situation_embedding,axis_match,parsed_axis_match,fused} --label L, compare A B, list-baselines,
                               tune-weights (P4: fusion-weight search, see the retrieval entry),
                               export-ratings (P5b: turns the owner's stored result ratings into review files, see the
                               ratings entry below).
                               Database commands read only: set APP_ENV and DATABASE_URL to the READ-ONLY URL
                               (role ocr_readonly) in the shell first; the CLI refuses otherwise and never calls
                               load_env() (it would swap in the write-capable URL). Profile the corpus with the
                               P2 jobs and --ids-file evaluation/work/corpus.ids, not with this CLI. See
                               evaluation/gold/README.md and
                               docs/superpowers/specs/2026-10-02-meme-from-text/2026-10-03-p6-evaluation-and-gold-set-design.md.

parse (package parse/)       → the meme-from-text query parser (P3): turns a pasted message (EN/RU/ES) into a
                               schema-valid query profile (language, English situation phrase, emotion, stance,
                               topic, tone as taxonomy keys with coarse confidences) with one schema-constrained
                               Ollama call (temperature 0, fixed seed, model from parse.model, only set for general
                               and metal). Standard library plus taxonomy only (an AST test enforces it); the
                               backend has no HTTP client dependency, so the client uses urllib in a worker thread.
                               `parse_query` (parse/tool.py) is the typed tool; the backend builds the process-wide
                               parser in Backend/app/services/query_parser.py (get_query_parser(), called in the
                               lifespan). The parser never raises: failures return a degraded profile
                               (degraded true, empty axes, meta.fallback unavailable | timeout | invalid_output |
                               empty_input), never cached; one retry only after an unusable answer and only if
                               parse.retry_min_seconds of the parse.timeout_seconds budget remain. The user's text is
                               never written to the application logs. Settings: parse.* in
                               environments/settings*.yaml (parse.num_ctx must equal
                               meme_profiles.num_ctx while both use the same model, otherwise Ollama reloads the model;
                               OLLAMA_HOST wins over parse.ollama_url; in Docker set it, 127.0.0.1 is the container).
                               The backend image needs parse/, taxonomy/ and batch/data/taxonomy (.dockerignore has
                               the matching re-include rules). Measured on the gold set with python -m evaluation
                               parse-eval --model M --label L (live Ollama, no database; reports in
                               evaluation/gold/parse/) and the parsed_axis_match retriever (run --retriever
                               parsed_axis_match --parse-model M, read-only database); build-pools accepts
                               --sources/--random/--depth/--parse-model to pool a parser's own top ten for a judging
                               round. See docs/superpowers/specs/2026-10-02-meme-from-text/2026-10-05-p3-query-understanding-design.md
                               (addendum: model comparison, handoff notes for P4).

retrieval (package retrieval/) → the meme-from-text retrieval stage (P4): turns the P3 query profile into a ranked,
                               explained, paginated page of memes. Pure modules (stdlib, taxonomy, parse and retrieval
                               only, an AST test enforces it): config, scoring, weighted-sum fusion, duplicate-cluster
                               collapse and facets, cursor, the Ollama embedding client (urllib, like parse/), the
                               pipeline (result cache, parser circuit breaker, degraded paths) and the typed tools.
                               SQL lives in repository/meme_retrieval.py (eligible set: active, not flagged, has a
                               profile; three candidate sources: situation-embedding top-K, axis overlap, lexical;
                               never commits). Endpoint POST /api/meme-from-text/search (Backend/app/api/meme_from_text.py,
                               service Backend/app/services/meme_from_text_service.py; process-wide pipeline in
                               meme_from_text_pipeline.py, built at startup with a model warm-up task every 20 minutes;
                               `it` has no parser and answers `meta.available: false`). Never fails because a model
                               failed (degraded: unavailable, timeout, invalid_output, breaker_open, embed_unavailable;
                               lexical matching only runs in that case, lexical.only_when_degraded). The user's text is
                               never written to the application logs (the backend records it in search_history, see
                               ratings). Settings:
                               search.meme_from_text.* (every key required, including query_log.enabled; weights from
                               `python -m evaluation tune-weights --parse-model M --label L`, which collects the
                               candidates once and runs coordinate ascent with cross-validation, then you commit the
                               printed weights; situation and lexical weights must stay above 0). Evaluate with
                               `python -m evaluation run --retriever fused --parse-model M --label L` (read-only DB,
                               prints retrieval/parse/embed latency and degraded queries) and pool its top ten with
                               `build-pools --sources fused`. tests/load/synthetic_load_check.py fills the TEST database
                               (ocrdb_test only, never drops the schema) with 25,000 synthetic profiles and times the
                               retrieval stage (p95 budget 300 ms). Windows gotcha: a client request over 16,384 bytes
                               over the IPv6 loopback stalls ~44 ms, hence the compact vector literal and the array
                               parameters in the repository. The backend image needs retrieval/. See
                               docs/superpowers/specs/2026-10-02-meme-from-text/2026-10-07-p4-retrieval-fusion-and-api-design.md
                               (addendum: results, decisions, handoff notes for P5).

ratings (P5b)                → the /reply page lets the owner rate each result (good fit 2 / acceptable 1 / not a fit 0).
                               Table meme_text_ratings (one row per message hash and image, migration e6b1c4d8f203);
                               PUT/DELETE/GET /api/meme-from-text/ratings and DELETE .../ratings/text; the hash is
                               computed server-side by retrieval/query_hash.py (sha256 of the parser-normalised message)
                               and returned as meta.queryHash. The message text is never written to the application logs
                               and never appears in an error body (Backend/app/error_handlers.py strips the echoed
                               input of 422s under /api/meme-from-text). It is stored, normalised and capped at
                               parse.max_input_chars, in search_history (kind meme_text, one row per fresh message:
                               no cursor, edited profile or filters; best effort; switch
                               search.meme_from_text.query_log.enabled; read with
                               GET /api/history?kind=search|meme_text|all, default search) and, with a rating, in
                               meme_text_ratings; "Forget text" (DELETE .../ratings/text) clears both (grades stay). Caveat: every fresh
                               message is logged, but the Forget button shows only once a message has a rating (the API call works for any). Ratings and the log
                               never influence ranking. `python -m evaluation
                               export-ratings --round N` (read-only role) writes import-ready judgments-<lang>.json for
                               ratings of gold queries, candidate-queries.json (the only file with text, in the
                               git-ignored evaluation/work/) and summary.json; merging into the gold judgments is a
                               deliberate `import-judgments` step; on `general` the batch jobs export_ratings and import_judgments do
                               both on a schedule (see their entries). See
                               docs/superpowers/specs/2026-10-02-meme-from-text/2026-10-09-p5b-rating-widget-design.md
                               (addendum: live check, migration commands, handoff) and
                               docs/superpowers/specs/2026-10-02-meme-from-text/2026-10-10-query-log-and-gold-set-jobs-design.md
                               (query log, the two jobs; supersedes the "text stored only with a rating" rule).

curator tools (P5c)          → the meme page (`MemePage`) has a curator panel and `/admin/profiles` shows coverage. Endpoints:
                               GET/PUT /api/meme-from-text/profiles/{imageId} (PUT = save as human-verified: every value
                               source `human`, confidence 1, meta `human/human/human`), POST .../confirm (mark a model profile
                               verified without touching values; refuses 409 without a profile and 422 when the stored profile no
                               longer validates), DELETE (reset to model: deletes the profile and this pipeline's failure row so
                               the next build_meme_profiles run re-extracts it), GET /api/admin/profile-coverage and
                               /images?category= (live counts, last runs of the two jobs, keyset-paged lists). A human save
                               embeds the new situation inline (profile_editor.embed_timeout_seconds, computed before the write,
                               stored in the same transaction; failure = saved with vector `pending`, the embeddings job
                               refreshes it). A human-verified profile is stale ONLY when its taxonomy version differs
                               (select_work and coverage()); the batch never overwrites it. Curator and batch writers of one
                               image are serialised by a row lock (MemeProfileRepository._lock_profile); the curator path waits
                               at most 10 s. No migration. See
                               docs/superpowers/specs/2026-10-02-meme-from-text/2026-10-09-p5c-curator-tools-design.md
                               (addendum: live check, deviations, handoff).

export_ratings              → turns the owner's stored result ratings (meme_text_ratings) into gold-set review files:
                               judgments-<lang>.json, candidate-queries.json (the only file with message text) and summary.json in
                               evaluation/work/ratings-export/current/ (git-ignored, replaced on every run). Round = highest round in
                               judgments.json + 1; pairs that already have a judgment are left out; never merges anything. Run-tracked
                               (kind export_ratings), admin-triggerable from /admin/batches, scheduled daily (1440 min) on `general` ONLY
                               (settings.general.yaml); on any other environment it finishes with skipped: true. Shares its code with the
                               CLI `python -m evaluation export-ratings` (evaluation/ratings_job.py), which keeps its read-only-role rule.
                               See docs/superpowers/specs/2026-10-02-meme-from-text/2026-10-10-query-log-and-gold-set-jobs-design.md.
import_judgments            → merges the files of evaluation/work/ratings-export/current/ into the committed
                               evaluation/gold/judgments.json (atomic write, no database). NEVER commits: the change stays in the working
                               tree for a person to review and commit, and baselines recorded before it no longer match the judgments
                               file (judgmentsSha). NEVER overwrites an existing judgment (the run fails instead); with no export it
                               succeeds having added nothing. Run-tracked (kind import_judgments), admin-triggerable, scheduled weekly
                               (10080 min) on `general` ONLY. See docs/batches/use-cases/ratings-and-gold-set.md.

build_statistics            → precomputes the statistics page's numbers into the single-row
                               statistics_snapshots table (name='corpus'), so GET
                               /api/diagnostics/statistics is a row read instead of ~28
                               subqueries. Scheduled hourly (scheduler.jobs), admin-triggerable
                               from /admin/batches, and also run best-effort by
                               batch/run_wrapper.py after every other successful wrapped batch
                               (failures there are logged and swallowed, and it is skipped for
                               build_statistics itself). Scripts run directly from a shell
                               bypass the wrapper, and inputs that change outside any batch
                               (flagged, description feedback, ingestion promote/reject) are
                               only picked up by the hourly run -- there is deliberately no
                               per-mutation invalidation. The endpoint itself recomputes a
                               snapshot older than 2 hours, so deployments without a scheduler
                               stay bounded. The statistics page also requests `?live=true` on
                               every open, which recomputes and stores the snapshot, so the
                               snapshot is in practice refreshed whenever someone views the page;
                               the hourly job is the backstop. See
                               docs/superpowers/specs/2026-09-29-precomputed-statistics-design.md.

# Concept discovery for the new rules engine (see Rules engine below)
build_lemma_clusters       → draft_concepts_from_clusters

# Trends (independent of the image pipeline; scrapes/tags news sources on its own schedule)
trends_batch                → GLiNER NER over each configured trend source's fetched text,
                               counts label:entity mentions per run, stores results for the
                               Trends UI/API. Sources (RSS/API connectors) are registered via
                               batch/trends/seed_sources.py, not part of the regular run.

# Ingestion (new-image intake from PATH_INGESTION_SOURCE into the active library; fully
# implemented end to end -- hash dedup through promotion -- see
# docs/superpowers/specs/2026-07-24-ingestion-pipeline-design.md). Work is organised in BULKS
# (table ingestion_bulks, spec docs/superpowers/specs/2026-11-29-ingestion-bulks-design.md): several
# bulks of hundreds of images can be open at once, each with its own stage, review queue, abort and
# promote; every script below works on one bulk (--bulk-id; omitted = the only open bulk, with several
# open bulks it fails with bulk_required). images.ingestion_batch_id holds the bulk id.
#
# Run order (per bulk):
#   ingest_hash_dedup --limit N --name X   (starts a bulk from the N oldest inbox files)
#   ingest_validate_formats
#   build_image_embeddings --status pending --incremental
#   extract_text_from_memes --status pending   <-- before Tier A, not between the tiers (see
#                                                   Decision #10 in the design spec: empirical
#                                                   validation found Tier A's "thumbnails alone
#                                                   are decisive" premise doesn't hold for all
#                                                   content, e.g. same-format-different-text
#                                                   meme cards -- both tiers need OCR now)
#   build_ocr_lemmas --status pending --incremental   (needs OCR text; populates ocr_lemmas for
#                                                   smart search and for the OCR-text duplicate-
#                                                   matching corroboration check -- see
#                                                   docs/superpowers/specs/2026-09-19-ocr-lemma-overlap-corroboration.md;
#                                                   no ordering dependency on classify_text_heavy,
#                                                   placed here to get coverage as early as possible)
#   classify_text_heavy --status pending   (needs OCR text; only affects the review UI's
#                                           text_heavy badge, not matching -- see its own entry)
#   build_ocr_text_embeddings --status pending   (needs classify_text_heavy's output -- only
#                                           text_heavy-classified images get embedded; needed by
#                                           ingest_find_duplicates' OCR-text probe for full
#                                           text-heavy-vs-text-heavy coverage, see
#                                           docs/superpowers/specs/2026-09-18-text-embedding-duplicate-matching.md)
#   ingest_find_duplicates --tier tier_a   (review in UI, reject/keep)
#   ingest_find_duplicates --tier tier_b   (review in UI, reject/keep)
#   ingest_promote
#
ingest_hash_dedup           → Stage 1: hashes the top-level files in PATH_INGESTION_SOURCE (--limit N takes
                               the N oldest by mtime then name, --name labels the bulk), dedupes
                               in-bulk and against the content_hash of active images AND pending images of
                               every OPEN bulk (pending rows left in a closed bulk are no keepers), registers survivors as `pending` images (content_hash +
                               ingestion_batch_id = the new bulk's id, set at registration) and moves
                               them into BASE_PATH; moving out of the inbox is what claims the files, so
                               a second start sees only what is left. Without --limit the whole inbox is
                               one bulk. --bulk-id adds files to an existing bulk instead, allowed only
                               while it is at stage hash_dedup or format_validation (before any duplicate
                               discovery) and no tracked job runs on it. A start that registers no image keeps
                               no bulk; one that fails after registering some keeps it open. Not run-tracked:
                               a Postgres advisory lock (acquire_run_lock) serializes concurrent invocations of
                               this script against each other and against ingest_abort, and the bulk's own
                               advisory lock (acquire_bulk_lock) keeps ingest_promote/ingest_abort/merge/tracked
                               stage jobs off the bulk meanwhile.
                               Each dropped copy is also recorded as a
                               popularity absorption into its surviving keeper (stats
                               popularity_copies_recorded / popularity_skipped; a recording problem
                               is skipped, never fails the run). Newly-added images need
                               ingest_validate_formats.py, build_image_embeddings --status
                               pending --incremental, extract_text_from_memes --status pending,
                               build_ocr_lemmas --status pending --incremental, classify_text_heavy
                               --status pending, build_ocr_text_embeddings
                               --status pending, and ingest_find_duplicates.py
                               (both tiers, as applicable) re-run afterward to get review coverage
                               -- all seven are already safe to re-run against the same bulk.
                               Skipping the embeddings step is not just incomplete --
                               ingest_find_duplicates.py's probe is an inner join
                               against embeddings, so an image with none is silently excluded from
                               review entirely and can reach ingest_promote unreviewed.
                               POST /api/uploads (web Upload page, Android sync) feeds this same inbox through a
                               `.uploading` staging directory (skipped as a directory) and refuses content already in
                               `images` (any status) or the inbox, so a phone re-sync never adds a file or popularity;
                               see docs/batches/use-cases/ingestion.md, "Phone and web uploads".
ingest_validate_formats     → Stage 1.5: renames files whose extension doesn't match their
                               real content, and converts any WebP content to JPEG
                               (original moved to converted_originals/ for audit) --
                               several downstream libraries (e.g. Ollama's vision backend)
                               can't consume WebP. Updates the same Image row's
                               filename/content_hash in place; unreadable files are flagged
                               via ImageExtras instead of touched. See
                               docs/superpowers/specs/2026-08-11-ingestion-image-format-validation-design.md.
build_image_embeddings --status pending --incremental
                             → embeds Stage 1's survivors (existing script/flag, no ingestion-
                               specific code)
extract_text_from_memes --status pending
                             → OCR for Stage 1's survivors, run before either tier's review (see
                               run-order note above; existing script/flag, no ingestion-specific
                               code)
build_ocr_lemmas --status pending --incremental
                             → populates ocr_lemmas for Stage 1's survivors -- needed both for
                               smart search and, since 2026-09-19, for the OCR-text duplicate-
                               matching corroboration check (see
                               docs/superpowers/specs/2026-09-19-ocr-lemma-overlap-corroboration.md).
                               --status pending requires --incremental (see build_ocr_lemmas'
                               own entry above); no ordering dependency on classify_text_heavy,
                               so it runs directly after OCR to get lemma coverage as early in
                               the chain as possible (existing script/flag, no ingestion-specific
                               code).
classify_text_heavy --status pending
                             → computes the text-heavy classifier for Stage 1's survivors, so the
                               review UI's text_heavy badge (see its own entry below) is populated
                               for newly-ingested images by the time either tier's review starts.
                               Purely additive metadata -- doesn't affect matching, candidate
                               selection, or promotion; existing script/flag, no ingestion-specific
                               code.
build_ocr_text_embeddings --status pending
                             → embeds Stage 1's text_heavy-classified survivors for the OCR-text
                               duplicate-matching probe -- needs classify_text_heavy's output, so
                               it runs after it (existing script/flag, no ingestion-specific code;
                               see build_ocr_text_embeddings' own entry above)
ingest_find_duplicates      → Tier A (--tier tier_a, default): populates tmp_duplicates for the
                               one bulk's pending images (--bulk-id) against the active corpus AND the
                               pending images of every other open bulk that has embeddings, via the same
                               find_duplicates() primitive rebuild_duplicates.py uses, at clusterize.py's
                               PROXIMITY_THRESHOLD (0.05). --tier tier_b uses
                               settings.DUPLICATES.THRESHOLD (0.12, lowered from 0.3 on
                               2026-09-18 -- see the setting's own comment in
                               environments/settings.yaml for the empirical basis) as its
                               outer bound. After each tier call it also records the tier's `proposed`
                               business-metric events (processes ingest_tier_a / ingest_tier_b, M2a; the
                               review's reject/keep decisions and ingest_promote record the rest -- see
                               docs/batches/use-cases/ingestion.md, "Review metrics").
                               Each tier call now issues three probes, mirroring
                               rebuild_duplicates.py's own split (see
                               docs/superpowers/specs/2026-09-18-text-embedding-duplicate-matching.md):
                               general CLIP (excluding pairs where both sides have an
                               ocr_text_embeddings row -- not the same as both being text_heavy-
                               classified, see rebuild_duplicates.py's own _EXCLUDE_TEXT_HEAVY_PAIR
                               comment), a tight CLIP safety net (text_heavy-classification-scoped,
                               a deliberately broader superset), and an OCR-text-embedding probe
                               (embedding-existence-scoped, same as the general probe's exclusion). The OCR-text probe deliberately
                               ALWAYS inserts at TEXT_EMBEDDING_LOOSE_THRESHOLD (0.10) regardless
                               of which tier called it -- never derived from the tier's own
                               threshold (e.g. via min()) -- a real bug caught during that
                               feature's design; don't reintroduce a tier-derived OCR-text
                               threshold. The OCR-text probe additionally requires a lexical-overlap
                               corroboration check against ocr_lemmas before inserting a candidate
                               (MIN_LEMMA_OVERLAP_COEFFICIENT=0.2, MIN_LEMMA_COUNT_FLOOR=3) -- see
                               docs/superpowers/specs/2026-09-19-ocr-lemma-overlap-corroboration.md.
                               Review (listing clusters, resolving reject/keep decisions) is the
                               /api/ingestion/* endpoints (Backend/app/api/ingestion.py), with a
                               frontend page at /ingestion covering both tiers (switches queue
                               based on the run's stage) -- both tiers show OCR text per member.
                               Rejecting a candidate records a popularity absorption into the kept
                               image, and undo-reject reverses it (see
                               docs/superpowers/specs/2026-10-26-meme-popularity/2026-10-27-p2-recording-winners-design.md).
ingest_text_filter          → OPTIONAL, between Tier B discovery and Tier B review (spec
                               docs/superpowers/specs/2026-11-26-ingestion-tier-b-text-filter-design.md):
                               settles Tier B pairs whose OCR text is clearly different as "not a duplicate", per
                               pair (tmp_duplicates.tier_b_auto_kept_run tags the run so it can be undone): both
                               sides >= 3 ocr_lemmas, overlap coefficient < 0.2, no text-embedding match within
                               0.10 where both have one, never an ocr_text-sourced pair; plus the far band: a pair at CLIP
                               distance >= far_min_distance (0.10) is also settled when its text does not strongly agree
                               (overlap < far_max_overlap 0.3, or too little text; bucket far_weak_text). Admin-triggerable but a
                               dry run only there (report + plan hash under Storage/ingestion-text-filter/);
                               --apply --plan-hash and --undo --run-id are shell only. Not part of
                               ingest_auto_prep, not scheduled; all three environments.
ingest_promote              → Stage 4 (final): promotes pending images with no remaining
                               unresolved Tier A/B candidate pairs to `active` (pure status flip
                               -- files are already in BASE_PATH from Stage 1). Works on one bulk (--bulk-id) under its lock,
                               and only once Tier B discovery has run on it (stage tier_b_review, or promoted after a
                               partial promote; otherwise not_ready, HTTP 409 from the Admin trigger); an image with an unresolved pair against an image of ANOTHER bulk is held
                               back too. Marks the bulk
                               `completed` once every pending image in it is resolved
                               (promoted or rejected, an all-rejected bulk completes too); safe to re-run as more images clear review.
                               Records a `kept` metric event for promoted images that were proposed in a
                               tier and never decided there (M2a).
                               Admin-triggerable from /admin/batches (kind="ingest_promote"),
                               manual-trigger only; a click with no open bulk surfaces
                               as a failed run rather than being silently swallowed, since it's an
                               explicit human action, not a scheduler tick. When it completed a bulk and
                               ingestion.post_promotion_auto is true (default false) it starts
                               ingest_post_promote once (see below).
ingest_post_promote         → driver over the jobs that follow a promotion, on the active corpus (takes no bulk):
                               the registry names in ingestion.post_promotion_steps (default rebuild_duplicates,
                               detect_recut_crops, description_pipeline), each self-tracked; busy children are
                               skipped, a failed step fails the driver at the end. Admin-triggerable,
                               manual-trigger only unless the auto flag is on. Not scheduled.
ingest_abort                → Abandons one bulk (--bulk-id, default the only open one) instead of continuing
                               it: undoes every pending/rejected image it registered (moves each
                               file back to PATH_INGESTION_SOURCE, deletes its row -- FK cascades
                               clean up embeddings/OCR/tmp_duplicates automatically) and marks the
                               bulk `aborted`. Not a tracked run: it takes the bulk's advisory lock and the
                               global inbox lock of ingest_hash_dedup, and refuses while a tracked job runs on the bulk.
                               Never touches already-`active` (promoted) images of the bulk or any image
                               of another bulk (pair rows of other bulks' images against the deleted ones
                               go with them). Can be run
                               at any point before the bulk completes -- right after Stage 1, mid-
                               review, etc. Also reverses the popularity edges that point from its
                               deleted images into surviving images (metrics popularity_reversed /
                               popularity_skipped). Files already in duplicates/ are not moved back; copies
                               credited to a deleted pending keeper disappear with it, also copies
                               absorbed from other bulks (FK cascade).
```

`ingest_auto_prep` is a one-job alternative to running Stage 1 through the Tier A step by
hand: it chains `ingest_hash_dedup` → `ingest_validate_formats` → `build_image_embeddings
--status pending --incremental` → `extract_text_from_memes --status pending` →
`build_ocr_lemmas --status pending --incremental` → `classify_text_heavy --status pending` →
`build_ocr_text_embeddings --status pending` → `ingest_find_duplicates --tier tier_a`, self-tracked
under `kind="ingestion_auto_prep"` —
the bulk itself lives on `ingestion_bulks` (open for days during human review, so it is not a job row and never
looks like an orphaned/crashed job; old `kind="ingestion"` rows are history only). It's manual-trigger-only (via `/admin/batches`, not `scheduler.jobs`) — no automatic
schedule. Tier B and promotion remain manual either way, but are individually
admin-triggerable too: `ingest_find_duplicates_tier_b` (a thin driver around
`ingest_find_duplicates.main(tier="tier_b")` — needed because the admin-trigger contract
calls `module.main(trigger=, run_id=)` with no way to pass `tier` through) and
`ingest_promote` itself.

Per bulk (`docs/superpowers/specs/2026-11-29-ingestion-bulks-design.md`): `ingest_auto_prep` starts a new bulk when run
without `--bulk-id` (`--limit N` claims the N oldest inbox files, `--name`), or resumes the given one from format validation
on (never hash dedup: a resume claims no more inbox files; adding files is `ingest_hash_dedup --bulk-id`); its run is attached to the bulk, and every chained step gets the bulk id. `ingest_validate_formats`
and the `--status pending` jobs take `--bulk-id`; without it the pending jobs cover the pending images of every open bulk past
`hash_dedup` (`status_condition` in `repository/images.py`). After `build_ocr_lemmas` the prep runs the enrichment steps
(`ingestion.enrichment_steps`, default `build_tags_from_ocr --status pending`); one that fails or cannot take a pending
status is skipped and never fails the prep. The tagging steps (`build_tags_from_ocr`, `build_tags_from_descriptions`,
`build_tags_from_notes`) are not even started where the environment has no tagging vocabulary (`it`: no `tags.it.yaml`), with a
line in the log. After the OCR step the prep checks that no pending image of the
bulk is left without OCR (an image the OCR skipped for lack of memory stays `processing`); if one is, it fails with
`OcrIncompleteError` naming the count and `--bulk-id`, before the lemma, text-heavy and Tier A steps, so such an image cannot be
promoted unreviewed. Resuming the prep runs the OCR step again, which picks it up. OpenCV decodes the file and Pillow is the second try (a GIF is not read by every OpenCV build; of an animation the first frame is read).
An image neither can read (counted as `error.undecodable`, its file name is printed) is never OCR-ed and blocks the prep the same way until it is rejected or removed.

Several bulks at once: the admin trigger of `ingest_auto_prep` takes an optional body `{bulk_id, limit, name}` and those of
`ingest_find_duplicates_tier_b`, `ingest_text_filter` and `ingest_promote` take `{bulk_id}` only, and `/admin/batches` has a Start bulk form; `/ingestion` has a bulk selector
(`GET/POST /api/ingestion/bulks`, `POST /api/ingestion/bulks/{id}/merge`, `bulk_id` on the review endpoints). Merge needs two
open bulks at the same stage with no job running on either and neither bulk's advisory lock held (busy: 409). A duplicate pair across two bulks shows in both reviews and one
decision settles it for both (decisions are intentionally not scoped to the selected bulk: single-owner tool). Guards: one
stage-level job per bulk (partial unique index `ix_batch_runs_one_stage_job_per_bulk` on `batch_runs(bulk_id)` for
`STAGE_LEVEL_KINDS`) plus an advisory lock for the untracked file-moving scripts; the per-kind rule stays, so only one
`ingest_auto_prep` (and one OCR/embeddings run) at a time. Every bulk has a companion `batch_runs` row of kind `ingestion_bulk`
(completed, invisible to Admin) for the metrics and absorption foreign keys. See `docs/batches/use-cases/ingestion.md`.

Most jobs are idempotent (clear and rebuild). `rebuild_duplicates` is also idempotent as of
2026-07-25 — it inserts incrementally into a persistent, migration-managed `tmp_duplicates` table
(`ON CONFLICT DO NOTHING`) rather than dropping and recreating it every run.

**Full re-run (re-process all images):**
Do NOT clear the `ocr_texts` table. Instead:
1. `python -m batch.reset_ocr_status --all` — resets processing status without touching OCR data.
2. `python -m batch.extract_text_from_memes` — re-processes all images, overwriting OCR per image.
This ensures OCR data is preserved if the run is interrupted.
