# Auth and roles epic: owner checklist

Everything that needs the owner's hands or a phone, in one place. Do the open items at once when there is time, then tell the
controller the result of each (a line per item is enough: "ok" or what you saw). Updated 2026-12-06.

Legend: `[ ]` open, `[x]` done. Never paste a secret, a token or a Google client secret in chat.

## 1. Open now: A7a phone acceptance (staging, debug app)

Prerequisites: staging up (`python -m tools.staging up`), the phone on the same Wi-Fi, the debug app pointed at the staging
environment (`https://192.168.1.118:18443`), Caddy's CA installed on the phone.

- [ ] 1.1 **Account indicator.** Settings -> "Account" shows "Signed in as <name> (admin)" and a Sign out button. Tell me if the section is missing or
      hard to find (then it moves to the top of the side menu in A7b, plan task 2).
- [ ] 1.2 **Sign out and in again.** Sign out; the sign-in screen appears; sign in with the owner account; you are admin again.
- [ ] 1.3 **Uninvited account.** Sign in with a Google account that was never invited. Expected: "This account is not invited." and you stay signed out.
- [ ] 1.4 **Invited account.** Needs an invite for a second Google account. Until the people page exists (A2), tell the controller the address and
      it gives you the one-line `psql` insert for the staging database. Expected: that account signs in as **user** (Settings shows "(user)") and sees
      browse screens only.
- [ ] 1.5 **Dev environment.** Switch to a built-in dev environment (8081/8082/8083). Expected: no sign-in screen, no Account section, everything visible.
- [ ] 1.6 **Release app.** The release app (`android-v1.40.2`) signs in the same way as the debug app. If it fails with a generic Google error, the release
      key's SHA-1 is probably not registered as an Android client in Google; tell me and I give you the steps.
- [ ] 1.7 **Debug update.** In the debug app, About -> check for update; install the newer debug build once a newer one exists (the next release
      after the plans merge). Tell me if "App not installed" comes back (then connect the phone by USB so I can read the installer's reason).
- [ ] 1.8 **After 1.1-1.5: tell the controller "A7a ok"** (or what failed). It then checks the staging logs and metrics for tokens and emails, writes
      `docs/superpowers/reviews/2026-12-04-a7a-android-sign-in-acceptance.md` and updates the tracker row.

## 2. Open now: decisions for the owner

- [ ] 2.1 **Commit and push** the Gradle mirror fallback (`AndroidClient/settings.gradle.kts`), the seven plans, this checklist and the tracker update.
- [ ] 2.2 **Dependabot.** 20 open PRs. Green and low risk (patch or minor, all checks pass): #228 gradle wrapper, #226 mockk, #224 okhttp,
      #219 room, #221 packaging, #218 psycopg2-binary, #227 uvicorn. Need care: #222 pillow 12 -> 13 (a major, image code), #220 sqlalchemy 2.0 -> 2.1
      (the integration tests fail), #216 and #214 (frontend lint fails), #192 github-tag-action 6.2 -> 7 (runs in the Android release workflow, no checks).
      Older ones (#150-#188) pass only 3 checks. Say which group to merge; the controller merges and watches CI.
- [ ] 2.3 **Plan order.** Recommended: A3 (web sign-in) -> A2 (people page) -> A4 (contributions) -> A5 (review and sync) -> A6 (uploads) -> A7b (Android) -> A8
      (rollout). A2 moved after A3 because its page needs A3's sign-in state. Say if you want a different order or want A7b earlier.

## 3. Coming with each phase (the acceptance task at the end of each plan)

Each plan ends with an acceptance task that lists exactly what to try; the lines below are the summary. The controller appends the real results.

- [ ] A3 web sign-in (built; checklist in `docs/superpowers/reviews/2026-12-06-a3-web-sign-in-ux-acceptance.md`): signed-out visitor lands on the sign-in page, deep link returns after sign in, uninvited refused, sign out, "Can't reach the server" screen, share link image-only.
- [ ] A2 people page (built; checklist in `docs/superpowers/reviews/2026-12-06-a2-people-management-acceptance.md`): invite, role change, disable and enable, cannot demote yourself, audit rows without emails.
- [ ] A4 contributions (built; checklist in `docs/superpowers/reviews/2026-12-06-a4-contributions-acceptance.md`): suggest note and flag, replace, withdraw, daily cap, only own rows visible.
- [ ] A5 review (built; checklist in `docs/superpowers/reviews/2026-12-06-a5-review-acceptance.md`; needs a dev backend on the staging clone with the scheduler off): pull, accept with edited note, reject with comment, promote, contributor sees decisions, decided rows stay decided.
- [ ] A6 uploads (built; checklist in `docs/superpowers/reviews/2026-12-06-a6-uploads-acceptance.md`; needs the staging stack and the dev side of the pair like A5): contributor uploads, duplicates refused, pull brings files to the staging dev inbox folder and deletes the prod copy only after verification, review and decisions. Real prod rollout needs `setup-host.sh` re-run on the VPS (gate version 2, inbox directory) before the compose deploy.
- [ ] A7b Android (built; checklist in `docs/superpowers/reviews/2026-12-07-a7b-android-contributor-acceptance.md`; do the A7a items of section 1 in the same sitting): drawer account row, suggest actions, My suggestions, sync uploads as contributions, unreachable screen.
- [ ] A8 Linux host rehearsal on WSL2 (written; `docs/superpowers/reviews/2026-12-07-a8-linux-host-rehearsal.md`): `setup-host.sh`, sshd chroot, gate over Windows OpenSSH, backup timer, `install-web.sh`; nothing real is touched and the distro is destroyed at the end.
- [ ] A8 whole story on staging from an empty database (written; `docs/superpowers/reviews/2026-12-07-a8-rollout-rehearsal.md`): covers the open A2-A7b checklists in one run, lockout drill, failure drills, memory check, privacy, backup restore.
- [ ] A8 rollout: Google clients per environment (owner), VPS secrets (owner), release `it`, then `general`, then `metal`, a day apart.
