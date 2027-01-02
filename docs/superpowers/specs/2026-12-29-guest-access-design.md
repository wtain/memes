# Guest access on prod: view and search

Status: implementation

Plan: `docs/superpowers/plans/2026-12-29-guest-access.md`

Originates from: `2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md` (section 5), issue
[#342](https://github.com/wtain/memes/issues/342).

Related, separate work: [#343](https://github.com/wtain/memes/issues/343) (hide a published meme on prod),
[#344](https://github.com/wtain/memes/issues/344) (takedown contact address),
[#139](https://github.com/wtain/memes/issues/139) (limits across workers).

## Intent

A visitor who is not signed in can view and search all three prod sites, under tighter limits than signed-in users,
and their searches are recorded and marked as guest. Two motives: basic functionality for guests is useful in itself,
and public content may help with Google's "deceptive site" judgement of the domain (a bonus, not a success
criterion).

This reverses a product choice of the auth epic (invite-only). Accounts stay invite-only.

## Goals

- Guests browse and search `metal`, `general` and `it`.
- Each route a guest may call is named one by one; a new route stays closed until someone marks it.
- Guests are rate limited per address; signed-in users are not affected.
- Guest searches and impressions are stored with a `guest` mark; discovery reports leave them out by default.
- Search engines index the front page only.
- A short About page (English and Russian) says what is recorded.

## Non-goals

- Android guest mode: the app keeps requiring sign-in. No new APK is needed.
- A way to hide a published meme (#343). Merging and releasing do not wait for it; opening a site does (it, or a written and rehearsed one-image removal).
- A takedown address on the About page (#344). Until it is built, a visitor cannot reach the owner through the site.
- Terms of use or a formal privacy policy.
- Exact limits across the two gunicorn workers (#139), limits in Caddy, a paging depth cap.
- Self sign-up.

## Anti-goals

- A guest can write anything except a page view and the search and impression rows their reading produces.
- A signed-in user sees new limits or new friction.
- Guest or crawler traffic silently changes what the discovery reports say.

## Approaches

1. **A guest marking in `ROUTE_POLICY` (chosen).** A new verdict in the one list that controls access. One place for
   access and limits; default deny holds. Cost: the central gate changes and needs careful tests.
2. **A separate guest route list plus a per-route limit dependency.** Smaller change to the gate, but two places to
   keep in step, and a route can be opened without a limit.
3. **Limits in Caddy.** Exact limits across workers, but the proxy cannot verify a session (a fake cookie skips the
   guest limit) and it needs a custom Caddy build.

Rejected earlier: turning on the existing `browse` mode, which opens every `USER` route, including bug-report
uploads and saves.

## Design

### Access

- `ROUTE_POLICY` gets a verdict `GUEST`: minimum role `user` when guest access is off, open to anonymous callers
  under guest limits when it is on.
- `auth.anonymous_access` takes `closed` (default) or `guest`. `browse` is removed (nothing sets it outside tests);
  any other value is a startup error, as today.
- Releasing and opening are separate (owner's decision in the review of #347). The three `settings.<env>.prod.yaml` say
  `closed`; an environment is opened or closed only in its env file (`AUTH_ANONYMOUS_ACCESS`, passed by
  `deploy/prod/compose.yaml` to the backend as `AUTH__ANONYMOUS_ACCESS`, default `closed`) and a restart of the backend.
  An image from before this feature does not start with `guest`, so close before rolling back to one.
- `GUEST` routes:

  | Route | Note |
  |---|---|
  | `GET /api/images` | browse and search |
  | `GET /api/images/trending` | |
  | `GET /api/images/meme/{id}` | |
  | `GET /api/images/meme/{id}/popularity` | |
  | `GET /api/images/meme/{id}/saves` | count only; `POST` stays `USER` |
  | `GET /api/images/{id}/similar` | |
  | `GET /api/images/{id}/descriptions` | |
  | `GET /api/concepts`, `/for-image`, `/top-images`, `/{id}` | |
  | `GET /api/recommendations` | |
  | `GET /api/images/meme/{id}/impressions` | counts only; every meme page calls it |
  | `POST /api/telemetry/pageview` | existing telemetry limit applies too |

  Everything else keeps its verdict. In particular saves, bug reports, "not found" reports, meme-from-text,
  contributions and uploads need an account.
- On a `GUEST` route the gate always resolves the caller (ruling R9 does not apply). Without a token this costs no
  database query. A token that is expired, revoked or unknown is served as a guest, not refused: a 401 would leave
  a stale cookie failing every request. A failed session lookup stays 503.
- With guest access on, the share page treats an anonymous visitor as a browser user (redirect to the meme page),
  not the image-only page.
- The image bytes (`/api/images/{id}`) stay `ANON` and unlimited, as today: share pages and link previews need them. The
  route gives its database connection back before the file is sent.

### What a guest is not shown

- The note of a meme (`descriptionNote`). "Hidden" means the text is not returned, nothing more (owner's decision): guest
  search still matches note words, and tags derived from notes and `similar?source=description_note` reveal something of them.
- File names, which can hold personal details (owner's decision in the review of #347): `originalFileName` is null in every
  meme a `GUEST` route returns, and on prod the image route names the download `<image id><extension>` for every caller,
  because it is open and cannot tell who asks. A signed-in web or Android user still saves under the original name, which
  those clients take from the meme's JSON.
- Times of activity: `lastSavedAt` and `lastShownAt` are null.
- Rejected descriptions, review feedback and the model name (`modelUsed` is an empty string: the field is required).

A malformed image id or facet on these routes is a 422 and an unknown meme a 404, not a server error or an empty page.

### Capabilities

- `capabilities.auth` gets an optional boolean `guestAccess`.
- `anonymousAccess` keeps its schema and reports `closed` on prod, also when guest access is on. Installed Android
  builds treat any other value as "no sign-in needed", so this is what keeps them requiring sign-in. Dev keeps
  `browse`.
- `features` for an anonymous caller follow the effective verdicts (so `concepts` is true for a guest).

### Limits

All per client address, per worker process (the effective limit is up to twice the value), off on dev.

| Setting | Prod | Applies to |
|---|---|---|
| `abuse.guest_reads_per_min` | 90 | every guest request on a `GUEST` route (a meme page costs about four; opening its Similar and Stats tabs adds five, and every similar image shown one more) |
| `abuse.guest_search_per_min` | 20 | additionally, `GET /api/images` with a query or facets, per request (each result page counts); `GET /api/images/{id}/similar` with a `source` other than `image`; `GET /api/recommendations` with a text; `GET /api/concepts/top-images` (it compares every image with the concept's examples, without an index) |
| `abuse.guest_recording_per_min` | 200 | history and impression rows of guests together; over it the rows are skipped and the response is served |
| `abuse.guest_max_page_size` | 20 | a larger `limit` from a guest is silently lowered to this, on every paged `GUEST` route |

- Over a limit: 429 with `Retry-After: 60`, counted in the existing refusal metric with scopes `guest_read` and
  `guest_search`. A skipped recording counts there as `guest_recording`.
- The existing input caps (`max_q_chars`, `max_facets`, `max_facet_value_chars`) apply to guests as to everyone.
- The recording budget of guests is their own: they never use up `abuse.recording_per_min` of a signed-in user at the
  same address. `0` (the developer default) means no separate budget. Without it one address could add about 1,200 rows
  a minute per worker. Many addresses still add up.
- Because of the shared limit, opening a concept page counts as `search` in the guest metric.
- The Home page checks its example searches with up to four queries in a new tab; they count against the search
  limit.
- No depth cap: the cursor is made on the client side of the connection and can be forged.

### Recording and reports

- `search_history` and `meme_impressions` get `guest boolean not null default false` (one Alembic migration).
  "Guest" means no valid session on a prod request; dev rows are never guest. Every recording path on a `GUEST`
  route sets it (search, similar).
- The browse feed still writes no history row on prod (`history.record_browse`).
- `record=false` stays honoured for guests (the Home page uses it), so a caller who wants to leave no row can.
  Rate limits apply either way.
- Sync: both tables are class P (pulled). The column has to exist on prod and dev before the next pull.
- `GET /api/history` (dev) returns `guest` and leaves guest rows out unless `includeGuests=true`; the meme page's
  impression summary leaves guest rows out too.
- Discovery reports (queries, misses, memes; API, CLI `tools/discovery_report.py` and the web page) exclude guest
  searches and guest impressions by default, with an "include guests" option. With guests included, the queries
  report's tail-page window and the misses sessions are also partitioned by `guest`, so guest and signed-in rows
  are never combined.
- The misses report will show almost nothing for guests: a web search counts as a miss only when "I didn't find
  it" is pressed, and guests have no such button. What guests search for and do not find shows in the queries
  report (searches with no or few results). No new miss rule.
- Metrics: a counter of guest requests with a bounded label `kind` (`read`, `search`), and a panel for it. No text,
  address or id in any label (`docs/observability.md`).

### Web (prod build)

- With `guestAccess`, an anonymous visitor gets the app instead of the redirect to `/signin`. Menu: Search, Explore,
  Recommendations, Trending memes, Concepts, plus Home and the meme page.
- A "Sign in" link where the account menu is; the sign-in page offers "continue without signing in" and its line
  "access is by invitation only" changes to: browsing is open, accounts are by invitation.
- Hidden from guests: the "I didn't find it" button, and everything already gated by capability (contribute,
  upload, people).
- A 429 shows a translated "too many requests, try again in a minute, or sign in" message instead of the generic
  load error.
- New page `/about`, reachable signed out or in (also when guest access is off): what the site is, that searches are
  saved without name or address and so is which memes were shown, a request not to type personal details into search,
  that accounts are by invitation and that an account's email and name are stored. Linked from the sign-in page and,
  for signed-out visitors, from the header next to "Sign in" (an endless list never reaches a footer). English and
  Russian. No contact address yet (#344).
- The Similar and Stats tabs of a meme load only once opened, so stepping through memes does not spend the read limit;
  similar images therefore count as shown only when somebody looks at them. A failed load of the descriptions or of a
  meme's concepts is said as such (a 429 has its own message), and an unknown meme shows "Meme not found".
- All new text goes through `t` (`en.ts`, `ru.ts`).

### Indexing

- Caddy (`deploy/prod/edge/snippets.caddy`) sends `X-Robots-Tag: noindex` on every path except `/`, including
  `/api/*`, and `X-Robots-Tag: noimageindex` on `/`. Crawling is not blocked in `robots.txt`: Google has to fetch
  the scripts and the API to render the front page.
- The web build gets a `robots.txt` that allows everything (today the path returns the app's HTML), and
  `index.html` gets a meta description.

## Rollout

Per environment, `it` first, then `metal`, then `general`; release tooling and runbooks as for any schema change.

1. Run the migration on dev and prod.
2. Release the backend, web and `compose.yaml`; update the edge's Caddy snippet. The environment stays closed.
3. Meet the runbook's conditions for opening (removal of one image, library check), then open it in the env file and restart the backend (`deploy/prod/README.md`, "Guest access: open and close").
4. Check signed out: search, meme page, a 429 after the limit, `/about`, response headers; signed in: unchanged;
   the Android app still shows its sign-in screen.
5. Watch the guest counter, refusals, row growth and bandwidth before opening the next environment.

Rollback: set `AUTH_ANONYMOUS_ACCESS=closed` in the env file and restart the backend. No build and no release.

## Testing

- Stage policy: every `GUEST` route against anonymous, user and above, guest mode on and off; the route list itself
  is asserted, so opening a route is a visible test change; wrong methods reveal nothing more than today.
- A stale or forged token on a `GUEST` route is served as guest and is limited as one.
- Limits: guest refused at the limit, signed-in caller not; page size lowered for guests only.
- Recording: the mark on history and impression rows; reports with and without guests (integration, `ocrdb_test`).
- Capabilities: `anonymousAccess` stays `closed` on prod with guest access on.
- Web: gate, sign-in link, hidden controls, 429 message, About page in both languages.
- One end-to-end check on the local staging stack (`tools.staging`) in guest mode, if the owner's staging is free.

## Accepted risks

- Third-party memes become public. No site is opened before there is a way to take one image down (#343, or a rehearsed
  manual removal); until #344 the site itself shows no contact.
- A patient scraper on one address, or many addresses, can still copy a library.
- A disabled or revoked Android session keeps browsing as a guest in an app that still looks signed in, until a `USER`
  route answers 401: a `GUEST` route serves a stale token as a guest and gives the app no sign that the session ended.
- Guest search text is stored and pulled to dev; it is untrusted input, like other pulled text.

## Left to the builder

- How the guest mark reaches the recorders (a context variable like `current_client`, or a parameter).
- The limit numbers may be tuned after watching `it`.
- Wording of the About page and the messages.

## Documentation to update

`backend_api.md`, `docs/security/admin-permissions-todo.md`, section 5 of the auth design (an addendum),
`docs/observability.md`, `docs/schema.md`, `docs/sync-registry.md` (if its notes change), `deploy/prod/README.md`,
`CLAUDE.md` (the route verdict invariant).

## Still open

- Cost of `top-images`, description similarity, the browse feed's facet counts and the unfiltered recommendations feed on
  `general` is unmeasured; the runbook requires it before `general` opens.
- No global cap on guest recording across many addresses, and no retention limit on search text (the runbook has the
  numbers).
- No end-to-end run on local staging yet, and the web was not tried in a browser.
- The open and close steps have not been run on a host.
- Small items: no retry control on the Similar tab after a 429; meme page side blocks stay quiet on a 429; the account menu
  keeps the old name after a session expires while only reading; visits to `/about` are not counted.
