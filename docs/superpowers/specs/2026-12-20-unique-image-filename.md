# A unique index on `images.filename`, and one registrar for image names

Status: draft
Originates from: the `extract_text_from_memes` failure on `general` (bulk `14fedd04`, 2026-12-20), fixed at the symptom by PR #293
(`fix(ingest): duplicate image filenames crash extract_text_from_memes`).
Related: `docs/superpowers/specs/2026-11-29-ingestion-bulks-design.md`, `docs/sync/` (file promotion), `docs/image-status.md`.

## 1. Intent

The image file name is the identity of a file in `BASE_PATH` (one directory, flat), and several jobs map a file back to its row
by name (`find_image_by_filename`, used by `extract_text_from_memes` and `move_reference_duplicates`; the sync file manifest keys on
it too). Nothing in the database says a name belongs to one row: `images.filename` has a plain index (`ix_images_filename`), no
unique constraint. Each writer has to remember to pick a free name, and the one that did not (the ingestion registration, which only
looked at the disk) produced duplicate rows that crashed the OCR step.

Goals:
1. The database refuses a second row whose name is the same, **ignoring case**, so a writer that forgets fails at the insert, with the
   name in the message, instead of corrupting a later job.
2. One place decides names (the **image registrar**, section 4.3): every writer asks it for a free name or a rename, and the rule
   "on a collision, rename gracefully" lives once.

Not a goal: changing the suffix rule itself (`available_filename`, `name_1.ext`).

## 2. Evidence (read-only queries, 2026-12-20)

| Env | `images` rows | Rows sharing an exact name | Rows sharing a name ignoring case (all statuses) | Rejected rows |
|---|---|---|---|---|
| metal | 19,854 | 0 | 0 | 1 |
| general | 51,556 | 9 names, 18 rows (9 `rejected` + 9 `pending` of bulk `14fedd04`) | the same 9 names, no extra | 4,403 |
| it | 3,137 | 0 | 0 | 0 |

- All 9 `general` pairs are a rejected row whose **file is gone from disk** (checked: not in `BASE_PATH`, not in `rejected/`) plus a
  re-ingested file. Eight have the same `content_hash` (the same file coming back; hash dedup only treats `active` and open-bulk
  `pending` images as keepers, deliberately), one is a different image that shares the name.
- Going case-insensitive adds no new conflict today. Only `general` needs a data fix before the index can be created.

## 3. Decisions (owner, 2026-12-20)

| Question | Decision |
|---|---|
| Which index | Case-insensitive unique on all statuses (the more restrictive, so the safer one). |
| A name held on prod when dev promotes a same-named image | Rename the incoming image, through the registrar. |
| Is the original name of a rejected row worth keeping | No. |
| Cleanup of the 9 pairs on `general` | Option (b): rename the 9 `rejected` rows, database only; no file is touched (section 4.5). |

## 4. Design

### 4.1 The index

- Migration (`Storage/alembic`): drop `ix_images_filename`, create `uq_images_filename_ci`, a unique btree on the case-folded name.
  The expression must match what the application folds with. The sync file manifest already folds with `collision_key`
  (`unicodedata` NFC, then `casefold`, `sync/files/manifest.py`); Postgres `lower()` is not `casefold()` (for example `ß`), so use one
  rule everywhere: either an index on `lower(normalize(filename, NFC))` with the registrar folding the same way in Python, or the
  folded value in a generated column. To settle in the plan with a test over a table of tricky names; the sync manifest then keeps
  its own check as the second line.
- The migration first checks for duplicates and aborts naming them (counts, then the names), so a dirty environment fails with
  a message instead of a bare `UniqueViolation`.
- Lookups by name must use the same expression to hit the index: `find_image_by_filename` becomes `lower(normalize(filename)) = fold(:name)`
  and returns at most one row, so it is a plain `scalar_one_or_none` again. #293's tolerance of a rejected namesake and
  `AmbiguousFilenameError` are removed in the same change (the database now guarantees it).
- `Storage/models.py`: the explicit `Index(..., unique=True)` replaces `index=True` on the column.

### 4.2 Why a registrar and not three more copies of the loop

#293 puts the "free name" loop in `register_and_move_to_base_path`. The other writers each have their own way:

| Writer | Today |
|---|---|
| `repository/images.py` `register_image` (`extract_text_from_memes` auto-register, `ingest_hash_dedup`) | no check; #293 adds it in ingest only |
| `batch/create_recut_cuts.py`, `Backend/app/services/recut_adjust_service.py` | name from the cut file; no check seen |
| `Backend/app/services/comics_build_service.py` | checks content hash or name against the table |
| `batch/utils/image_format_fix.py`, `ingest_validate_formats` | rename files; collisions against the disk only |
| `sync.promote` (prod) | upsert by id; a same-named other row is a conflict (4.4) |

(Grep again before implementing: no SQL that sets `images.filename` was found in `batch/`, `repository/`, `Backend/app/` on 2026-12-20.)

### 4.3 The image registrar

A small service next to the repository (`repository/image_registry.py`, async, takes the session, never commits, like the other
repositories):

- `free_name(dest_dir, wanted) -> str`: the first of `wanted`, `stem_1.ext`, `stem_2.ext`, … that no row holds (folded comparison,
  any status) and that is not on disk in `dest_dir` (the existing `available_filename` rule, truncation included).
- `register(wanted, dest_dir, *, status, content_hash, ingestion_batch_id, ...) -> Image`: `free_name`, then the insert. Returns the
  row, whose `filename` is the final name; callers that move a file use it.
- `rename(image, wanted, dest_dir) -> str`: a collision-safe rename of the row; the caller moves the file (or the registrar does
  both when given the source path, so a file and its row cannot disagree).
- Races: two processes can both see a name free. The unique index is the arbiter; `register` catches the `UniqueViolation` for this
  index, takes the next suffix and retries (bounded), instead of failing the run. Hence "rename gracefully".
- A writer that has a file already in place and cannot move it (`extract_text_from_memes` registering a file found in `BASE_PATH`) asks
  for the row only; on a conflict it reports the name and skips that file, it does not fail the run.

All writers in 4.2 become thin callers; #293's loop in `ingest_hash_dedup` is replaced by `register`.

### 4.4 Prod and sync

`images` is class D, promoted by id; prod holds a subset of dev's rows, and nothing is ever removed from prod (decision 27). The
migration is the same on prod. The decision is that a promoted image whose name a prod row holds (a row dev rejected after it was
promoted, or one `unregister_deleted_images` deleted on dev) is **renamed on prod** through the registrar. That has consequences the
plan must settle before any code:
- the prod name then differs from the dev name for the same id. Everything that compares or keys on `filename` across stages
  (the verify digest, the file manifest and file promotion, `sync.files`, any report) must key on the id and the content hash, or map the
  name;
- the file is uploaded under the new name, so the rename happens in the promote plan (visible in the dry run report, with a count),
  not silently at apply time;
- a name swap between two images in one batch is a transient violation; apply orders or defers it.
These belong in `docs/sync/` and the epic's interfaces contract (`interfaces.md`), with `tests/sync/` coverage.

### 4.5 Cleanup of `general` (before the migration)

A one-off, idempotent script (`python -m batch.<name> --env general`, dry run by default, `--apply` to write; the repo's convention for
maintenance that changes data), not part of the migration:
- selects the `rejected` rows whose folded name is also held by another row (9 today);
- renames each to `<stem>.rejected-<first 8 hex of its id><ext>` (unique by construction, no file exists for a rejected row, so
  nothing on disk changes), and prints the plan: count, then old and new name per row;
- the row that keeps the name is the non-rejected one (its file is the one in `BASE_PATH`; a rejected row has no file); among rejected
  rows only, the oldest; a group with several non-rejected rows is reported and left alone; each update re-checks `status = 'rejected'`
  and the old name, so a stale plan changes nothing; implemented as `batch/rename_rejected_namesakes.py`;
- run on `general` only (metal and it have none), by the owner, with the dry run read first; it runs with the owner's database role,
  never an agent's.

## 5. Tests

- Unit: the folding (a table of tricky names), `free_name` (database taken, disk taken, both, case-only, long names).
- Integration (`tests/integration/`): the index rejects a case-only duplicate in every status combination; each writer in 4.2 gets a
  free name when a rejected row holds the name; a forced race (`UniqueViolation`) ends with the next suffix; the migration refuses to
  run on duplicates and names them.
- `tests/sync/`: a promotion into a held name renames the incoming image and reports it in the dry run.
- `tests/docs/`: the schema page lists the index if it lists indexes (check).

## 6. Rollout

1. Cleanup of `general` (4.5), dry run first, read the plan.
2. Merge the registrar and move the writers onto it, before the migration, so no writer inserts a duplicate between the cleanup and
   the index.
3. Migrate metal, it, general (separate databases; the always-on backends need no restart for an index).
4. Prod: the sync design for 4.4 first, then the VPS migration with the release, after a sync dry run read in full.
5. Remove #293's tolerance and `AmbiguousFilenameError` (part of the lookup change in 4.1).

## 7. Open questions

1. ~~Cleanup of the 9 pairs on `general`~~: decided, option (b) (section 3 and 4.5). Rejected as alternatives: renaming the pending rows and their
   files (a), deleting the rejected rows (c).
2. The exact fold (4.1): `lower(normalize(...))` versus a generated column, and whether Postgres `normalize()` is immutable on the
   production image version (verify on `pgvector/pgvector:pg18-trixie`).
3. The sync consequences of a renamed-on-prod image (4.4): which comparisons break, and whether the rename should instead be
   decided on dev, at promote time, so dev and prod keep the same name.
