# Runbook: Running the Ingestion Pipeline

Operational how-to for bringing a new batch of images from an inbox directory into the
active, searchable library. For the design rationale and decision log, see
`docs/superpowers/specs/2026-07-24-ingestion-pipeline-design.md` and
`docs/superpowers/specs/2026-07-25-duplicate-clustering-incremental-design.md`. This
document only covers *how to run it*, not why it's built this way.

All commands below run from the repo root, in the batch venv (`.venv311`), with
`DATABASE_URL` already set in the shell (see CLAUDE.md's Configuration section) and
`--env` set to whichever of `metal` / `general` / `it` you're ingesting into.

## TL;DR

Drop new images into `<BASE_PATH>\inbox\` for the target environment (see
[Where do new images go?](#where-do-new-images-go) below), then run in order:

```powershell
python -m batch.ingest_hash_dedup --env <env> --limit 300 --name my-bulk   # starts a bulk of the 300 oldest inbox files
python -m batch.ingest_validate_formats --env <env>
python -m batch.build_image_embeddings --env <env> --status pending --incremental
python -m batch.extract_text_from_memes --env <env> --status pending
python -m batch.build_ocr_lemmas --env <env> --status pending --incremental
python -m batch.classify_text_heavy --env <env> --status pending
python -m batch.build_ocr_text_embeddings --env <env> --status pending
python -m batch.ingest_find_duplicates --env <env> --tier tier_a
# → review Tier A at /ingestion, keep/reject, submit
python -m batch.ingest_find_duplicates --env <env> --tier tier_b
python -m batch.ingest_text_filter --env <env>   # optional dry run: report only, nothing changes
# → read the report, then: python -m batch.ingest_text_filter --env <env> --apply --plan-hash <hash>
# → review Tier B at /ingestion, keep/reject, submit
python -m batch.ingest_promote --env <env>
```

Every command works on one **bulk** (see [Bulks](#bulks)). With a single open bulk they find it on their own; with
several, add `--bulk-id <uuid>` to each of them (the `--status pending` jobs, `ingest_find_duplicates`,
`ingest_validate_formats`, `ingest_text_filter`, `ingest_promote`, `ingest_abort`). Without `--limit`,
`ingest_hash_dedup` takes the whole inbox as one bulk.

Then, separately, run the normal enrichment pipeline (tags, lemmas, descriptions,
concepts) — see [Does NOT cover](#does-not-cover). Full detail on each step, plus
prerequisites and status-checking, is below.

The first eight commands (hash dedup through Tier A find-duplicates) are also available as
one job, `ingest_auto_prep` (without `--bulk-id` it starts a new bulk; `--limit` and `--name` as above), and Tier B find-duplicates and promotion as
`ingest_find_duplicates_tier_b` and `ingest_promote`. All three are triggered from the Admin
page, so the whole flow can run without a terminal: see
[Running ingestion from the web UI](#running-ingestion-from-the-web-ui). None of the three is on
a schedule (`scheduler.jobs` deliberately excludes them): Tier B needs Tier A review finished,
and promotion needs Tier B review finished, so auto-running either risks acting on an unreviewed
queue. Only `ingest_abort` is shell-only.

## Bulks

Spec: `docs/superpowers/specs/2026-11-29-ingestion-bulks-design.md`. The inbox does not have to go through ingestion
as one unit. A **bulk** (table `ingestion_bulks`, one row per bulk: name, status `open`/`completed`/`aborted`/`merged`,
stage, stats) is a set of pending images that move through the stages together, with its own review queue, abort and
promote. Several bulks can be open at once at different stages: while bulk A waits for your review, bulk B can be prepped
and bulk C promoted. Aim for hundreds of images per bulk: Tier A compares the images of a bulk with each other, so the bulk
is the smallest sensible unit (there is no per-image stage).

- **Start a bulk.** Shell: `python -m batch.ingest_hash_dedup --env <env> --limit N --name <label>` takes the N oldest
  top-level inbox files (by modification time, then name) and registers the survivors as one new bulk; without
  `--limit` it takes the whole inbox, without `--name` the bulk is called `bulk-<date>-<n>`. Moving files out of the
  inbox is what claims them, so a second start sees only what is left. Web: the **Start bulk** form on
  **Admin → Batches** (limit, name), which triggers `ingest_auto_prep` (see below). A start that registers no image
  (empty inbox, or only exact duplicates) keeps no bulk. A start that fails after registering some images (a file
  move error half way) keeps its bulk **open**: resume it, or abort it to move its files back to the inbox.
- **Several bulks, picking one.** Every bulk-level command and endpoint takes `--bulk-id` / `bulk_id`. Omitted with
  exactly one open bulk it means that bulk; omitted with several open bulks it fails (`bulk_required`, HTTP 409 from the
  API). On `/ingestion` a bulk selector lists the open bulks (name, stage, images, remaining to review, whether a job is
  running); the queue shown is the selected bulk's, chosen by that bulk's stage. `GET /api/ingestion/bulks` is the same
  list.
- **Add files to a bulk.** `ingest_hash_dedup --bulk-id <uuid>` (shell only) adds newly dropped files to an existing
  bulk, only while it is at `hash_dedup` or `format_validation`, before any duplicate discovery, and not while a tracked
  job (an Admin prep, Tier B, text filter, promote) runs on it. Past that, start a new bulk instead. `ingest_auto_prep
  --bulk-id` resumes a bulk without adding files. Exact-hash dedup compares against `active` images **and the `pending`
  images of every open bulk**, so two open bulks never register the same file; pending images left in a closed (aborted,
  merged, completed) bulk do not count, so a later copy of such a file is ingested normally.
- **Merge two bulks.** `POST /api/ingestion/bulks/{id}/merge {into}` folds the first into the second: both open, at the
  same stage (not `promoted`), no job running on either (a started run attached to the bulk) and neither busy (a shell
  job such as hash dedup or abort holding its lock: 409, try again). Images and stats move; review state survives
  because pairs are per image. The source bulk shows as `merged`. Review stays per bulk otherwise: two bulks at one
  stage are reviewed one after the other.
- **Cross-bulk duplicates.** Tier A and B compare a bulk's images against the active library **and the pending images
  of every other open bulk that has embeddings**. A pair split across two bulks shows in the review of **both**, and one
  decision settles the pair row for both (a text-filter settlement or its undo likewise). An image is promoted only with no
  unresolved pair left, whichever bulk the other member sits in, so a bulk can be held back by a pair found from another
  bulk. Review decisions are intentionally **not** scoped to the selected bulk (single-owner tool): the selector chooses
  what you see, not what a submit may touch.
- **Abort one bulk.** `python -m batch.ingest_abort --env <env> --bulk-id <uuid>` undoes that bulk only; other bulks'
  images and files are untouched. It refuses ("busy") while an `ingest_hash_dedup` run is in progress anywhere (both move
  files between the inbox and `BASE_PATH`) and while a tracked job runs on the bulk. Side effects across bulks: pair rows of other bulks' images that pointed at the
  deleted images go with them, and so do popularity edges (copies absorbed) into the aborted bulk's pending keepers,
  also for copies that other bulks dropped or rejected into such a keeper (the edge goes with the keeper by FK
  cascade; that copy's popularity is lost).
- **Enrichment lane (before promotion).** After OCR lemmas, `ingest_auto_prep` runs the steps of the setting
  `ingestion.enrichment_steps` (default `[build_tags_from_ocr]`) on the bulk's pending images, in parallel with review and
  not gating Tier A or promotion. A step without `--status pending` support is skipped and a failure never fails the prep.
  Descriptions and profiles stay after promotion (LLM time on images that may be rejected is wasted).
- **Post-promotion.** `ingest_post_promote` (Admin → Batches, manual) runs the steps of `ingestion.post_promotion_steps`
  (default `rebuild_duplicates`, `detect_recut_crops`, `description_pipeline`) on the active corpus, each self-tracked; a
  busy step is skipped and a failed step does not stop the others and the driver fails at the end. It takes no bulk and is a
  normal manual row on Admin → Batches (not tied to a bulk card). `ingestion.post_promotion_auto` (default `false`) makes `ingest_promote` start it itself, once,
  when it completed a bulk.
- **One job per kind at a time.** Heavy jobs keep their one-active-run-per-kind rule: bulk B's `ingest_auto_prep` waits
  (the trigger answers 409) while bulk A's `ingest_auto_prep` runs, but not while A waits for review, which is the long
  part. Parallelism is across stages. On top of that, one stage-level job per bulk (see Concurrency).

## Running ingestion from the web UI

The same flow with no terminal. Menu names are those of the web app's top bar. The Admin and
Cleanup groups exist on the dev stage only (they are hidden on prod).

0. **Several bulks:** on **Admin → Batches**, the **Start bulk** form (limit, name) takes the N oldest inbox files
   as a new bulk and runs `ingest_auto_prep` on it (step 2). The review steps below act on the bulk selected on
   `/ingestion`. On Admin → Batches a bulk dropdown appears next to the bulk-level rows whenever at least one bulk is open.
   For `ingest_auto_prep` it defaults to "New bulk"; pick a bulk to resume it. For `ingest_find_duplicates_tier_b`,
   `ingest_text_filter` and `ingest_promote` it has no default ("Choose a bulk"): **Run** stays disabled until you pick
   the bulk, so a click never acts on the newest bulk by accident. With no open bulk there is no dropdown.

1. **Get the files into the inbox.** Either use **Library → Upload** (`/upload`: drag and drop up
   to 50 images of at most 20 MB each, then upload; it writes into `<BASE_PATH>\inbox\` and
   answers `duplicate` for content already in the library), or copy files into the inbox by
   hand (see [Where do new images go?](#where-do-new-images-go)). The Android album sync feeds
   the same inbox.

2. **Prepare: run `ingest_auto_prep`.** Open **Admin → Batches** (`/admin`), find the row
   `ingest_auto_prep` (or use **Start bulk**), click **Run**, then click **Confirm?** within a few seconds (a first click
   only arms the button). The row's badge shows the latest run's status and the page refreshes
   itself while a run is `running`; the table below lists every run with its error text, if any.
   This one job does what the first eight commands do, in order: hash dedup, format validation,
   CLIP embeddings, OCR, OCR lemmas, text-heavy classification, OCR-text embeddings and the
   Tier A duplicate search, always on the `pending` images of one bulk (without a bulk it starts a new one).
   - OCR and embeddings are slow for a big batch. Wait for `ingest_auto_prep` to show
     `completed` before moving on.
   - If it shows `failed`, read the error in the runs table, fix the cause and click **Run**
     again with the bulk picked in its dropdown (left on "New bulk", Run starts another bulk): every step is safe to
     re-run. A resume starts at format validation and never takes more inbox files. From the shell:
     `python -m batch.ingest_auto_prep --env <env> --bulk-id <uuid>`.
   - If one of its steps is already running (for example you started `build_ocr_lemmas` from the
     same page), the job stops quietly without running Tier A. Wait for the other run to finish,
     then trigger `ingest_auto_prep` again.
   - Do **not** run the individual rows `build_image_embeddings`, `extract_text_from_memes`,
     `build_ocr_lemmas`, `classify_text_heavy` or `build_ocr_text_embeddings` to prepare a batch:
     from the Admin page they work on `active` images, not `pending` ones. There is also no
     separate button for hash dedup or format validation; `ingest_auto_prep` is the only web
     route to them.

3. **Review Tier A.** Open **Cleanup → Ingestion** (`/ingestion`) and pick the bulk in the selector if
   several are open. The header shows the bulk's stage; at `tier_a_review` the page lists Tier A clusters (near-identical to something).
   Keep or reject every pending member, then use a cluster's own Submit, or the floating
   **Submit all decisions** bar (click once, then **Confirm?**). Partial decisions are fine;
   undecided images stay `pending`. A page that says "No ingestion run is currently in progress"
   means no bulk is open (the UI still says "run" where it means bulk): step 2 has not registered anything yet.

4. **Find Tier B candidates.** Back on **Admin → Batches**, run `ingest_find_duplicates_tier_b`
   (Run, then Confirm?). When it completes, the bulk moves to `tier_b_review`.

   **Optional: settle clearly different pairs with `ingest_text_filter`.** Tier B's CLIP band
   (0.05-0.12) holds many pairs that are the same meme template but different memes. This job
   uses the OCR text to settle the clearly different ones so you never see them. On
   **Admin → Batches**, run `ingest_text_filter` (always a dry run from there: it changes nothing
   and writes a report under `Storage/ingestion-text-filter/<run id>/` with counts, a plan hash
   and a sample of the pairs it would settle). Read the sample. If it looks right, apply from the
   shell with the printed hash:
   ```powershell
   python -m batch.ingest_text_filter --env <env> --apply --plan-hash <hash>
   ```
   A pair is settled when both images have at least 3 OCR lemmas, their word overlap is
   below 0.2, and (where both have a text embedding) the text embeddings are not within 0.10.
   A pair at CLIP distance 0.10 or more is also settled when its text does not strongly agree
   (no usable text, or word overlap below 0.3): in earlier batches only 1.3% of images whose
   closest candidate was that far away were rejected. Pairs from the OCR-text probe and pairs with
   stale text are never settled. Only the judged pair is marked reviewed; no image is rejected or moved. To undo a run:
   `python -m batch.ingest_text_filter --env <env> --undo --run-id <run id>`. Skipping this step
   leaves Tier B exactly as it was; it is not part of `ingest_auto_prep` and not scheduled.

5. **Review Tier B.** Reload `/ingestion`: the same page now shows the Tier B queue, one card
   per image (OCR text is the main signal). Decide and submit as in step 3.

6. **Promote.** On **Admin → Batches**, pick the bulk in the `ingest_promote` row and run it. Promote needs Tier B
   discovery on the bulk first (step 4): a bulk before `tier_b_review` is refused (409, the bulk is unchanged). Every
   pending image with no unresolved candidate becomes `active`. If undecided images remain, the bulk stays open; review
   them on `/ingestion` and run `ingest_promote` again (re-running is a no-op for what is
   already resolved). With no open bulk the job shows `failed`, on purpose. A bulk with no pending image left is
   `completed`, one whose images were all rejected included.

7. **Follow-up jobs (all on Admin → Batches, all manual).** Ingestion stops at `active` with an
   embedding and OCR text. `ingest_post_promote` runs the three jobs below in one click (setting
   `ingestion.post_promotion_steps`), or run them one by one:
   - `description_pipeline` (tags from OCR, descriptions, tags from descriptions, meme
     profiles and their embeddings); descriptions are capped per run, so re-trigger until the
     backlog is empty.
   - optional: `rebuild_duplicates` (chains into `clusterize`) so the new images' duplicate
     relationships show in Explore → Duplicates.

**What you cannot do from the UI:** abandon a bulk (`python -m batch.ingest_abort --env <env> --bulk-id <uuid>`),
run hash dedup or format validation on their own, or apply a text-filter plan (shell only).

**More files.** New files do not have to wait for the open bulks: upload or copy them into the inbox and start another
bulk (**Start bulk**). Only while a bulk is still at `hash_dedup` or `format_validation` can you add them to it
(`ingest_auto_prep --bulk-id`). Past duplicate discovery a bulk is closed to new files, so no candidate can be found
for an image the review page would not show.

## Scope

### Covers

- **Stage 1 — hash dedup**: exact byte-identical duplicates, both within the new bulk and
  against the existing active library and the pending images of every bulk.
- **Stage 2 — embeddings + OCR, then Tier A review**: CLIP embeddings for the new images,
  OCR text, and human review of tight-threshold (thumbnail-level) near-duplicate candidates.
- **Stage 3 — Tier B review** (optionally preceded by `ingest_text_filter`, which settles clearly
  different pairs by OCR text): human review of loose-threshold near-duplicate candidates
  (same images, wider net) using OCR text as the primary signal.
- **Stage 4 — promotion**: flips images that cleared both tiers from `pending` to `active`.

After promotion, a promoted image has: a CLIP embedding, OCR text, and `status=active`.
That's the full extent of what ingestion guarantees.

### Does NOT cover

Ingestion does not run any of the downstream enrichment pipeline. These remain separate,
manually-invoked batch jobs that must be run afterward — same as for any other images —
to make newly-promoted images fully tagged/searchable:

- `description_pipeline` — the one admin-triggerable driver that runs the next five items
  and the meme-profile jobs (manual-trigger only, not scheduled; see CLAUDE.md)
- `build_tags_from_ocr` — rule-based tags from OCR text
- `build_image_descriptions` — LLM image descriptions (optional, expensive)
- `build_tags_from_descriptions` — rule-based tags from descriptions
- `build_concept_embeddings` — concept CLIP embeddings + mappings
- `build_bow`, `build_lemma_clusters`, `draft_concepts_from_clusters` — concept-discovery
  tooling
- `detect_entities_and_tag`, `tag_images_from_concepts`
- `trends_batch` — entirely separate subsystem, unrelated to image ingestion

None of these need ingestion-specific flags — they already default to (or explicitly
filter on) `status=active`, so a freshly-promoted image is picked up automatically the
next time you run the normal batch pipeline in its documented order (see CLAUDE.md's
"Batch pipeline" section). There is no single command that does this for you; run them
yourself once you're done promoting (from the web UI, `description_pipeline` on Admin → Batches
covers most of them in one click).

One thing ingestion *does* already take care of, so you don't need to redo it: the active
library's duplicate index (`tmp_duplicates`) already has full coverage for newly-promoted
images, since Tier A/B search used the same `k`/corpus logic a normal incremental
`rebuild_duplicates` run would use. You only need to run `clusterize.py` afterward if you
want these images' duplicate relationships to show up in the Explore → Duplicates browse
page — that page reads from `tmp_clusters`, which is a separate index rebuilt from
`tmp_duplicates` each time `clusterize.py` runs.

Likewise, `build_ocr_lemmas` (per-image lemma index that powers smart search, and, since
2026-09-19, the OCR-text duplicate-matching corroboration check — see
`docs/superpowers/specs/2026-09-19-ocr-lemma-overlap-corroboration.md`) is already run for
these images as part of Stage 2 below (step 6, before Tier A review), since Tier A/B's own
OCR-text probe needs it — you don't need to rerun it for freshly-promoted images either.

## Where do new images go?

`PATH_INGESTION_SOURCE` (the inbox) is a **subdirectory of `BASE_PATH`**, not a separate
top-level directory — each environment's `.env.<env>` sets it to `<BASE_PATH>\inbox`:

| Environment | Drop new images into            |
| ----------- | -------------------------------- |
| `metal`     | `...\MetalMemes\inbox\`          |
| `general`   | `...\Важные переговоры 2\inbox\` |
| `it`        | `...\ITmemes\inbox\`             |

(Exact `BASE_PATH` values live in `environments/.env.<env>` — gitignored, not reproduced
here.) Stage 1 (`ingest_hash_dedup`) is what moves survivors *out* of `inbox\` and into
`BASE_PATH` itself (the root, alongside every other active image) — until that script
runs, files just sit in `inbox\` untouched.

The shell route below is the same flow as the web one: steps 2-9 are exactly what
`ingest_auto_prep` chains, and steps 11 and 13 are the `ingest_find_duplicates_tier_b` and
`ingest_promote` buttons.

## Prerequisites (one-time per environment)

- `PATH_INGESTION_SOURCE` set in `environments/.env.<env>` and the directory created on
  disk (see table above).
- `content_hash` is backfilled for the existing active corpus (run
  `detect_file_duplicates.py --env <env>` once if you've never run it) — otherwise Stage
  1's cross-corpus hash check has nothing to compare new files against.

## Running a batch

The steps below are one bulk's flow. With several bulks open, add `--bulk-id <uuid>` to every command that takes it.

1. Drop new image files directly into `<BASE_PATH>\inbox\` (i.e. `PATH_INGESTION_SOURCE`;
   not a further subdirectory of it — Stage 1 only scans the top level).

2. **Stage 1 — hash dedup:**
   ```powershell
   python -m batch.ingest_hash_dedup --env <env> [--limit N] [--name <label>] [--bulk-id <uuid>]
   ```
   `--limit`/`--name` start a new bulk from the N oldest inbox files; `--bulk-id` adds files to an existing bulk
   (only at stage `hash_dedup` or `format_validation`). Exact-hash duplicates (in-bulk and cross-corpus) move to
   `<BASE_PATH>\inbox\duplicates\`. Survivors are registered as `pending` `Image` rows and
   moved into `BASE_PATH` itself — this is the step that actually leaves the inbox.
   Re-running without `--bulk-id` starts a new bulk from what is in the inbox (see Concurrency below).

3. **Validate/fix image formats:**
   ```powershell
   python -m batch.ingest_validate_formats --env <env>
   ```
   Fixes any file whose extension doesn't match its real content (renamed in place) and
   converts any WebP content to JPEG regardless of its current extension (original moved
   to `<BASE_PATH>\converted_originals\` for audit). An unreadable file is flagged via
   `ImageExtras` for human review instead of being touched. Safe to re-run.

4. **Embeddings for the new pending images:**
   ```powershell
   python -m batch.build_image_embeddings --env <env> --status pending --incremental
   ```

5. **OCR pre-pass** — run this *before* Tier A, not between the tiers (empirical finding:
   Tier A's "thumbnails alone are decisive" assumption doesn't hold for all memes, so both
   tiers need OCR text available for review — see Decision #10 in the design spec):
   ```powershell
   python -m batch.extract_text_from_memes --env <env> --status pending
   ```

6. **OCR-lemma index** — needed before either tier's find-duplicates step, so the OCR-text
   probe's lexical-overlap corroboration check (against `ocr_lemmas`) has coverage for these
   images; no ordering dependency on text-heavy classification, so it runs directly after OCR
   (see `docs/superpowers/specs/2026-09-19-ocr-lemma-overlap-corroboration.md`):
   ```powershell
   python -m batch.build_ocr_lemmas --env <env> --status pending --incremental
   ```
   `--status pending` requires `--incremental` — a full (non-incremental) reprocess
   unconditionally deletes the *entire* `ocr_lemmas` table, not just pending-status rows.

7. **Text-heavy classification** — needed before either tier reviews, so the review UI's
   `text_heavy` badge is populated for these images (purely additive metadata; doesn't
   affect matching itself):
   ```powershell
   python -m batch.classify_text_heavy --env <env> --status pending
   ```

8. **OCR-text embeddings** — needed before either tier's find-duplicates step, so
   text-heavy-vs-text-heavy pairs get OCR-text-based matching instead of losing coverage
   (see `docs/superpowers/specs/2026-09-18-text-embedding-duplicate-matching.md`):
   ```powershell
   python -m batch.build_ocr_text_embeddings --env <env> --status pending
   ```

9. **Tier A — tight-threshold candidates:**
   ```powershell
   python -m batch.ingest_find_duplicates --env <env> --tier tier_a
   ```

10. **Review Tier A** in the browser at `/ingestion` (use whichever origin is CORS-allowed
    for this environment's frontend — see `environments/Environments.md`; e.g. metal's LAN
    origin, not `127.0.0.1`, if that's what `.env.metal` declares). Keep/reject each pending
    member; submissions can be partial (not every cluster needs a decision in one pass). A
    "Submit all decisions" button submits every cluster with at least one decision in one
    request, instead of clicking each cluster's own Submit button individually.

11. **Tier B — loose-threshold candidates:**
    ```powershell
    python -m batch.ingest_find_duplicates --env <env> --tier tier_b
    ```

    **Optional, between 11 and 12:** `python -m batch.ingest_text_filter --env <env>` (dry run,
    then `--apply --plan-hash <hash>` after reading the report); see the optional step under
    step 4 of the web flow above.

12. **Review Tier B** on the same `/ingestion` page — it switches queues automatically based
    on the selected bulk's current stage.

13. **Promote:**
    ```powershell
    python -m batch.ingest_promote --env <env>
    ```
    Refused (`not_ready`) unless step 11 has run on the bulk (stage `tier_b_review`, or `promoted` after an earlier
    partial promote). Promotes every pending image with no remaining unresolved duplicate candidate in either
    tier's band. Marks the bulk `completed` only once zero pending images remain in it — otherwise it's safe and expected to re-run this later, after more review, as a
    no-op for anything already resolved.

14. **(Optional)** if you want the promoted images' duplicate relationships to appear in
    Explore → Duplicates right away:
    ```powershell
    python -m batch.rebuild_duplicates --env <env>
    ```
    `rebuild_duplicates` chains straight into `clusterize` when it finishes (matching the
    `move_flagged`→`unregister_deleted_images` chaining pattern) — pass `--no-chain` to run
    only the duplicate-candidate rebuild. Both are also independently admin-triggerable from
    `/admin/batches` as `rebuild_duplicates` and `clusterize`.

15. **Run the rest of the enrichment pipeline** (see "Does NOT cover" above and CLAUDE.md's
    Batch pipeline section for the full order) to tag, index, and describe the
    newly-active images.

## Checking status

- `GET /api/ingestion/bulks` — open bulks (`?include_closed=true` for history) with stage, counts and `job_running`.
- `GET /api/ingestion/run?bulk_id=` — one bulk's id/stage/name (404 if none open; `409 bulk_required` with several
  open bulks and no `bulk_id`).
- `GET /api/ingestion/pending?bulk_id=` — still-pending images in the bulk.
- `/statistics` page — corpus-wide pending/rejected counts.

## Handling a mistaken decision

- `POST /api/ingestion/images/{image_id}/undo-reject` reverts a rejected image back to
  `pending` and moves its file back from `BASE_PATH/rejected/`. This only works while the
  image is still `rejected` — undoing a "Keep" decision that later got promoted to `active`
  is out of scope; there is no built-in path to demote a promoted image. Undo-reject also
  reverses the popularity edge that was recorded at reject.

- `python -m batch.ingest_abort --env <env> [--bulk-id <uuid>]` abandons one bulk (the only open one when
  `--bulk-id` is omitted) instead of continuing it: it undoes every `pending`/`rejected` image the bulk registered
  (moves each file back to `PATH_INGESTION_SOURCE`, deletes its row — FK cascades clean up
  embeddings/OCR/tmp_duplicates automatically; popularity edges into surviving images are reversed) and marks the bulk `aborted`. Never touches already-`active` (promoted) images of the
  bulk or any image of another bulk. Can be run at any point before the bulk completes — right after Stage 1, mid-review,
  etc. See [Bulks](#bulks) for the cross-bulk side effects (pair rows and absorbed copies).

- **Abort doesn't undo a WebP conversion.** An image whose format step 3 fixed is restored
  under its *current* `filename` — for a converted WebP that's the new JPEG, not the
  original bytes. The original WebP stays in `<BASE_PATH>\converted_originals\` with no
  database record pointing at it, so an aborted, format-fixed image isn't returned to its
  exact original state; recover the original by hand from that directory if you need it.

## Concurrency

Several bulks can be open at once; there is no one-active-run-per-environment limit any more. Two layers keep jobs
from stepping on each other:

- **Per kind** (unchanged): the database allows one `started` run per job kind, so only one `ingest_auto_prep`,
  `ingest_promote`, `ingest_find_duplicates_tier_b`, `ingest_text_filter` or embeddings/OCR job runs at a time, whatever
  the bulk. A second bulk's prep waits (the trigger answers 409, the shell raises) while the first prep runs; it does not
  wait while the first bulk sits in review.
- **Per bulk**: one stage-level job at a time (`ingest_auto_prep`, `ingest_find_duplicates_tier_b`, `ingest_text_filter`,
  `ingest_promote`; a partial unique index on `batch_runs(bulk_id)`), and the untracked file-moving scripts
  `ingest_hash_dedup`, `ingest_validate_formats` and `ingest_abort` take a Postgres advisory lock keyed on the bulk id. A
  shell run of one of them therefore excludes a tracked job on the same bulk and the reverse: `ingest_promote` or
  `ingest_abort` against a bulk that a re-join is still moving stops with a "busy with another job, try again shortly"
  error. Different bulks do not exclude each other here. A merge takes both bulks' locks too (busy: 409, try again).
  `ingest_abort` and a hash dedup join also refuse while a tracked job is attached to the bulk (an Admin prep's
  embeddings/OCR children take no bulk lock).

Concurrent starts of `ingest_hash_dedup` are also serialised (advisory lock on the inbox), and `ingest_abort` takes the
same lock, so a second operator gets a clear "try again shortly" error instead of racing on `PATH_INGESTION_SOURCE` (an
abort moving files back while a start hashes the inbox would otherwise drop them into `duplicates/` with no image row).

## Applying the bulks migration (revision `b7d2e9a4c316`)

The ingestion bulks change ships with a migration that moves `images.ingestion_batch_id` from `batch_runs` to the new
`ingestion_bulks` table. The full recipe is Task 12 of `docs/superpowers/plans/2026-11-29-ingestion-bulks.md`; the rules:

- **Freeze ingestion** (no hash dedup, prep, Start bulk, promote or abort, shell or Admin) from the first environment's
  migration until the merge: the old code's `ingest_hash_dedup` moves a file into `BASE_PATH` and then fails on the new
  foreign key, leaving an orphan file.
- **Merge only after all three databases are migrated**: the new code reads `batch_runs.bulk_id` on every run load.
- **Nothing running while migrating**, and a lock timeout (`PGOPTIONS="-c lock_timeout=10s" alembic upgrade head` from
  `Storage/`): the upgrade is one transaction holding `batch_runs` while it waits for `images`.
- **Check** `ingestion_bulks` has as many rows as the distinct union of `ingestion` run ids and the run ids images reference.
- After the dev migrations the sync handshake (H10) reports `alembic_version_differs` until prod is released with this
  revision; that is expected.
- An old `ingestion` run that was `started` at migration time stays `started` in `batch_runs` for good. Harmless: nothing
  reads those rows any more (they are not in the batch registry) and the bulk with the same id carries the live status.

**Don't skip the embeddings step**: `ingest_find_duplicates.py`'s probe is an inner join against `embeddings`, so an
image with none is silently excluded from review entirely and could reach `ingest_promote.py` unreviewed. After adding
files to a bulk (`ingest_hash_dedup --bulk-id`), re-run steps 3-9 of "Running a batch" for it; all of them are safe to
re-run. The `--status pending` jobs without `--bulk-id` cover pending images of open bulks at stage `format_validation` or later,
never a bulk still at `hash_dedup` (run `ingest_validate_formats` first).

When using the `ingest_auto_prep` job, also don't start `build_ocr_lemmas`, `classify_text_heavy` or
`build_ocr_text_embeddings` (each is separately admin-triggerable) while it is in flight: those three write their own
run rows, and if one of them is already running the driver fails with `BatchAlreadyRunningError` instead of skipping
it. See `docs/batches/execution-model.md`.
