# A4 contributions on prod: acceptance on the staging stack

Status: open. Tasks 1-4 are built and reviewed (commits a8cacc02, 79cd076f, c752b408, 849f652a, 33bfd50f on branch
`worktree-a4-contributions-on-prod`). Task 5 needs a browser, two Google accounts and the staging stack, so it is the owner's. Never paste a
token or secret in chat; a line per item ("ok" or what you saw) is enough.

Prerequisites: staging rebuilt from this branch (`python -m tools.staging up`: it runs the new migration `e4b9c2d7a135` and the grants), signed in
as the bootstrap admin, a second Google account to invite (A2's People page), and for item 9 `contributions.daily_cap` lowered to 2 in the
staging settings override (restore it afterwards).

| # | Check | Result |
|---|-------|--------|
| 1 | As admin, invite the second Google account as **contributor** (People page); it signs in | open |
| 2 | As contributor, a meme page shows "Suggest a note" and "Suggest a flag", and the menu shows "My suggestions" | open |
| 3 | A plain **user** sees none of the three; opening `/my-suggestions` directly gives the not-found screen | open |
| 4 | Send a note: the dialog is prefilled with the live note, the counter shows 1..1000; after sending, "My suggestions" has one "Waiting" row | open |
| 5 | Send a different note for the same meme: the dialog says "You already suggested a note. Sending again replaces it."; afterwards one "Waiting" row and one "Replaced by a newer suggestion" row | open |
| 6 | Send the same text again: "Nothing changed." | open |
| 7 | Send a flag (reason Other without a comment is refused; comment over 300 characters is refused; Duplicate accepts a meme address or id; a Duplicate with an address that does not exist or is not active is refused with "That meme address is not valid."; a Duplicate without an address is refused) | open |
| 8 | Withdraw the flag: the row becomes "Withdrawn"; withdraw it again from a stale tab: "It was already settled." | open |
| 9 | With `daily_cap` = 2, the third send answers "Daily limit reached." | open |
| 10 | Hostile text (`<img src=x onerror=alert(1)>`, 10,000 characters, only spaces) as a note: shown escaped as text, refused, refused | open |
| 11 | As admin, `GET /api/contributions/mine` shows only the admin's own rows (not the contributor's) | open |
| 12 | `psql` as the app role: rows exist in `contributions`, none in other tables changed (`select kind, status, count(*) from contributions group by 1,2`) | open |
| 13 | `docker compose logs backend caddy` and `/metrics` contain no note text or comment | open |

## Automated results (controller)

- Backend `pytest`: 1546 pass. `tests/sync` + `tests/docs`: pass except the known CRLF checkout artifact. New Caddy container test passed on real Docker.
- Integration (test database only): whole `tests/integration/` root 2074 pass at Task 1; contribution repository incl. the two-session concurrency test (fails without the `IntegrityError` retry) pass.
- Web: `tsc -b` clean, `eslint src/ --max-warnings 0` clean, `vitest run` 148 files / 1764 tests pass. Android `testDebugUnitTest`: pass.

## Deferred minors (for the final review)

- Task 1: payload hash test has no literal sha256 vector; the pull has no size cap on the jsonb payload (A5 should guard at read time); settings read with defaults; two split partial unique indexes instead of one; `FLAG_REASON_TO_MARK_REASON` for non-duplicate reasons is a guess (A5 confirms).
- Task 2: the daily cap check is not locked (concurrent requests can overshoot by the number in flight); withdraw locks by id before the ownership check; `\r` is refused and zero-width-only text passes; a missing `duplicateOf` target answers `not_found`.
- Task 3: `recording_per_min` line re-indented in `settings.yaml`; no drift test for the error-code map; dev `context` reads the images repository in the router.
- Task 4: dialogs have `aria-modal` but no focus handling; `duplicateOf` equal to the current meme is only rejected by the server; withdraw reload resets to page 1; a failed list load has no retry; no `key={imageId}` on the buttons; the over-limit note counter has no explanatory text.
