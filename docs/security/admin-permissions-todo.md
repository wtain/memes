# Permissions: roles, route verdicts and personal data

Living checklist of backend functionality and who may use it. Not a spec — no status/lifecycle; add
every new route to the tables below with its verdict. (The file keeps its old name, `admin-permissions-todo.md`, because other documents link to it.)

## The model in one screen (auth epic complete through A7b, 2026-12-09)

| Role | Gets | How someone becomes one |
|---|---|---|
| `anonymous` | the `ANON` routes only: sign-in, liveness, capabilities, image bytes and the share page; with `auth.anonymous_access: guest` also the `GUEST` routes (view and search, under guest limits) | nothing to do |
| `user` | browse and search | invited by an admin on the People page, signs in with the invited Google account |
| `contributor` | everything a user has plus suggestions: notes, flags, uploads, "My suggestions" | an admin sets the role |
| `admin` | everything above plus the people routes on prod | the bootstrap admin (`AUTH_BOOTSTRAP_ADMIN_EMAIL`, first sign-in only), or an admin promotes someone |

Decisions are made by the owner on **dev** (`/admin/contributions`, class D `contribution_decisions`, shipped to prod by `sync.promote`); prod never decides. Curation,
ingestion, batch jobs and everything else stays `DEV_ONLY`. Sign-in is invite-only: an email that was not invited is refused (`/signin?error=not_invited`).

## Not done (spec section 17, each its own future spec)

- **Self registration** (sign up without an invite: needs cross-worker rate limits, an approval queue or CAPTCHA, terms and account deletion).
- **Trusted power users** (a role between `contributor` and `admin` that decides contributions on prod, accepts its own notes, invites people).
- **Administration on prod** (ingestion review, duplicates, profiles and batch triggers on the VPS: changes the sync model at its root).
- Also open: a per-role rate limit shared across workers (issue #139) and retention for `search_history` (see Open items below).

## Current state (auth A1 and later, counts checked 2026-12-09)

Roles exist. Accounts are invite-only, signed in with Google, and ordered `anonymous < user < contributor
< admin` (`Backend/app/auth/roles.py`; design
`docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md`). Every route has one
verdict in `Backend/app/stage_policy.py` (`ROUTE_POLICY`): the minimum role it needs on prod (`ANON`,
`USER`, `CONTRIBUTOR`, `ADMIN`), `GUEST` (`USER`, or open to signed-out visitors too) or `DEV_ONLY`. A route without a verdict fails the prod import and
`Backend/tests/test_stage_policy.py` on dev (default deny).

- **Prod** (`APP_STAGE=prod`) enforces the verdicts: 44 of 132 routes are served (11 `ANON`, 14 `GUEST`, 5 `USER`,
  6 `CONTRIBUTOR`, 8 `ADMIN`; the 6 `CONTRIBUTOR` routes are `/api/contributions/*`, auth A4, uploads A6); the other 88 are `DEV_ONLY`, among
  them the owner's review of pulled contributions, `/api/admin/contributions/*` (auth A5). An anonymous caller below a
  verdict gets `401`, a signed-in caller below it `404`, and every `DEV_ONLY` route is `404` for everyone
  (its router is often not even imported). Cookie writes need an own `Origin` (`403`). `auth.anonymous_access:
  guest` opens the `GUEST` routes to signed-out visitors; the default, also in the prod overlays, is `closed`, and an
  environment is opened in its env file (`AUTH_ANONYMOUS_ACCESS`, `deploy/prod/README.md`, "Guest access: open and close"). Caddy refuses the dev-only
  prefixes and every `PUT`/`PATCH`/`DELETE` again at the edge. See `backend_api.md`, "Authentication and roles".
- **Dev** (the workstation, `APP_STAGE` unset) still enforces nothing: every request is made by a built-in
  admin, so anyone who can reach a dev backend port can call every route, including the admin ones below.
  The interim mitigation below is about dev only.

`environments/.env.*` (gitignored, per-environment) can configure LAN-facing origins
(`GENERAL.FRONTEND_ORIGIN` / `ALTERNATIVE_FRONTEND_ORIGIN` in `Backend/app/main.py`'s CORS setup) —
meaning a dev backend is not guaranteed to be reachable from localhost only. Origin restriction is a
browser-enforced CORS check, not a server-side authorization boundary.

The route inventory was rebuilt from the code; re-do it (`rg -n "@router\.(get|put|post|delete|patch)"
Backend/app/api`, or read `ROUTE_POLICY`) whenever a router changes. The **Prod** column is the verdict.

## Interim mitigation on dev (accepted for now, not a substitute for real controls)

Two layers, neither of which is real access control on its own:

1. **Nothing in the dev frontend hides these endpoints.** The pages `/admin`, `/admin/profiles`,
   `/ingestion` and `/upload` have links in the header navigation, and the curator panel is on every
   `MemePage`. Treat the UI as a convenience, not a barrier. (A `VITE_STAGE=prod` build hides them.)
2. **The batch-trigger allow-list is fixed, server-side code** (`batch/registry.py`, reading
   `environments/batch_registry.yaml`) — a caller can only ever trigger a registered script, with no way
   to supply an arbitrary module path or extra CLI arguments.

Anyone with network access to a dev backend port can trigger any registered batch job, edit meme
profiles and notes, flag and promote images, upload files, and read the pasted meme-from-text messages
in `search_history` and `meme_text_ratings` and the emails in `users` (see "Personal data" below). This
is accepted as a known gap for the workstation.

## Routes and their verdicts

Page names below are the frontend routes (`router.tsx`). The batch admin page is at `/admin` (the
"Admin" link; older docs call it `/admin/batches`).

### Admin only

All `DEV_ONLY`: not served on prod. When one of them ships to prod it gets an `ADMIN` (or `CONTRIBUTOR`) verdict.

| Route | Why | Called from |
|---|---|---|
| `POST /api/admin/batches/{batch_name}/run` | Starts a batch job against live data. The strongest guard needed | `/admin` |
| `GET /api/admin/batches/names` | Lists the registered jobs | `/admin` |
| `GET /api/admin/batches/runs` | Run history for all jobs | `/admin` |
| `GET /api/admin/batches/runs/{run_id}` | Run status and error detail | `/admin` |
| `GET /api/admin/profile-coverage` | Profile coverage counts and last runs of the profile jobs | `/admin/profiles` |
| `GET /api/admin/profile-coverage/images` | Keyset-paged image lists per coverage category | `/admin/profiles` |
| `PUT /api/meme-from-text/profiles/{image_id}` | Curator write: saves a profile as human-verified, embeds the situation | curator panel on `/memes/:id` |
| `POST /api/meme-from-text/profiles/{image_id}/confirm` | Curator write: marks a model profile verified | curator panel on `/memes/:id` |
| `DELETE /api/meme-from-text/profiles/{image_id}` | Curator write: deletes the profile and its failure row | curator panel on `/memes/:id` |
| `PUT /api/images/{image_id}/description-note` | Anyone can overwrite any image's note | `/memes/:id` |
| `DELETE /api/images/{image_id}/description-note` | Anyone can clear any image's note | `/memes/:id` |
| `PUT /api/images/{image_id}/descriptions/{prompt_key}/approve` | Description feedback; changes which descriptions feed search and tags | `/memes/:id` |
| `PUT /api/images/{image_id}/descriptions/{prompt_key}/reject` | Same, and deletes the image's Ollama tags | `/memes/:id` |
| `PUT /api/images/meme/{image_id}/mark_flagged` | Flags an image; `move_flagged` later moves the file out of the library | meme cards (the Flagged checkbox), the `/memes/:id` toggle and `/duplicates` (flags the losers of a resolved cluster) |
| `PUT /api/images/meme/{image_id}/unmark_flagged` | Reverses a flag | meme cards, the `/memes/:id` toggle and `/duplicates` (undo) |
| `PUT /api/images/meme/{image_id}/popularity` | Sets a meme's popularity by hand | `/memes/:id` |
| `POST /api/images/duplicates/clusters/{cluster_id}/dismiss` | Records duplicate decisions that hide candidate pairs | `/duplicates` |
| `POST /api/images/duplicates/pairs/undo-dismiss` | Reverses those decisions | `/duplicates` |
| `GET /api/ingestion/run` | State of the intake run | `/ingestion` |
| `GET /api/ingestion/pending` | Lists images not yet in the library | `/ingestion` |
| `GET /api/ingestion/clusters/{tier}` | Review queue, with OCR text per member | `/ingestion` |
| `GET /api/ingestion/review/tier_b` | Tier B review queue | `/ingestion` |
| `POST /api/ingestion/clusters/{tier}/resolve` | Reject or keep decisions; rejected images leave the library path | `/ingestion` |
| `POST /api/ingestion/images/{image_id}/undo-reject` | Reverses a rejection | `/ingestion` |
| `POST /api/uploads` | Writes image files into the intake directory (rate-limited per IP, which is not authorization) | `/upload` |
| `GET /api/ingestion/bulks`, `POST /api/ingestion/bulks`, `GET /api/ingestion/bulks/{bulk_id}`, `POST /api/ingestion/bulks/{bulk_id}/merge` | Ingestion bulks | `/ingestion`, `/admin` |
| `/api/comics*`, `/api/recut/*` | Comics building and screenshot recut review (writes files into the library) | `/admin/comics*`, `/admin/recut` |

### Personal data: restrict to the owner or admins

All `DEV_ONLY` (not served on prod).

| Route | Why | Called from |
|---|---|---|
| `GET /api/history` | Search history, which now also holds the meme-from-text messages the owner pasted (`?kind=meme_text`, text, parse, timings). Default `kind=search` is the old behaviour. Anyone can read all of it | no page today |
| `GET /api/admin/discovery/memes` | Discovery report, memes view (S7): memes that keep being re-dropped, with impression and save counts. No search text, but it is admin data | `/admin/discovery` |
| `GET /api/admin/discovery/queries` | Discovery report, queries view: normalised search text and facets of searches that found little, with times and clients. Anyone can read it | `/admin/discovery` |
| `GET /api/admin/discovery/misses` | Discovery report, misses view: search text of sessions that ended without a save. Same data as `GET /api/history`, aggregated | `/admin/discovery` |
| `GET /api/admin/contributions` | The owner's review queue (auth A5): pulled note and flag suggestions with their text, comments and the contributors' display names (no email), and upload rows (auth A6: file name, size, sha256; never the file) | `/admin/contributions` |
| `GET /api/admin/contributions/contributors` | Display names, prod status and pending counts of everyone with pulled suggestions | `/admin/contributions` |
| `POST /api/admin/contributions/{id}/decide` | Accepts (writes the description note or flags the meme; for an upload only the decision) or rejects a suggestion; the decision ships to prod with the next promote | `/admin/contributions` |
| `PUT /api/meme-from-text/ratings` | Writes a rating and the message text that goes with it | `/reply` |
| `GET /api/meme-from-text/ratings` | Returns the stored ratings for a message | `/reply` |
| `DELETE /api/meme-from-text/ratings` | Removes one rating | `/reply` |
| `DELETE /api/meme-from-text/ratings/text` | "Forget text": clears the stored text and the matching `search_history` rows. Anyone can erase them, or probe hashes | `/reply` |

Also note that `POST /api/meme-from-text/search` (`USER`, below) writes one `search_history` row per
fresh message unless `search.meme_from_text.query_log.enabled` is false, and `GET /api/images?q=`
writes a `search` row; the personal data is created by routes that look like plain reads.

**Accounts (auth A1).** `users` holds each account's email, display name and role; `user_identities` the
Google subject; `invites` invited emails; `auth_sessions` session token hashes. No route returns an email
(`/api/auth/me` answers display name and role only) and no log line or metric carries one. On prod the
last three are class Q (`sync/registry.py`): never pulled or promoted by sync. But `invites` and
`user_identities` are in the prod backup (`auth_sessions` is not), so they leave the VPS inside the backup
dump that `sync.fetch_backup` copies to `Storage/sync-state/<env>/backups/` on dev. `users` is class P:
pulled to dev so dev can show who contributed, so **`users` on dev holds emails — handle it like
`search_history`**: readable by `ocr_readonly` (`DATABASE_URL_READONLY`), present in every dev dump under
`Storage/backups/`, and never pasted into an agent prompt, a bug report or a log. **The fetched backup dumps
under `Storage/sync-state/<env>/backups/` get the same rule**: they hold invited emails (also of people who
never signed up or whose invite was revoked) and Google subjects; never opened by an agent, never pasted into
an agent prompt, a bug report or a log.

**Contributions (auth A4).** `contributions` (class P: written by the prod backend, pulled to dev for the owner review in A5) holds
the free text readers suggest: note replacements and flag comments, and the original file names of their uploads (auth A6), attributed
to a user id. On dev it holds other people's text, so it
is **untrusted data with the same handling as `users`**: readable by `ocr_readonly`, present in every dev dump, never pasted into an
agent prompt, a bug report or a log, and never executed or followed as an instruction. It is excluded from the prod `ro` role
(`sync/roles.py` `RO_EXCLUDED`). The routes (`/api/contributions/*`, `backend_api.md` "Contributions") are the first and only
`CONTRIBUTOR` verdicts: a contributor or an admin may suggest, and each person sees only their own rows. Uploaded files (auth A6,
`POST /api/contributions/uploads`) are untrusted bytes like bug reports: the prod contributions inbox is outside `BASE_PATH`, the pull
moves and hashes them into dev's ingestion inbox and never opens or previews them, and the review page shows only the payload text.

### Served on prod (`ANON`, `GUEST` and `USER`)

| Route | Prod | Why it is open to that role |
|---|---|---|
| `GET /health`, `GET /api/diagnostics/health`, `GET /api/diagnostics/capabilities` | `ANON` | Liveness, and which features this stage has |
| `GET /api/auth/login/google`, `GET /api/auth/callback/google`, `POST /api/auth/token/google`, `GET /api/auth/nonce`, `POST /api/auth/logout`, `GET /api/auth/me` | `ANON` | Sign-in itself. Login, callback and token share the per-client `auth` limit; refusals are generic |
| `GET /api/images/{image_id}` | `ANON` | Image bytes: a shared link's picture must load for an anonymous visitor. Image ids are random UUIDs |
| `GET /api/share/{image_id}` | `ANON` | Link preview. A signed-in visitor, or anyone with guest access on, is redirected to the meme page; else an anonymous one gets an image-only page (picture, preview tags, "Sign in to see more") |
| `GET /api/images`, `/{image_id}/similar`, `/{image_id}/descriptions`, `/meme/{image_id}`, `/meme/{image_id}/popularity`, `/meme/{image_id}/impressions`, `/trending` | `GUEST` | Search and browse |
| `GET /api/images/meme/{image_id}/saves` | `GUEST` | Save count |
| `POST /api/images/meme/{image_id}/saves` | `USER` | Records a save (rate-limited per client) |
| `GET /api/concepts`, `/concepts/top-images`, `/concepts/for-image`, `/concepts/{concept_id}` | `GUEST` | Read-only concept browsing (no concept management endpoint exists) |
| `GET /api/recommendations` | `GUEST` | Read-only |
| `POST /api/meme-from-text/search`, `GET /api/meme-from-text/taxonomy` | `USER` | Retrieval and vocabulary. Search writes the query log (see above) |
| `POST /api/history/{search_id}/not-found` | `USER` | "I didn't find it" report on a search (rate-limited) |
| `POST /api/telemetry/pageview` | `GUEST` | Page-visit beacon, a counter only (rate-limited) |
| `POST /api/bug-reports` | `USER` | Log upload from the Android client: `.txt`/`.log` only, size cap, rate-limited. A write: its files are untrusted data |

### Served on prod to contributors (`CONTRIBUTOR`)

The six routes of auth A4 and A6 (`Backend/app/api/contributions.py`, `backend_api.md` "Contributions"). A contributor or an admin may call them; a user gets `404`, an anonymous caller `401`.

| Route | Prod | Why it is contributor only |
|---|---|---|
| `GET /api/contributions/context/{image_id}` | `CONTRIBUTOR` | The caller's own pending note or flag on a meme (and its decision), so the dialogs know what "sending again" does |
| `GET /api/contributions/mine` | `CONTRIBUTOR` | The caller's own suggestions only; never another person's row |
| `POST /api/contributions/notes`, `/flags` | `CONTRIBUTOR` | Free text and flags that land in the owner's review queue; capped per day (`contributions.daily_cap`), text bounded |
| `POST /api/contributions/uploads` | `CONTRIBUTOR` | Untrusted bytes written to the contributions inbox (outside `BASE_PATH`), 10 files and 45 MiB per request, `contributions.upload_daily_cap` per day |
| `POST /api/contributions/{contribution_id}/withdraw` | `CONTRIBUTOR` | Withdraw the caller's own pending row; a decided row answers `409 not_pending` |

### Served on prod to admins (`ADMIN`)

The people routes of auth A2 (`Backend/app/api/people.py`, `backend_api.md` "People"). Not under `/api/admin*`, which stays dev-only.

| Route | Prod | Why it is admin only |
|---|---|---|
| `GET /api/people/users`, `GET /api/people/invites` | `ADMIN` | Lists every account and invite with the **email**. On dev they read the pulled `users` (dev has no admin check: handle that data like the Accounts note above) |
| `POST /api/people/invites`, `POST /api/people/invites/{id}/revoke` | `ADMIN` | Decides who may register, and as which role |
| `POST /api/people/users/{id}/role`, `/disable`, `/enable`, `/revoke-sessions` | `ADMIN` | Changes a person's role or access. The service refuses acting on yourself and removing the last active admin (row-locked) |

Every write adds one row to `auth_audit` (class Q, prod only): actor, action, target user, and a role name as detail, never an email,
name or id in free text. `people_actions_total{action}` counts them. On dev every `POST` answers `409 people_are_managed_on_prod`
(people are managed on prod; the next pull would overwrite a dev edit). An answer carries emails (admins only) but never a token hash
or a session id, and an email never reaches a log line or a metric label.

The takedown routes (#343, `Backend/app/api/hidden_images.py`, `backend_api.md` "Hidden memes"):

| Route | Prod | Why it is admin only |
|---|---|---|
| `POST /api/images/meme/{image_id}/hide`, `/unhide` | `ADMIN` | Takes a published meme off prod or puts it back. Nothing is deleted; `hidden_images` keeps who and when. On dev both answer `409 memes_are_hidden_on_prod` |
| `GET /api/hidden-images`, `GET /api/hidden-images/{image_id}/image` | `ADMIN` | The only places that still serve a hidden meme; the list carries the private note |

### Dev only, low risk

| Route | Why |
|---|---|
| `GET /api/diagnostics/statistics` | Corpus counts. `?live=true` recomputes and stores the snapshot (load) |
| `GET /api/images/meme/{image_id}/get_flagged`, `/api/images/flagged`, `/untagged`, `/no-ocr`, `/duplicates`, `/duplicates/clusters/{cluster_id}/similarity`, `/duplicates/decisions` | Review lists (reads only; their write counterparts are above) |
| `GET /api/trends/dates`, `/dates/{run_date}/runs`, `/dates/{run_date}/runs/latest`, `/runs/{run_id}`, `/history` | Read-only trends (sources are managed by a script) |
| `GET /api/meme-from-text/profiles/{image_id}` | Feeds the curator panel; exposes nothing the page does not show |

## Second routes to the same data

Closing the HTTP routes above does not close these:

- **`DATABASE_URL_READONLY`** (role `ocr_readonly`, in each `environments/.env.<environment>`): a
  `SELECT` grant on all tables and sequences, so it reads `search_history` (pasted messages),
  `meme_text_ratings` and `users` (emails) directly. Hand it out accordingly (see the section below). Its grants are
  tracked in `Storage/dev_roles.sql`; `python -m tools.dev_roles --env <env> --check` verifies them.
- **Database dumps in `Storage/backups/`**: full copies of every table, including both of the above.
  Untracked, but on the developer's disk and potentially copied elsewhere.
- **`evaluation/work/ratings-export/`** (git-ignored): `export_ratings` rewrites `current/` daily on
  `general`; `candidate-queries.json` there holds message text. `judgments-*.json` carry hashes and
  grades only.

## Open items

- **Forget button for unrated messages.** Unrated messages are logged but the Forget button only appears once a message has a rating; the API call works for any message.

- **Retention for `search_history`.** Nothing expires rows. The only controls are the manual
  "Forget text" action (one message at a time, meme-from-text rows only) and the
  `search.meme_from_text.query_log.enabled` switch, which stops new meme-from-text rows but keeps old
  ones. Decide a retention period or a prune job.
- **Hide meme-from-text rows from `/api/history` for non-owners?** Today `kind=meme_text` and
  `kind=all` are open to every caller. Decide whether they should be owner- or admin-only while
  `kind=search` stays open, or whether the whole route moves to the personal-data tier.
- **No UI reads the query log yet.** Decide who may see it before one is built.

(Extend this list as future admin-only functionality ships without its own permission model.)

## When a route ships to prod

Give it the lowest verdict that works and add it to the tables above: `USER` for anything a reader does (`GUEST` only when a signed-out visitor should have it too: no writes beyond what reading produces),
`CONTRIBUTOR` for adding content, `ADMIN` for curation, people and batch jobs. A dev-only route stays
`DEV_ONLY`. Never assume a `/api/admin/*` route is safe because of its name: the verdict is the guard, and
on dev there is none.

## Related: read-only DB credentials for agent/subagent use (2026-08-06)

A separate but adjacent gap: coding-agent subagents given live database access for verification
work had no restriction stopping them from running destructive statements — see CLAUDE.md's "Live
database access for agents" section for the incident (`EXPLAIN ANALYZE` on a `DELETE` executed for
real against the `general`/`it` databases) and the fix (a genuine `ocr_readonly` Postgres role,
`DATABASE_URL_READONLY` in each `environments/.env.<environment>`). This is a different threat model
than the endpoint list above — it's about what a coding assistant can do with credentials it's
handed, not what an unauthenticated HTTP caller can reach — but the same underlying principle
applies: don't assume a capability is safe to hand out just because the instructions say "read
only."
