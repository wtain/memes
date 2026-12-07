# A5 review on dev and sync: acceptance on the staging stack

Status: open. Tasks 1-4 are built and reviewed (commits 4e37bad5, 94db3730, 7e6e1c52, bee17d99, 13569663, 544b346b, 6e4b1c0a on branch
`worktree-a5-review-on-dev-and-sync`). Task 5 needs the staging stack, a contributor account and a browser, so it is the owner's. Never paste a
token or secret in chat; a line per item ("ok" or what you saw) is enough. Read every dry-run report before its `--apply`.

Prerequisites: staging rebuilt from this branch (`python -m tools.staging up`: it runs migration `f5c8a2d9e316` and the grants); the A4
checks done, so the contributor account has **three** pending suggestions (one note, one flag and one more note or flag, each on a different
meme) in `contributions`.

**Migrate the dev clone first.** `clone-dev` dumps the live dev `it` database, which is not at this branch's migration head, and
`tools.staging up` migrates only the staging prod database. Without this the review page answers 500 (no table) and the promote handshake
refuses (`alembic_version_differs`). From `Storage/`, load `environments/.env.it.staging` (the clone, owner role) and run `alembic upgrade
head`; confirm the clone is at `f5c8a2d9e316`. **Never run it with `.env.it`** (that is the live dev database). A stale `DATABASE_URL` left in the shell from an earlier load would point alembic at the live dev database: start from a fresh shell and echo the database name before running.

**Dev side of the staging pair (needs care).** The review page runs on a dev backend against the staging *clone* database:

- Start it for the owner only: `--env-file environments/.env.it.staging`, a port that is free in `environments/Environments.md` (not 8081-8083
  and not a staging port), `APP_STAGE` unset, and the scheduler off (`SCHEDULER__ENABLED=false` in the shell). The startup log must say
  `scheduler: starting 0 job(s)`. If it does not, **stop**: a scheduler against the clone would move files of the live `it` corpus.
- A Vite dev server on a free port with `VITE_BACKEND_API_URL` pointing at that backend.
- **Safety:** the `BASE_PATH` of `.env.it.staging` is the live `it` library (`deploy/staging/README.md`). Use this backend only for
  `/admin/contributions` and opening memes: no batch trigger from `/admin/batches`, no recut, comics or ingestion action (they write or move files
  there). Run uvicorn **without** `--reload`, and stop the backend right after step 11.
- The promote in step 8 must run **without** `--limit-images` (a capped run skips every global set, so it would ship no decision).

| # | Check | Result |
|---|-------|--------|
| 1 | `python -m sync.pull --env it --profile staging` dry run: the report lists `contributions` and `users` as mirrored and does not mention `contribution_decisions`; apply | open |
| 2 | Open `/admin/contributions` on the dev side: both rows are listed as pending, with the contributor's display name (no email anywhere) | open |
| 3 | The note row shows the current note, the proposal and a word diff; edit the "Final text", add a comment, Accept: the row shows "Accepted" | open |
| 4 | The dev clone's `description_notes` for that meme holds the **edited** text (`psql` on the clone, owner role) | open |
| 5 | The flag row: Reject with a comment: the row shows "Rejected"; the meme is not flagged | open |
| 6 | Open the third pending row in two browser tabs and press Accept in both: one decision row only; the second answer is the fixed "already decided" message | open |
| 7 | Before the promote, the contributor's My suggestions still show both rows as "Waiting" | open |
| 8 | `python -m sync.promote --env it --profile staging` (no `--limit-images`): the dry-run report lists `contribution_decisions` with 3 rows to add; apply | open |
| 9 | After the promote the contributor's My suggestions show "Accepted" and "Not accepted" with the reviewer's comment; the accepted note's meme dialog no longer says "Sending again replaces it" and sending the same proposal text again is accepted as a new suggestion (not "Nothing changed."; if the accepted final text equals the live note, the live-note check still answers "Nothing changed.", which is correct) | open |
| 10 | Pull again (dry run, read, apply): the decided rows are still decided on dev (the mirror-replace did not touch `contribution_decisions`) | open |
| 11 | As the contributor, withdraw a *new* pending row, pull, and open it on dev: it is greyed out and cannot be decided ("not pending"); the Withdraw button is hidden on a decided row; from the contributor's browser session call `POST /api/contributions/{id}/withdraw` for a decided row (devtools or curl with the session cookie): `409 not_pending` | open |
| 12 | On the prod-shaped stack (staging backend, `APP_STAGE=prod`) `GET /api/admin/contributions` answers 404 and the Admin menu has no Contributions entry | open |
| 13 | Logs of both backends and `/metrics` carry no note text, comment, email or contributor name | open |

## Automated results (controller)

- Backend `pytest`: 1609 pass (unit, 55 review tests). `tests/sync` + `tests/docs`: pass except the known CRLF checkout artifact.
- Integration (test database only): decisions migration, promote of decisions (idempotent, absent contribution shipped without error), pull leaves
  decisions alone, review service and routes incl. the two-session race (fails without insert-first/ON CONFLICT) and 12 hostile payload shapes.
- Web: `tsc -b` clean, `eslint src/ --max-warnings 0` clean, `vitest run` 151 files / 1792 tests pass.

## Deferred minors (for the final review)

- Task 1: `docs/sync/overview.md` counts were stale (updated in Task 5); `decision` and `payload_sha256` are varchar, not text (harmless).
- Task 2: `backend_api.md` wording "the write answers all carry it"; `decision_for` has an unexplained `populate_existing`.
- Task 3: `GET /contributors` is unpaged; the keyset rank can re-show a row decided between pages in `state=all`; the earlier-decision lateral has no index; a leftover one-iteration loop in a test.
- Task 4: `isDuplicate =item.kind` spacing slip; filters A to B to A during a pending "Show more" could append a stale page (narrow); the race test waits 20 ms for a negative assertion; the error-code parity test with the backend is by hand.
