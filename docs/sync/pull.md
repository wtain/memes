# `sync.pull`: pull reader activity, prod to dev

Design: `docs/superpowers/specs/2026-11-12-environment-data-sync/2026-11-12-p4-pull-reader-activity-design.md`. Flags and exit codes: [commands.md](commands.md). Classes: [docs/sync-registry.md](../sync-registry.md).

Copies what readers did on prod (the nine class P tables: `contributions`, `hidden_images`, `meme_impressions`, `meme_saves`, `meme_text_ratings`, `search_history`, `search_history_tags`, `search_not_found`, `users`; never the prod-only class Q tables) into dev's mirror of them,
and pulls bug-report files and contributors' uploads (the contribution inbox, auth A6). Prod is only read (as the `sync_r` role); the only things ever deleted on prod are a bug-report copy or an upload that was received and verified. Dev-made activity is disposable
and may be replaced by the mirror.

## Flow

1. Handshake H1 to H5 (H6 when bug reports are pulled); the dev side must be the write-capable `DATABASE_URL` (the read-only URL is refused) and its database must not carry a `memes.environment` marker.
   The alembic comparison (H10) is not run: the tool compares the columns of the nine tables and `images.id` instead. A differing `alembic_version` alone is a warning, since dev is usually one migration
   ahead during a release.
2. One prod `REPEATABLE READ READ ONLY` snapshot for all nine tables, the image id list and the ratings fingerprint.
3. Plan and report per table: `added`, `overwritten` (including dev-only rows the mirror discards), `unchanged`, `skipped_with_reason`, `left_behind` (rows kept on dev by the ratings rules). Plan hash is structural.
4. Apply (after typing `<env> <dev database>`): one dev transaction takes `SHARE ROW EXCLUSIVE` locks on the written tables (a 10 s lock timeout; exit 1 "retry" if a dev writer blocks it), deletes children first and
   copies in binary from prod's snapshot (text columns cut at `sync.pull.text_cap`, default 2000 characters). Large FK-less tables are truncated instead of deleted above `sync.pull.truncate_threshold`.
   `meme_impressions` gets its sequence moved past `max(id)`. A failure leaves dev unchanged.
5. `pull_state.json` is written right after the dev commit and updated after the bug-report step and after the contribution-inbox step (snapshot time, counts, ratings fingerprint,
   `bug_reports` and `contribution_inbox` outcomes; `contribution_inbox` is optional when reading, so state files written before A6 stay readable).
6. Bug reports: files older than 60 seconds, with allowed extensions and size caps (`sync.pull.bug_reports.*`), are fetched through the gate (`pull-list`, `pull-tar`), checked against their sha256, written to dev, and
   only then deleted on prod (`delete-verified`). `--skip-files` skips this step.
7. Contribution uploads (auth A6, `sync/pull/inbox.py`): only when the gate's handshake version is 2 or newer (an older gate: the step is
   `skipped` and the report carries the check `contribution_inbox_gate_old`). `pull-list inbox` lists files named `<contribution id>.<ext>`
   (the eight upload extensions) settled for 60 s; caps `sync.pull.contribution_inbox.{allowed_extensions, max_file_mb (20), max_files (2000),
   max_total_mb (2048)}`; any other name is an anomaly, never fetched and never deleted. `pull-tar inbox` streams each file into
   `<dev_dir>/.contribpull/` (a directory, which `ingest_hash_dedup` skips), checks its sha256 against the listing, fsyncs it and publishes it
   without clobbering as `contrib-<first 8 hex of the id>-<first 12 hex of the sha256>.<ext>`; then it is recorded in
   `contribution_inbox_ledger.json` (`{name: sha256}`, state directory), and only then `delete-verified inbox` sends every ledger entry.
   For the inbox the ledger entry alone authorises the prod delete (dev's ingestion moves files out of the inbox), a listed file whose sha256
   is in the ledger under any name is never fetched again, and an entry is dropped when the gate answers `deleted` or `missing`. A file that
   changed after the listing is kept on prod (`mismatch`) and pulled again as new bytes; with no answer at all (exit 1 and an empty stdout)
   the next pull sends the pairs again. Accepted window (D13): a pull killed after publishing a file but before its ledger entry was
   written, with an ingestion run before the rerun, fetches that file again (at worst its popularity is absorbed once more by
   `ingest_hash_dedup`). Stale temp files of the step (`.bugpull-*.tmp` in `.contribpull/`, left by a hard kill) are removed at the start of
   the next fetch; only regular files older than the run, never through a link.
   Target (`dev_dir`): tracked `sync.pull.contribution_inbox.dev_dir`, else the shell's `PATH_INGESTION_SOURCE` (dev's ingestion inbox), never
   `BASE_PATH` or a directory containing it. With `--profile staging` only the overlay's key (`deploy/staging/state/dev-contributions-inbox`);
   the guard against the live inbox is `check_profile_targets`, which reads the env files before anything is opened and refuses a key that
   overlaps the `BASE_PATH` or `PATH_INGESTION_SOURCE` of `environments/.env.it.staging` or of any live `.env.<env>` (the shell's values are
   dropped by then: a profiled run loads the staging dev file instead).
   The ledger: a missing file is an empty ledger, so a ledger lost outright cannot be told from a first run (known cost: the files whose prod
   delete was still open are fetched and published again). A ledger that exists but is unreadable (not JSON, not an object, or any entry that
   is not `<contribution id>.<ext>: <sha256>`) stops the step: `partial`, nothing fetched, nothing deleted, the file left untouched, and the
   report carries the check `contribution_inbox_ledger_unreadable` (exit 1 after the tables are committed). The owner then restores the file
   from a copy, or, after checking which listed uploads are already on dev, moves it aside (`Storage/sync-state/<env>/contribution_inbox_ledger.json`)
   and accepts the refetch of the open entries.
   In short: a run killed between the publish and the ledger write, or a deleted ledger, can fetch a file again, and the ingestion's
   dedup (`ingest_hash_dedup`) then adds one popularity absorption for that copy.
   A failed `pull-list inbox` (for instance a v2 gate whose inbox directory is missing on the VPS) does not stop the dry run: its report
   carries the attention check `contribution_inbox_listing_failed` (fixed detail, no path) and the other steps are planned as usual; the
   apply's inbox step then ends `partial` with nothing fetched or deleted (fix the directory with `setup-host.sh`).
   The report lists contribution ids (`contribution_inbox_to_fetch`, `contribution_inbox_to_delete_on_prod_after_verified_pull`), counts and
   byte totals, never file names, hashes or bodies; the plan flag `contribution_inbox` (on/off) is part of the plan hash. `--skip-files` skips
   this step too. The pulled bytes are never opened by the pull; the ingestion treats them as untrusted input.

## Ratings

`sync.pull.ratings_mode` is `skip` (default, while prod's ratings routes are off) or `mirror` (set together with turning those routes on). In `skip` the dev ratings table is untouched. In `mirror` a local ledger of
received keys (`ratings_ledger.json`, hashes only) decides what may be deleted on dev (only keys that were received from prod and are gone there); dev-made ratings are never deleted; rows for images missing on dev are skipped; any
rating deleted or overwritten on dev is first appended to `ratings_archive.jsonl`, the only file holding rating text (restore from it is manual).

## Guards (exit 3)

`empty_source` (prod has no class P rows but dev does; `--allow-empty-source`), `shrink:<table>` (a count below the previous pull's, or a drop over 50 % in the tables that can lose rows (by
"forget", or an account removed from `users`); `--allow-shrink TABLE`), `growth:<table>` and `row_ceiling:<table>` (growth beyond `sync.pull.max_growth_factor` and `min_growth_rows`, or over `sync.pull.max_rows_per_pull`; `--allow-growth`).
`dev_only_discarded:<table>` (the mirror deletes dev-only rows: refused over `sync.pull.max_dev_discard_rows` rows or `sync.pull.max_dev_discard_ratio` of the table's dev rows, and on
a first pull for any row; `--allow-dev-discard`; the per-table counts are in the report and in the confirmation prompt; the plan hash covers only whether it is tripped, never the count).
A lost `pull_state.json` makes the next pull a first pull. On resume of the bug-report step a ledger entry no longer authorises a delete on prod by itself: the dev file must still exist with the
listed sha256, otherwise it is pulled again first.

## Consumers of pulled text must sanitise (rule)

Everything pulled from prod is untrusted text typed by anonymous readers: search text, facets, not-found text, rating text, bug-report files (and contributors' uploads, untrusted bytes). Control characters are kept as they are so that the mirror equals prod's rows.
**Any code that prints, renders, exports or opens this text must strip control characters and neutralise spreadsheet formulas** (leading `=`, `+`, `-`, `@`, tab, carriage return), must not execute it and must not
interpolate it into SQL or a shell. `tools/discovery_report` already sanitises its output (P5a-T8); the evaluation export (`evaluation/ratings_job.py`, `python -m evaluation export-ratings`) is a consumer of rating text and
has not been reviewed against this rule. See [security.md](security.md).
