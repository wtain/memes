# A unique index on `images.filename`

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

Goal: make the database refuse a second row with the same name, so a writer that forgets fails at the insert, with the name in the
message, instead of corrupting a later job.

Not a goal: renaming files, changing how names are chosen on a collision (`available_filename`, numeric suffix), or
case-insensitive uniqueness (open question 2).

## 2. Evidence (read-only queries, 2026-12-20)

| Env | `images` rows | Rows sharing an exact name | Case-insensitive duplicate names among non-rejected rows | Rejected rows |
|---|---|---|---|---|
| metal | 19,854 | 0 | 0 | 1 |
| general | 51,556 | 9 names, 18 rows (9 `rejected` + 9 `pending` of bulk `14fedd04`) | 0 | 4,403 |
| it | 3,137 | 0 | 0 | 0 |

- All 9 `general` pairs are a rejected row whose file is gone from disk plus a re-ingested file. Eight have the same `content_hash`
  (the same file coming back; hash dedup only treats `active` and open-bulk `pending` images as keepers, deliberately), one is a
  different image that shares the name.
- So only `general` needs a data fix before a unique index can be created, and it is the 9 rejected rows or the 9 pending rows.

## 3. Options

| Option | Index | For | Against |
|---|---|---|---|
| A (recommended) | unique on `filename`, all statuses | simplest rule: a name is taken while any row has it; `find_image_by_filename` can stay as the plain lookup (the rejected-namesake tolerance of #293 becomes dead code, remove it) | a rejected row keeps its name for ever, so a re-ingested file gets a `_1` suffix (what #293 already does) |
| B | unique on `filename` where `status <> 'rejected'` | rejected rows (4,403 on `general`) never hold a name; the 9 pairs need no cleanup | a rejected row changed back to another status can collide; `find_image_by_filename` keeps its tolerance for the rejected namesake; the "name is free after rejection" rule is one more thing every writer must know |
| C | unique on `lower(filename)` or on the sync `collision_key` (NFC + casefold) | also blocks names that collide on NTFS (dev) or ext4 (prod) | a bigger change (the lookup must use the same expression to hit the index); no case-only duplicate exists today |

Recommendation: A now. C is a follow-up if a case-only collision shows up (the sync manifest already leaves such names out with
`normalisation_collision`, so it is caught on the way to prod).

## 4. Design (option A)

1. **Data fix on `general`, before the migration.** Pick one, owner's choice (open question 1):
   - rename the 9 `rejected` rows (no file exists, so only the database changes), e.g. `<stem>.rejected-<first 8 of id><ext>`; or
   - rename the 9 `pending` rows and their files in `BASE_PATH` (the `_1` suffix rule).
   The first is cheaper and touches nothing on disk, at the cost of the tombstone no longer carrying its original name. Write it as
   a one-off, idempotent script with a dry run and a printed plan (the repo's convention for destructive maintenance); never inside
   the migration.
2. **Migration** (`Storage/alembic`): drop `ix_images_filename`, create `uq_images_filename` (unique btree on `filename`). The
   migration first checks for duplicates and aborts with the offending names and counts if any exist, so a non-clean environment
   fails with a message instead of a bare `UniqueViolation`. Same lookup speed as today (a unique btree is still a btree).
   `Storage/models.py`: `filename = Column(String, nullable=False, unique=True)` or an explicit `Index(..., unique=True)`.
3. **Writers** (audit, each must pick a name no row has, or fail clearly):
   - `repository/images.py` `register_image` (callers: `extract_text_from_memes` auto-register of an unregistered file,
     `ingest_hash_dedup`; the latter is done by #293). `extract_text_from_memes` registers a file that already sits in `BASE_PATH`, so
     it cannot rename; on a name conflict it should fail the file with the name, not the run (check against how it handles other
     per-file failures).
   - `batch/create_recut_cuts.py`, `Backend/app/services/recut_adjust_service.py`, `Backend/app/services/comics_build_service.py`
     (the last already checks the name against the table): same rule, via one shared helper
     `ImagesRepository.free_filename(dest_dir, wanted)` instead of three copies of the loop in #293.
   - `batch/utils/image_format_fix.py` and `ingest_validate_formats` rename files and rows: a rename can now conflict; use the same
     helper.
   - Anything that updates `images.filename` in SQL (grep before implementing; none found in `batch/`, `repository/`, `Backend/app/`
     on 2026-12-20 apart from the above).
4. **Simplify** `find_image_by_filename` back to `scalar_one_or_none` and delete `AmbiguousFilenameError` once the index is in (the
   database now guarantees it); keep the error text of the unique violation readable (see 6).
5. **Prod.** `images` is class D, promoted by id (`sync.promote`); prod holds a subset of dev's rows, and nothing is ever removed from
   prod (decision 27). The migration is the same on prod. Two cases need a ruling (open question 3): a row dev rejected after it was
   promoted stays on prod with its name, and `unregister_deleted_images` deletes rows on dev, freeing a name that prod still holds.
   A promotion that hits the index must end that image as skipped with a reason in the report, not abort the batch.

## 5. Tests

- Unit: the free-name helper (database taken, disk taken, both, long names).
- Integration (`tests/integration/`): the index exists and rejects a second row of the same name in every status combination;
  each writer in 3 picks a free name when a rejected row holds the name; the migration refuses to run on duplicates and names them.
- `tests/docs/`: `docs/schema.md` lists the index if it lists indexes (check).
- Sync: `tests/sync/` for the promotion skip on a unique violation, once the ruling in 4.5 is made.

## 6. Rollout

1. Owner picks the cleanup (open question 1); run the cleanup script on `general` (dry run first, read the plan).
2. Merge the code (shared helper, writers) before the migration, so no writer inserts a duplicate between the cleanup and the index.
3. Run the migration on metal, it, general (each is a separate database; the always-on backends need no restart for an index).
4. Prod: after dev, with the sync dry run read first (`docs/sync/`); the VPS migration runs with the release.
5. Then remove the #293 tolerance and `AmbiguousFilenameError` (a small PR).

## 7. Open questions

1. Cleanup on `general`: rename the 9 rejected rows (database only), or the 9 pending rows with their files?
2. Case-insensitive uniqueness now (option C) or later? Dev runs on NTFS, so a case-only duplicate would already misbehave on disk.
3. Prod: how should a promotion treat an image whose name a (dev-rejected or dev-deleted) prod row still holds: skip with a reason,
   or rename the incoming row?
4. Is the rejected row's original name worth keeping? If so, the tombstone rename in 4.1 should keep it in another column or in the
   script's printed plan only.
