# Review: guest access on prod (#342)

Spec: `docs/superpowers/specs/2026-12-29-guest-access-design.md`. Each of the eight plan tasks was reviewed on its own
(task 8, documentation, as part of the whole branch), then the whole branch once, then the fixes once.

## Fixed after the whole-branch review

- Guests got the owner's description note in `GET /api/images/meme/{id}`.
- One address could write about 3.4 million impression rows a day: separate guest recording budget (200 rows a minute).
- `GET /api/concepts/top-images`, an unindexed query, was charged as a cheap read: it now also charges the search limit.
- Unknown concept id and malformed cursor answered 500.
- Runbook: no quick way to close a site, missing `--allow-migrations`, two statements no longer true.
- A staging test pinning the Caddy config had not been updated for the new headers.

## Not fixed, accepted

- A revoked Android session browses as a guest until a `USER` route answers 401.
- Image file names stay visible to guests (the image route sends them in `Content-Disposition` anyway).
- Forged tokens cost a session lookup before the guest charge, as on `USER` routes before.
- Limits are per worker process (#139).

## Still open

- Cost of `top-images` on `general` is unmeasured; the runbook requires it before `general` opens.
- Likely 500s on guest routes for a facet without `:`, a malformed image id and a NUL in `q` (read from code, not
  verified).
- No global cap on guest recording across many addresses.
- No end-to-end run on local staging yet, and the web was not tried in a browser.
- The quick-close steps have not been run on a host.
- Small items: no retry control on the Similar tab after a 429; meme page side blocks stay quiet on a 429; the account
  menu keeps the old name after a session expires while only reading; visits to `/about` are not counted.
