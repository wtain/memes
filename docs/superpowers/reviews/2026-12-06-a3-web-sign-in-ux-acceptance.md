# A3 web sign-in UX: acceptance on the staging stack

Status: open. Tasks 1-5 are built and reviewed (commits eff6e0b8, 5d3d789a, 4272edbb, d749f208, fdf839d4, c82a8c9a on branch
`worktree-a3-web-sign-in`). Task 6 needs a browser, a Google account and the staging stack, so it is the owner's. Never paste a token or
secret in chat; a line per item ("ok" or what you saw) is enough.

Prerequisites: staging rebuilt from this branch (`python -m tools.staging up`), a private browser window on `https://<lan-ip>:18443/`.

| # | Check | Result |
|---|-------|--------|
| 1 | Signed out, guest access closed (the default): redirected to `/signin`, no app content flashes | open |
| 2 | Deep link `/memes/<id>` signs in and returns to it | open |
| 3 | An uninvited Google account shows "This account is not invited." and stays signed out | open |
| 4 | The invited account lands in the app; the menu shows its name and role | open |
| 5 | Sign out ends on `/signin`; the Back button shows no private page | open |
| 6 | With the backend service stopped (the edge keeps serving the web build) the page says "Can't reach the server"; "Try again" works after starting it again | open |
| 7 | Guest access (`deploy/staging/README.md`, "Guest access"; it replaced the removed `browse` mode, #342): signed out, the app shows with a "Sign in" link | open |
| 8 | A shared meme link still opens the image-only page | open |

## Automated results (controller)

- Backend `pytest`: 1464 pass. Android `testDebugUnitTest`: pass (after the fixture fix, 5d3d789a).
- Web: `tsc -b` clean, `eslint src/ --max-warnings 0` clean, `vitest run` 143 files / 1690 tests pass, `VITE_STAGE=prod vite build` ok.
- Known unrelated: `tests/sync/test_prod_host.py::test_no_crlf_in_any_deliverable` fails on this Windows checkout (working copy CRLF, index LF).

## Deferred minors (for the final review)

- Task 3: the 401 watcher reuses an in-flight `me` request (narrow race); `authFetch` reads the build stage while `AuthProvider` reads the context stage.
- Task 4: weak `waitFor` in the failed-state route test; a brief button flash on `/signin` while `me` loads; with guest access on a 401 does not redirect (intended; `browse` was removed by #342).
- Task 5: Escape does not return focus to the menu button; one test title overclaims; the staging README hardcodes the default port.
