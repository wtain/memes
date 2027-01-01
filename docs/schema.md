# Database Schema

`Storage/models.py` is the source of truth for columns, types, indexes and constraints; the migrations are in
`Storage/alembic/versions/`. This page holds what is hard to see there: what each table is for and how long
its rows live. Columns are deliberately not listed. `tests/docs/test_schema_doc.py` fails when a table is added or removed
without updating this page.

Related pages: [image-status.md](./image-status.md) (values of `images.status`),
[image-derived-data.md](./image-derived-data.md) (what hangs off an image and how a recut copies it),
[sync-registry.md](./sync-registry.md) (which tables move between dev and prod),
[data-flow.md](./data-flow.md) (which signals feed which features).

## Rules that hold across tables

- **Deleting an image cascades** to its derived data. Logs that must outlive images have **no foreign key** to `images`:
  `popularity_absorptions`, `meme_saves`, `meme_impressions`, `process_events` and `contributions`. `image_cuts` and `comics`
  keep their rows and set the image id to NULL.
- **Logs without a foreign key to `search_history`** (`meme_saves`, `meme_impressions`, `search_not_found`) survive clearing
  the search history.
- **Append-only:** `popularity_absorptions`, `meme_saves`, `search_not_found`, `meme_impressions`, `process_events`,
  `auth_audit`. The one exception is `popularity_absorptions.reversed_by_id`.
- **Image pairs are stored once**, as (smaller id, larger id): `tmp_duplicates` and `duplicate_decisions`.
- **Stale rows:** `ocr_texts`, `image_descriptions`, `tags` and `ocr_lemmas` have a `stale` flag, set on rows copied to a
  recut cut until the owning job rewrites them.
- **Vector sizes** differ by model (CLIP 512, sentence embeddings 1024, OCR text 384, meme profile 1024). Vectors from
  different models never share a table, even when the size matches.

## Images and ingestion

| Table | What it holds | Lifecycle and notes |
|---|---|---|
| `images` | One row per registered image file | `filename` is bare, resolved against `BASE_PATH`. `popularity` is a cache of the absorption tree |
| `image_extras` | `flagged`, `flagged_reason`, `remarks` | At most one row per image. Flagged images are left out of search and jobs |
| `image_processing_status` | Which pipeline step has run on an image | Lets jobs skip processed images |
| `image_metrics` | OCR timing per image | Written by text extraction |
| `processing_errors` | Failures of pipeline stages | Several rows per image |
| `ingestion_bulks` | One batch of new images moving through ingestion | Several can be open at once. `images.ingestion_batch_id` points here |

## Text, embeddings and tags

| Table | What it holds | Lifecycle and notes |
|---|---|---|
| `ocr_texts` | One row per detected text region | Reprocessing overwrites per image; do not clear the table first |
| `ocr_lemmas` | Lemma index of the OCR text | Smart search and duplicate corroboration |
| `ocr_text_embeddings` | Sentence embedding of the OCR text | Only for images classified `text_heavy` |
| `image_classifications` | Classifier results, currently `text_heavy` | One row per image and classifier |
| `embeddings` | CLIP vector of the image | Similarity and duplicate search |
| `image_descriptions` | LLM description per image and prompt | Incremental; unique per (image, prompt) |
| `image_description_embeddings` | Embedding of a description | Used by `/similar?source=description` only |
| `image_description_feedback` | Approve or reject of a description | Rejected descriptions are excluded from search, similarity and tagging |
| `description_lemmas` | Lemma index of a description | Keyed by description, so rejection applies at query time |
| `description_notes` | Human note on an image | Its `*_built_at` columns tell the jobs when to re-index |
| `description_note_lemmas` | Lemma index of a note | |
| `description_note_embeddings` | Embedding of a note | |
| `tags` | (key, value, source) per image | Sources: `OCR`, `Ollama`, `Note`, `YOLO`, `CONCEPT`, `LOOK`. A job rebuilds only its own source |

## Duplicates and popularity

| Table | What it holds | Lifecycle and notes |
|---|---|---|
| `tmp_duplicates` | Candidate duplicate pairs with distance | Despite the name, persistent and migration-managed: inserts are incremental. Cleared only by `rebuild_duplicates --full`; carries the ingestion review markers |
| `tmp_clusters` | Cluster membership | Cleared and rebuilt by `clusterize` |
| `duplicate_decisions` | Human "not duplicates" decisions | Never wiped by a job |
| `popularity_absorptions` | A dropped duplicate's weight passing to the kept image, and reversals | The source of `images.popularity` |
| `meme_saves` | One row per save | |
| `meme_impressions` | One row per image returned in a results page | `guest` as in `search_history` |
| `search_not_found` | "I didn't find it" presses | One per search |

## Recut, comics and review metrics

| Table | What it holds | Lifecycle and notes |
|---|---|---|
| `image_cuts` | A proposal to replace a badly cropped image with a tighter cut | At most one live proposal per source |
| `comics` | A named, ordered group of images built into one tiled image | `draft` then `built` |
| `comics_panels` | The images of a comics, in order | Snapshot columns keep provenance after the image goes |
| `comics_candidates` | Suggested groups that may be one story | A dismissed or accepted group is not suggested again |
| `comics_candidate_images` | The images of a candidate | |
| `process_events` | Outcomes of review processes (proposed, kept, rejected) | Rates are computed at read time |

## Meme-from-text

| Table | What it holds | Lifecycle and notes |
|---|---|---|
| `meme_profiles` | What a meme conveys and when it works as a reply | Staleness is derived, not stored. Jobs never overwrite human-verified rows |
| `meme_profile_values` | Controlled-vocabulary values per axis | Validated in code against the taxonomy files |
| `meme_profile_situation_embeddings` | Embedding of the situation text | Re-embedded when the model changes |
| `meme_text_ratings` | The owner's grade of a reply-search result | One per (message hash, image) |

## Concepts

| Table | What it holds | Lifecycle and notes |
|---|---|---|
| `concepts` | A semantic concept | `concepts.embedding` is deprecated; centroids live on the sets |
| `concept_image_sets` | Reference images of a concept, with centroid | |
| `concept_images` | One reference image | |
| `concept_text_sets` | Phrases of a concept, with centroid | |
| `concept_texts` | One phrase | |
| `look_concepts` | A named template or subject built from looks | Separate from `concepts` above |
| `concept_looks` | One visually similar group of a concept: centre and two thresholds | Changes only when the owner applies a review |
| `concept_decisions` | Owner approve or reject of an image for a concept | Never wiped by a job |
| `concept_members` | Images of a concept with level `approved`, `sure` or `possible` | Rebuildable; `approved` and `sure` also become `LOOK` tags |
| `look_suggestions` | Groups proposed by `suggest_concept_looks` | Pending ones are replaced by each run; dismissed ones stay |
| `look_suggestion_images` | The images of a suggestion | |

## Search history, jobs and statistics

| Table | What it holds | Lifecycle and notes |
|---|---|---|
| `search_history` | Searches and reply-search messages (`kind`) | Holds the user's text; `guest` marks a signed-out visitor's row (prod only) |
| `search_history_tags` | Tag filters of a search | |
| `batch_runs` | One row per tracked job run | At most one `started` run per kind, and one stage job per ingestion bulk |
| `statistics_snapshots` | Precomputed numbers of the statistics page | |
| `trend_sources` | Configured news sources | |
| `trends_run_results` | Entity mention counts of a trends run | Belongs to a `batch_runs` row |

## Accounts and contributions

Accounts exist on prod. See [security/admin-permissions-todo.md](./security/admin-permissions-todo.md).

| Table | What it holds | Lifecycle and notes |
|---|---|---|
| `users` | One person per environment, with role and status | Email stored lower-cased |
| `user_identities` | Google account linked to a user | |
| `invites` | Registration invites | At most one open invite per email |
| `auth_sessions` | Login sessions | Only the token's hash is stored |
| `auth_audit` | People administration actions | No email, no free text |
| `contributions` | Suggestions made by readers on prod | Untrusted input; the payload never changes |
| `contribution_decisions` | The owner's accept or reject, made on dev | Ignored by prod if the row's hash differs |
| `hidden_images` | Takedowns made on prod: who hid which image, when and why | An open row (no `unhidden_at`) keeps the image off prod; rows are never deleted |
