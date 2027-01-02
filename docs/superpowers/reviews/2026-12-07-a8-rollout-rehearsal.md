# A8 Task 5: the whole story on the staging stack, from an empty database

Status: open. Run 2026-12-12 to 2026-12-14 against `f3c4d5d5`; rows 6, 9 and the phone parts of 8, 11, 12 and 16 are left. Run by the owner (browser, phone, second and third Google accounts); the controller runs the privacy and backup parts. Written 2026-12-09 against main `de8b258d`.
Never paste a token, secret or note text in chat; a line per row ("ok" or what you saw) is enough. Read every dry-run report before its `--apply`.

**Why one run.** Each phase (A2-A7b) has its own acceptance checklist. They were written one at a time against a database that kept state from the one before. This run does the story once,
in order, from an **empty** database, the way the first week on the real VPS goes. Rows below name the per-phase checks they cover; when a row is `ok`, tick those in the phase documents too
(or just tell me and I will). It also covers what no phase could: the first sign-in with nobody invited yet, lockout recovery, and a backup restore.

**Accounts.** Owner Google account = admin (the bootstrap address). Account B = contributor. Account C = plain user. Account D = never invited. The debug app on the phone, pointed at staging
`https://<lan ip>:18443` (Caddy's root CA installed, see the A7a section of `owner-checklist.md`).

## 0. Start from nothing

`python -m tools.staging reset` deletes the staging volumes **and** `deploy/staging/env/staging.env` (it holds your Google web client id and secret: **copy the two Google lines and
`AUTH_STATE_SECRET` somewhere private first**; never into chat). Then:

```powershell
python -m tools.staging init --lan-ip <your lan ip>     # new staging.env; put the Google values back by hand (you edit the file, not me)
python -m tools.staging up
python -m tools.staging clone-dev                       # from a worktree: see "Running from a worktree" in deploy/staging/README.md
```

On the clone: migrate it with `alembic upgrade head` using `environments/.env.it.staging` (**never** `.env.it`), as in the A5 document. Then the dev backend and Vite on the clone for the review
part (A5 document, "Dev side of the staging pair": scheduler off, a free port, no `--reload`, stop it when done).

**First seed (before row 7, the corpus is empty).** In order, each a dry run then the printed apply: `python -m sync.files promote --env it --profile staging`,
then `python -m sync.promote --env it --profile staging --first-seed` (from a worktree add `--live-env-dir`). Then open the database for serving
(`deploy/staging/README.md`, "The sync profile": `provision.sh serving it` against the `db` container). A data promote needs a files report less than 2 hours old.

## Results

| # | Step | Covers | Result |
|---|------|--------|--------|
| 1 | **Lockout drill.** Put a *wrong* address in `AUTH_BOOTSTRAP_ADMIN_EMAIL` (a typo of yours), `up` the backend, sign in with the owner account: `/signin?error=not_invited`. Fix the value, restart the backend only (`docker compose ... up -d backend`): sign in works and you are admin. The recovery recipe for a case that does not fix itself is in `deploy/prod/README.md` | runbook section 7 | ok |
| 2 | Signed out on `https://<lan ip>:18443/`: redirected to `/signin` with no app content flashing; a deep link `/memes/<id>` signs in and returns to it; account D (never invited) sees "This account is not invited." and stays signed out | A3 1-3 | ok |
| 3 | The owner is admin: menu shows name and role (no email anywhere). **Empty `AUTH_BOOTSTRAP_ADMIN_EMAIL`** in staging.env and restart the backend: you are still admin after a new sign-in | A3 4, runbook 6.2 | ok |
| 4 | Phone: the debug app, environment staging: sign-in screen, owner signs in, drawer shows "(admin)" | A7a 1.1-1.2 | ok |
| 5 | People page: invite B as contributor and C as user (the sign-in sentence and link are shown); inviting an already registered email is refused with the fixed message; try to change or disable yourself: refused (`409 self`; with one admin `last_admin` cannot be reached live, the self check comes first, and the tests `test_self_and_last_admin_are_409` and `test_last_admin_cannot_be_demoted_or_disabled` pin it) | A2 1, 5-7 | ok (after finding 1) |
| 6 | C signs in: browse only. No suggest actions, no "My suggestions", `/my-suggestions` and `/admin/people` give the not-found screen | A4 3 | open (waits for account C) |
| 7 | B signs in: "Suggest a note", "Suggest a flag", "My suggestions". Note: dialog prefilled, counter 1..1000; a replacement ("Sending again replaces it", the first row "Replaced"); the same text again "Nothing changed."; a flag (rules in A4 check 7); withdraw it, and again from a stale tab ("It was already settled."); a hostile text shows escaped or is refused | A4 4-8, 10 | ok |
| 8 | B uploads from the web Upload page (3 pictures, one of them twice): accepted and duplicate answers, no error; then from the **phone** with album sync (a small album of 5 pictures, 2 the same as on the web): "N already on the server" appears, nothing is lost, the "trash synced photos" prompt is understood | A6, A7b sync | web ok (after findings 4, 5); phone open |
| 9 | B on the phone: suggest a note and a flag, My suggestions lists them; sign out and in with another account on the same phone: no capability of the previous person remains on screen | A7b | open (phone) |
| 10 | Pull, review, promote (A5 document steps 1-10, dev backend on the clone; the promote **without** `--limit-images`): note accepted with an edited text, flag rejected with a comment, an upload decided; one row opened in two tabs: a single decision | A5, A6 12-13 | ok |
| 11 | B sees "Accepted" / "Not accepted" with the reviewer's comment on web and phone; the accepted note's dialog no longer says "Sending again replaces it" | A5 9, A7b | web ok; phone open |
| 12 | Admin disables B: B's open web page's next call lands on `/signin`, the phone's next call returns to sign in; enable B, sign in again. Role change B to user and back: the phone's menu follows after a refresh without reinstalling | A2 2-4, A7b | web ok; phone open |
| 13 | Signed out in a private window: a shared meme link `/api/share/<id>` opens the image-only page ("Sign in to see more"). Then `auth.anonymous_access: browse` (staging override, restart the backend): the app shows with a "Sign in" link, contributor and admin features still hidden; set it back to `closed` | A3 7-8 | ok (see finding 11) |
| 14 | **Failure drills, reversible.** (a) Put a wrong host first in `STAGING_BACKEND_CORS`, restart the backend: "Sign in with Google" shows Google's `redirect_uri_mismatch` page and the app does not loop; restore the value. (b) Stop the backend container (the edge keeps serving the web build): "Can't reach the server", "Try again" works after starting it. (c) On the phone turn the staging host off (stop Caddy): sign-in and sync show a clear network message, nothing is marked failed forever | A3 6, runbook 7 | ok |
| 15 | **Memory under concurrent uploads** (A6 item 17): three distinct JPEGs of about 14.9 MiB, two then four parallel requests at the staging backend as B; note the peak memory of the backend container against its 768m limit and whether it was OOM-killed or restarted. If it is, say so: the remedy is in item 17 of the A6 document (four places, not two) | A6 17 | ok: peak 536 MiB of 768, no OOM, no restart; six requests all 200 |
| 16 | **Privacy** (controller): backend and caddy logs, `/metrics`, the people audit rows and the phone's logcat (you: `adb logcat -d` after the run) contain no email, token, note text, comment or file name | A2 8-9, A4 13, A6 14 | server side ok (only an id in a request path, the accepted exception of `docs/observability.md`); logcat open |
| 17 | **Backup and restore** (controller, after the story): back up the staging database the way `backup.sh` does, wipe the class P and Q rows, restore with `restore.sh`: sessions are gone (everyone signs in again), users, invites and contributions are back, and sign-in works | design, runbook | ok: 11 tables identical after wipe and restore, sessions gone, sign-in works; the bug-reports archive was not exercised |

## Findings

Anything that fails goes here with the exact message, and from there into the runbook or a fix wave.

1. **People page locked every row with the admin's display name** (row 5): the page matched "you" by name, so a second account with the same name could not be changed or disabled from the UI. **Fixed:** the server marks the caller's row (`isSelf`); re-check row 5 after `tools.staging up`.
2. **The debug app offers updates it cannot install** (row 4): a CI build artifact has `versionName` `dev-debug` (so any release looks newer) and `versionCode` = run number, while `android-release.yml` never sets `ANDROID_VERSION_CODE` (release APKs are `versionCode` 1), so Android refuses the downgrade with "App not installed". **Fixed:** the release workflow derives the version code from the tag (`AndroidClient/scripts/version_code.py`).
3. **Setup notes:** a fresh worktree needs `pnpm install --frozen-lockfile` before `tools.staging up`; `reset` creates a new Caddy root CA, so the phone must get it again (`export-ca`); never run `docker compose` in a shell that has an env file loaded (the shell values win over `--env-file`, here the backend got the clone's database URL).
4. **Upload page ignored a second selection until a reload** (row 8): `onFileInput` reset the input, which empties its live `FileList`, before React read it (any pending state, such as the last results, delayed the read). **Fixed** with a regression test.
5. **A WebP saved as `.jpg` is refused as "Not a supported image"** (row 8): refusing a content and extension mismatch is deliberate, but the text does not say why and such files are common. **Fixed** (owner's choice: accept under the real extension, with a note on the row). The same change fixes two-frame camera JPEGs (`MPO`), which were refused too.
6. **The tab title on the prod build read `Memes — %VITE_ENV_NAME%`**: neither the staging build nor `tools.prod_web` set the variable (dev gets it from the local env files). **Fixed:** the shared build step sets it.
7. **The checklist had no first-seed step**, so staging had no memes to work with at row 7. **Fixed** in section 0 above. **Fixed:** `provision.sh serving <env>` replaces the hand-typed
   `ALTER DATABASE` (it refuses without active images or with a missing index).
8. **After `tools.staging reset` the ssh tunnel fails with `No ED25519 host key is known`**: removing the old key is not enough, the new one must be added from the
   `host` container's `/etc/ssh/ssh_host_ed25519_key.pub`. **Fixed:** staging README.
9. **One `H5 capabilities:unreachable`** on a promote apply and on the doctor run after it, with the stack healthy; the next doctor run passed with nothing changed.
   Cause unknown (the tool dropped the underlying error). **Fixed, cause still open:** the
   report now names the kind of failure (`capabilities:unreachable:<error class>`), so a repeat can be diagnosed.
10. **`precondition failed: files_report` does not say why** (the report was older than 2 hours). **Fixed:** the message gives the reason and the command to run.
11. **A tab opened under `anonymous_access: browse` shows "Could not load this meme"** after the switch back to `closed`, until reloaded. Minor, accepted.
12. **`main` moved during the rehearsal** (dependency upgrades including SQLAlchemy and Alembic, sync tool refactors). **Open:** before the VPS rollout, rebuild staging from
    the current `main` and repeat a short pass: sign in, one upload, pull, review, promote, backup and restore.

