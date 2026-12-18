# A6 uploads on prod: acceptance on the staging stack

Status: open. Tasks 1-5 are built and reviewed (commits 86faf8dd, d2fa4f52, c4a587f3, 1d83a8aa, 6c7baaf6, 3aea92e4, 4ff5738a, ccb0a0cc, 17197cde,
c35ec364 on branch `worktree-a6-uploads-on-prod`). Task 6 needs the staging stack, a contributor account, a browser and the dev side of the
staging pair, so it is the owner's. Never paste a token or secret in chat; a line per item ("ok" or what you saw) is enough. Read every dry-run
report before its `--apply`. **Nothing here may touch the live `it` library or its ingestion inbox**: the pulled files go to
`deploy/staging/state/dev-contributions-inbox/` and nothing ingests that folder.

Prerequisites: staging rebuilt from this branch (`python -m tools.staging up`: compose volume `/data/contributions-inbox`, the gate at version 2,
`CONTRIBUTIONS_INBOX_DIR` in `staging.env`; if `up` reports the gate or the volume as missing, run `init` first as the README says). The A4 and A5
checks done (contributor account, dev side of the staging pair as described in `2026-12-06-a5-review-acceptance.md`, including the migrated clone,
the scheduler off and the safety lines: the dev backend is for `/admin/contributions` only, no `--reload`, stopped at the end). Prepare three
files in a scratch folder (not in the repo): two small different JPEGs (A, B), and one text file renamed `photo.jpg` (T). To see the limits work,
lower nothing: prod settings are 10 files and 45 MiB per request, 200 uploads per user and day, inbox caps 2000 files / 2048 MB.

Accept and Reject on an upload record a decision only: the file reaches the dev ingestion inbox with the pull whatever is decided, so a
rejected upload must also be rejected in the ingestion review (or removed from the inbox before ingestion).

| # | Check | Result |
|---|-------|--------|
| 1 | As contributor on the staging web, the menu shows "Upload"; as a plain **user** (or signed out) it does not, and typing `/upload` shows nothing like a form | open |
| 2 | On `/upload` the page says "Your upload goes to the owner for review." Pick A, B and T: A and B are reported as sent for review, T as "Not a supported image"; no file name from the server appears | open |
| 3 | Send A again: "already on the site" (a duplicate), no new row. Also send A and A in one go (the same file twice): one stored, one duplicate | open |
| 4 | In the staging inbox volume (`docker exec` into the backend or the host path of `CONTRIBUTIONS_INBOX_DIR`) there are exactly two files named `<uuid>.jpg` and no `.uploading` leftovers; in My suggestions the contributor sees two "Upload" rows with the file name and size, no Withdraw button; `POST /api/contributions/<id>/withdraw` for one answers `409 not_withdrawable` (devtools or curl with the session cookie) | open |
| 5 | Batching: pick 12 small images (copy A with a changed byte each, or any 12 distinct pictures): the page sends them as 2 requests (10 + 2) and shows all results | open |
| 6 | The daily cap: set `contributions.upload_daily_cap` to 2 in the staging settings override, restart the staging backend, upload a third distinct picture: a fixed "daily limit" message (429), nothing stored; restore the setting afterwards | open |
| 7 | `python -m sync.pull --env it --profile staging` **dry run**: the report names the contribution-inbox step, counts of files and bytes, no file names or digests; the gate-old check is not raised | open |
| 8 | `python -m sync.pull --env it --profile staging --apply --plan-hash <hash>`: the two files appear in `deploy/staging/state/dev-contributions-inbox/` as `contrib-<8 hex>-<12 hex>.jpg`; the prod copies are gone from the staging volume; the rows `contributions` (kind upload) are mirrored | open |
| 9 | A second pull (dry run, then apply) finds nothing to fetch and nothing to delete | open |
| 10 | Kill test: upload one more picture, start the pull apply and stop it halfway (Ctrl+C at the fetch, or kill the process); rerun the same command: exactly one copy in the dev folder, the prod file deleted once, no error. If the first run was already finished before you could stop it, say so | open |
| 11 | Ledger fail-closed: copy `Storage/sync-state/staging-it/contribution_inbox_ledger.json` aside, replace it with `{broken`, run the pull dry run: the report shows the attention check `contribution_inbox_ledger_unreadable` and plans no fetch; restore the file | open |
| 12 | Review on dev (the dev backend on the clone, as in A5): `/admin/contributions` lists the upload rows with the file name, size, sha256 and the sentence that the file is in the ingestion inbox (it may not have arrived yet); no image, no link, no final-text field; Accept one with a comment, Reject the other | open |
| 13 | `python -m sync.promote --env it --profile staging` (no `--limit-images`): the dry-run report lists `contribution_decisions` with 2 more rows; apply. The contributor's My suggestions then show "Accepted" and "Not accepted" with the reviewer's comment | open |
| 14 | Hostile bytes are never opened: check the tool reports and the two backends' logs and `/metrics` for any file name, digest, contribution id or email: none present (only counts and fixed codes; the outcome labels are `created`, `duplicate`, `refused`) | open |
| 15 | The edge limit: from the contributor's session send a body over 45 MiB to `/api/contributions/uploads` (for example `curl -F` with a 46 MiB file): the answer is a bare 413 with no JSON; and `/api/uploads` is still refused by the edge | open |
| 16 | On the dev side (not staging) `POST /api/contributions/uploads` answers `409 contributions_are_made_on_prod` and `/api/uploads` still works as before (the Android sync depends on it) | open |
| 17 | Memory under concurrent uploads (plan D7): prepare three distinct JPEGs of about 14.9 MiB each (one request just under the 45 MiB bound; the same three files in every request are fine, a duplicate is read into memory too), then from the contributor's session fire **two**, then **four**, such requests at the same time at the staging backend (`curl` in parallel with the session cookie, each `-F files=@...` three times). Meanwhile watch `docker stats` for the staging backend container and note the peak memory (limit `mem_limit 768m`, `/tmp` tmpfs 256m counts against it) and whether the container restarted or was OOM-killed (`docker inspect -f '{{.State.OOMKilled}} {{.RestartCount}}'`). If it does: either raise `BACKEND_MEM_LIMIT` of the environment, or lower the body limit in **all four places** (`contributions.upload_max_body_mb`, the edge's `max_size` in `snippets.caddy`, `CONTRIBUTIONS_UPLOAD_MAX_BODY_BYTES` in the web's `upload/batches.ts`, `PROD_MAX_BODY_BYTES` in the phone's `ProdBatch.kt`; `tests/sync/test_upload_bounds_coupling.py` fails when they differ), rebuild the web app and ship a new APK; never below 20 MiB plus 2 KiB (a 20 MiB photo must still fit one request, or album sync never finishes on it), and keep at least 1 file per request; or ask for a per-worker concurrency limit | open |

After the checks: empty `deploy/staging/state/dev-contributions-inbox/` by hand, restore any settings override and stop the dev backend on the
clone. Real-prod rollout order is in `deploy/prod/README.md` (re-run `setup-host.sh` on the VPS so the gate is at version 2 and the inbox
directory exists, set `CONTRIBUTIONS_INBOX_DIR`, then deploy the compose); until `setup-host.sh` is re-run, `sync.verify` reports
`gate_version_differs` (intended).

## Automated results (controller)

- Backend `pytest`: 1732 pass. Integration (test database only): 2133 pass, 4 skipped (one unrelated trends test fails when a run crosses UTC
  midnight). `tests/sync` + `tests/docs` + `tests/staging` + `tests/tools`: 1482 pass except the known CRLF checkout artifact.
- Docker: the edge container test (45 MiB boundary, `/api/uploads*` unmounted), the staging-host and ssh-host container checks (real FIFO swap,
  gate version 2, inbox verbs through the ssh verb key) and the Docker smoke test pass.
- Race tests with two real sessions (duplicate digest across workers: fails without the sorted per-digest locks; decide race for an upload).
- Web: `tsc -b` clean, `eslint src/ --max-warnings 0` clean, `vitest run` 153 files / 1829 tests pass. Android unit tests pass.
- Final whole-branch review: added item 17 (memory under concurrent 45 MiB uploads, plan D7) and the note above that a decision on an
  upload does not stop the file reaching the ingestion inbox; its fixes (upload page edge cases, a failed inbox listing as a dry-run check,
  docs) are in the commit after `5b99469a`.

## Deferred minors (for the final review)

- Task 1: no fsync before publish; no index on `payload->>'sha256'` (add an expression index with the next migration); `except Exception` in the
  duplicate lookup maps every failure to `duplicate_check_unavailable`; the bug-report edge limit `11MB` is SI (11,000,000 bytes) while its backend bound is MiB.
- Task 2: `delete-verified` has no limit on the number of pairs (the 64 MiB stdin cap only); `receive` opens the incoming tar without O_NONBLOCK.
- Task 3: `plan_report` lists the gate before loading the ledger; the ledger has no version field.
- Task 4: the "every name prod writes passes" test is hand-picked names; integration counts are whole-table (the stale "written twice" docs were fixed in the final wave).
- Task 5: the "File too large" prefix match stays string-based (now pinned by a test); the dev page's failure text lost the status. (The dropped-file, disabled-controls and `role=status` items were fixed in the final wave.)
