# Runbook: first live rollout of the screenshot recut

Status: draft (written 2026-10-31, never run). Design: `docs/superpowers/specs/2026-10-17-screenshot-recut/2026-10-31-rollout-prep-design.md`.
Use case: `screenshot-recut.md`. Nothing here runs by itself: every step needs the owner's explicit go-ahead, one environment at a
time, in this order: **general, then metal, then it**. Stop at the first failing step of an environment; do not start the next one.

The commands are PowerShell from the repo root unless a step says `Storage/`. `$py` is `.\.venv311\Scripts\python.exe`.

## The migrations

A behind environment receives these twenty-three in one `alembic upgrade head`, in this order. The popularity, saves and impressions migrations sit
between the recut ones. All twenty-three add tables, columns, constraints and indexes; the ingestion bulks one also backfills new rows and swaps one foreign key, and none rewrites an existing row.

1. `b8d4f1a6c935` R1: `image_cuts`, `stale` columns
2. `c5e2a9d7b140` M1: `process_events`
3. `d7a3b9e2c451` R3a: `image_cuts.failure_reason`
4. `a4f7c1e92b68` popularity: `images.popularity`, `popularity_absorptions`
5. `c8e2f5a1d093` popularity: the `adjustment` source
6. `e9c4a7b3d812` R6: the detected box on `image_cuts`
7. `d5b8e3a07c41` saves: `meme_saves`
8. `a2f6d8c3b715` S1: `meme_impressions`
9. `b4c9e1f7a028` S6: `search_not_found` and `meme_saves.search_history_id`
10. `d7a3b9c5e214` C1: `comics` and `comics_panels`, and the `comics_build` popularity source
11. `f3a8c1d6b952` C4: `comics_panels.kept`
12. `a9d3e6b1c847` C9: `comics_candidates` and `comics_candidate_images`
13. `b7e2d4a9c615` ALG-7: search indexes on `tags` (`upper(value)`, trigram on `value`, `(key, value)`; about 11 s of blocked tag writes per million rows)
14. `c4f8a1d7e925` batch progress reporting: `batch_runs.progress` (nullable JSONB column, metadata-only add)
15. `e8b3c6a1d742` ingestion Tier B text filter: `tmp_duplicates.tier_b_auto_kept_run` (nullable UUID column, metadata-only add, plus a partial index that is empty until the first apply)
16. `b7d2e9a4c316` ingestion bulks: `ingestion_bulks` table, `batch_runs.bulk_id`, one bulk backfilled per ingestion run and per run id an image references (new rows only), and the `images.ingestion_batch_id` foreign key moved to `ingestion_bulks` (a brief lock on `images` while the constraint is validated)
17. `c5e8a1f3d920` auth identity: `users`, `user_identities`, `invites` and `auth_sessions` (new, empty tables; written only by the prod backend, so they stay empty on dev until a pull mirrors `users`)
18. `d3a7f2c9b814` auth audit (A2): `auth_audit` (new, empty table; written only by the prod backend, backed up, never synced)
19. `e4b9c2d7a135` contributions (A4): `contributions` (new, empty table with its CHECKs and partial unique indexes; written only by the prod backend, pulled to dev for owner review)
20. `f5c8a2d9e316` contribution decisions (A5): `contribution_decisions` (new, empty table with two CHECKs and no foreign key; written on prod only by the promote's `sync_writer`, the backend only reads it)
21. `a7c3e1f9b2d4` concept looks: `look_concepts`, `concept_looks`, `concept_decisions`, `concept_members`, `look_suggestions` and `look_suggestion_images` (new, empty tables; dev only for now)
22. `b3e8d1a6c927` guest access: `guest boolean not null default false` on `search_history` and `meme_impressions` (existing rows become `false`)
23. `c9d4f2a7b1e5` hidden memes: `hidden_images` (new, empty table with a partial unique index; written only by the prod backend, pulled to dev)

`tools/rollout_preflight.py` reads the same chain from `Storage/alembic`; a test fails when this list and the chain differ.
Migrations 10 to 12 are the comics migrations; the comics-specific steps (what the build triggers, the smoke build, the
rollback limits) are in `comics-rollout.md`, which uses this runbook for the shared steps.

## Step 0: before anything

1. Run `tests/integration/` on `main` against the test database and read the result.
2. Find out which code each always-on backend runs. They start with `--reload`; if one runs from the main checkout, the merged code
   already serves against an unmigrated database, and the preflight's revision line shows the gap. Write the answer down here.
3. The read-only URL is set per environment in the first per-environment step below.

## Per environment (general, then metal, then it)

Replace `general` and port `5434` (metal 5432, it 5436) as needed.

0. **Set the read-only URL for this environment, every time** (the migration step's variable loading overwrites it, so a value
   left over from the previous environment would point the preflight at the wrong database; the report's `target` line shows
   host:port/database and warns when the port is another environment's). The value is never printed:
   `$env:DATABASE_URL_READONLY = (Select-String -Path environments\.env.general -Pattern '^DATABASE_URL_READONLY=').Line.Split('=',2)[1]`
1. **Preflight before.**
   `& $py -m tools.rollout_preflight --env general --backup-dir Storage\backups`
   Expect `NOT READY` only because of the twenty-two pending revisions (and `WARN` lines for the missing objects they create).
   Anything else that fails (a running batch job, no free space, an unwritable `BASE_PATH`) must be fixed first. A `started`
   `batch_runs` row names its kind and age; an old one whose process is gone is orphaned (check `/admin/batches` and the running
   Python processes) and must be closed by the owner before the upgrade. An open ingestion review run only warns; stay off `/ingestion`.
   *If this fails:* nothing changed; fix and rerun.
2. **Backup.** From `Storage/` (asks for the password):
   `pg_dump -h localhost -p 5434 -U ocr -Fc -f ./backups/ocrdb-YYYY-MM-DD-general.dump ocrdb`
   then `pg_restore --list ./backups/ocrdb-YYYY-MM-DD-general.dump | Select-Object -First 5` and note
   `(Get-Item ./backups/ocrdb-YYYY-MM-DD-general.dump).Length`. Record the revision from the preflight in your notes.
   *If this fails:* nothing changed; do not continue without a listed dump.
3. **Quiet the writers.** No batch job running (the preflight checked it), nobody on `/duplicates`, `/ingestion` or `/admin/recut`.
   The backend's own scheduler also writes (for example `build_statistics` hourly): do the upgrade away from a tick, or stop that
   backend until step 6, because the DDL needs exclusive locks on `images` and other tables.
4. **Upgrade.** From `Storage/`, with that environment's variables loaded as in CLAUDE.md ("Database migrations"): `alembic upgrade head`.
   *If this fails midway:* `Storage/alembic/env.py` runs the whole upgrade in one transaction, so a failure rolls all twenty-two
   back and the database stays at the starting revision; read the error and rerun the preflight to confirm. Never edit `alembic_version` by hand.
5. **Preflight after.** Same command as step 1. Expect `READY` and `at head b3e8d1a6c927`.
6. **Restart the backend** of that environment on matching code. Where an image is used, rebuild it first: it now needs Pillow,
   `batch/utils/{__init__,recut_cut,file_hash}.py` and write access to `BASE_PATH`. Smoke test:
   `/api/diagnostics/health`, `/api/images?limit=1`, `GET /api/admin/batches/metrics?process=recut`, and `/admin/batches` showing
   all four metric panels.
   *If the smoke test fails and nothing new was written:* `alembic downgrade` to the revision noted in step 2 (the downgrades drop
   what was added; `c8e2f5a1d093` refuses once an `adjustment` popularity row exists; `d7a3b9c5e214` refuses once a `comics_build` popularity row exists, and its downgrade drops the comics tables, including the records of built comics). If that fails, restore the dump.
   *If anything fails after the app wrote new data:* restore the dump of that environment only; the cost is the writes since the backup.

## First recut pass (general only)

`detect_recut_crops --limit 500`, then `recut_pipeline`, then review a few dozen cuts on `/admin/recut`. Two things have never run
for real and are watched: the `refresh_recut_cuts` GPU steps (OCR, descriptions), and the box-adjust UI in a real browser (a tall
and a wide image, touch). *If a `recut_pipeline` step fails:* trigger it again; each step selects only what is still waiting.

## What to record afterwards

The first live numbers, from read-only queries: the approve rate by confidence band (the R7 table), and the `ingest_tier_*` and
`library_duplicates` panels once `/ingestion` and `/duplicates` have been used. Then decide scheduling (see `screenshot-recut.md`).
