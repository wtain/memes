# A7b Android contributor actions: acceptance on a phone

Status: open. Tasks 1-5 are built and reviewed (commits 19593bc3, 8075f898, fc88392b, ce75bfa4, 619e1c11, a871e19c on branch
`worktree-a7b-android-contributor-actions`). Task 6 needs the phone, the staging stack and a contributor account, so it is the owner's.
It also covers the open A7a phone items (`owner-checklist.md` section 1): do those first. Never paste a token or secret in chat; a line per
item ("ok" or what you saw) is enough. **Nothing here may touch the live `it` library or its ingestion inbox**: uploads land in the staging
contributions inbox only.

Prerequisites: staging up from the merged A6 code (`python -m tools.staging up`), the phone on the same Wi-Fi with Caddy's CA installed, the
debug app built from this branch (`.\gradlew assembleDebug`, install the APK) pointed at the staging environment (`https://192.168.1.118:18443`),
two Google accounts: one invited as **contributor**, one as **user** (the controller gives the one-line `psql` insert for the staging
database; change a role from the web People page once A2 is merged).

| # | Check | Result |
|---|-------|--------|
| 1 | As contributor, open a meme: "Suggest a note" and "Suggest a flag" are shown. As **user**: they are not shown, and "My suggestions" is not in the side menu | open |
| 2 | Suggest a note: the counter runs to 1000, "Send suggestion" is disabled while empty, then "Suggestion sent."; the sheet closes. Reopen: it holds your text and says "Sending again replaces it." | open |
| 3 | Suggest a flag with reason "Other" and no comment: send is refused with the comment-required text. With reason "Duplicate" and a bad address: "That meme address is not valid." and nothing is sent. With a pasted meme page address or id: accepted | open |
| 4 | "My suggestions" lists the rows: kind label, "Waiting", Withdraw only on waiting note/flag rows; Withdraw makes it "Withdrawn" (after a reload) | open |
| 5 | After the dev review and a full promote (the A5 steps), the same list shows "Accepted" / "Not accepted" with the reviewer's comment, no Withdraw; the meme's note sheet no longer says "Sending again replaces it" but "Your last suggestion was reviewed..." | open |
| 6 | Open My suggestions, go Back, sign out from the side menu, then open My suggestions again (or sign in as the **user** account): no rows from the previous account are shown, no contributor actions | open |
| 7 | Demote the contributor to user in the staging database (or on the People page once A2 is merged; roles live on the staging stack, not the dev clone), then use the app without restarting: the next action answers with the fixed "not available" text and the contributor entries disappear after the capabilities refresh | open |
| 8 | Album sync to staging (prod stage, contributor signed in): "Sync now" uploads a few photos; they show in `/admin/contributions` on dev after a pull as `upload` rows; synced photos count as done on the phone | open |
| 9 | Album sync as the **user** account: nothing is sent, the screen and the notification say "Uploads are not available for your account." | open |
| 10 | Signed out (or after "Sign out" on the phone): sync says "Please sign in again." and does not retry by itself | open |
| 11 | Daily cap: lower `contributions.upload_daily_cap` on staging (e.g. 3), sync 5 photos: the run stops with "Daily upload limit reached. Try again tomorrow."; the next "Sync now" tries once more; no photo is marked rejected on the phone | open |
| 12 | A batch of more than 10 photos (or over 45 MiB) is split into several requests and all arrive; nothing is rejected | open |
| 13 | Dev environments (8081-8083): no sign-in, no contributor entries, album sync and "Upload individual files..." work as before | open |
| 14 | On staging (prod stage) the "Upload individual files..." entry is absent | open |
| 15 | Server unreachable (stop the staging backend): the unreachable screen offers "Try again" and "Change server"; Settings, About and Environments stay reachable | open |
| 16 | Logs of the staging backend and `/metrics` carry no note text, comment, email, file name or token (and `adb logcat` of the debug app shows none) | open |

## Automated results (controller)

- Android: `:app:testDebugUnitTest` 689 tests, 0 failures (one known flaky `EnvironmentViewModelTest` may need a rerun);
  `assembleDebug` and `compileDebugAndroidTestKotlin` pass. The 8 new Compose tests compile but have not been run on a device.

## Deferred minors (for the final fix wave)

- Task 1: five minors; Task 2: five minors (ledger).
- Task 3: error body in `detailCode` not closed; `already_decided` in the closed code set is admin-only.
- Task 4: "Show more"/Withdraw interleave, eager busy flags, sheet dismissed while sending loses a late error, stale context after a failed reload,
  unlabelled thumbnail, test gaps.
- Task 5: `upload()` default route, no `followRedirects(false)` on the sync upload client, one dead branch, unbounded error body read,
  shared 5-minute read timeout on the capabilities fetch.
