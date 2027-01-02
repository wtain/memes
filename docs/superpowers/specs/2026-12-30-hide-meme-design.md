# Hide a published meme on prod (takedown switch)

Status: implementation
Plan: `docs/superpowers/plans/2026-12-30-hide-meme.md`
Issue: [#343](https://github.com/wtain/memes/issues/343)
Related: #342 / PR #347 (guest access), #344 (takedown address)

## Intent

An admin takes a published meme out of public view on prod, at once, without deleting it and without working on the VPS.
Today nothing can do that: sync never removes anything from prod (decision 27), a flag set on dev after publication never
reaches prod, and search and the direct image URL serve flagged images anyway. Once guests can browse, this matters more,
and #347 makes a way to take one image down a condition for opening a site.

## Goals, non-goals, anti-goals

Goals:

- Hide and unhide from the web on prod, effective with the next request.
- A hidden meme is visible to nobody there, admins included, except on the Hidden screen.
- A hide survives every promotion without anyone remembering anything.
- Dev learns what is hidden at the next pull.

Non-goals:

- Removing the row or the file from prod (the deferred removals phase of the sync epic).
- Hiding from dev, or a hide button in the Android app.
- Finding other copies. Hiding one image does not hide its duplicates, the source of a recut, or the same picture
  published again under a new id. Each is hidden on its own.
- Recalling copies already downloaded (see Caching).

Anti-goals:

- A route that still serves a hidden meme, including through a count or a thumbnail.
- A sync or batch run that unhides something.

## Decisions (owner, 2026-12-29 and 2026-12-30)

1. Set on prod only. Dev reads it through the pull. One side writes, so the two cannot disagree.
2. Hidden for everyone; admins get a list of hidden memes and can unhide.
3. Admins only.
4. Web only for the button; the list is a web screen.
5. An optional free-text note. Who and when are recorded automatically.
6. Hiding is enough; no real removal in this work.
7. Image bytes on prod are cached for about a day, not a year.
8. Dev keeps showing hidden memes and lists them read-only.

## Approaches

| Approach | Trade-off |
|---|---|
| **A separate table of hidden memes (chosen)** | Promotion never touches it, so a hide survives by construction. Each serving query must exclude it; a test guards that. |
| A new `images.status` value, `hidden` | Lists would exclude it for free, but dev owns the column and the next promotion would set it back to `active`, silently unhiding. Needs a sync exception and still needs a table for the note. |
| A block list at the web server | Blocks image and share URLs only; search and lists still show the meme. Each hide changes server config. |

## Data

New table `hidden_images`: `id` (uuid), `image_id` (uuid, **no foreign key**), `hidden_at`, `hidden_by` (user id, no
foreign key), `note` (up to 500 characters, nullable), `unhidden_at`, `unhidden_by` (both nullable).

- An image is hidden while it has a row with `unhidden_at` null. A partial unique index allows one such row per image.
- Unhiding fills `unhidden_at` and `unhidden_by`. Rows are never deleted, so the table is also the history.
- No foreign key, because dev may no longer have an image that prod still serves.
- Sync class **P** (prod-origin, pulled, backed up). `python -m sync.render`, `sync.roles` and `sync.backup` are
  regenerated; the pull's expected table list gains it. The note is bounded by its column, so needs no pull text cap.

## What "hidden" does on prod

One shared condition in the repository layer, applied only when the stage is prod. On dev it does nothing.

Left out of results:

- `GET /api/images` (browse, search, facet filters **and facet counts**)
- trending, both windows
- similar, all four sources
- concepts: `for-image`, `top-images`, and any other place a concept returns images or counts them
- recommendations
- meme-from-text search

Answering exactly as for an image that does not exist:

- `GET /api/images/{id}` (the bytes) and `GET /api/share/{id}`
- `GET /api/images/meme/{id}` with its `popularity`, `impressions` and `saves`; `POST .../saves`
- `descriptions`, and `similar` or `for-image` asked **about** a hidden image
- contributions: context, note and flag for that image

`GET /api/contributions/mine` keeps the contributor's own entry but with no `imageUrl`.

A hidden lookup that fails fails the request. It never falls back to serving.

## Admin API

All `ADMIN`. `POST`, because the prod edge refuses `PUT` and `DELETE`.

- `POST /api/images/meme/{image_id}/hide {note?}`: hides. Hiding a hidden image changes nothing and succeeds. 404 for
  an unknown image.
- `POST /api/images/meme/{image_id}/unhide`: unhides. Unhiding a visible image changes nothing and succeeds.
- `GET /api/hidden-images?cursor=&limit=`: what is hidden now, newest first: image id, note, who, when.
- `GET /api/hidden-images/{image_id}/image`: the bytes of a hidden image for the list's thumbnails, `private, no-store`.
  The only way to see one.

On dev, `hide` and `unhide` answer 409: a row made there would be lost at the next pull.

Schemas go in `shared/schemas/`, with all three generated trees. `backend_api.md` and `ROUTE_POLICY` are updated.

## Web

- **Meme page**, admins on prod: a "Hide" button with a confirmation that has the note field. After hiding, the page says
  it is hidden, with "Undo" and a link to the list.
- **Hidden screen** (admins): thumbnail, note, who, when, "Unhide". On dev it is read-only with no hide button, and an
  image dev no longer has shows its id in place of a thumbnail.

The screen is English only, like the other admin screens. The meme-page control goes through `t`.

Android needs no code: a hidden meme disappears from its lists, and opening one shows the normal "not found" handling.

## Caching

Prod only, `GET /api/images/{id}`: `Cache-Control: public, max-age=86400`, no `immutable`, with an `ETag` and a `304`
answer to a matching `If-None-Match` (the framework sets the tag but never answers 304, so this is new code). The hidden
check runs before the 304, so a hidden image answers 404 to a revalidation.

So a cached copy stops showing within about a day. Copies cached before this ships keep the one-year rule, and nothing
reaches a saved file or a screenshot. Dev headers do not change.

## Tests

- A guard that lists every route served on prod and says for each whether it can show a meme. A new route fails until it
  is classified.
- Integration tests: with one image hidden, call each classified route as guest, user and admin; then unhide and see it
  back. The same on dev shows it throughout.
- A promotion over a hidden image leaves it hidden.
- Pull tests with the new table; registry, roles and docs guards.
- Web tests for the button, the screen and the dev read-only state.
- One run on local staging in a real browser before release.

## Order and rollout

- Implementation starts after #347 merges: both change the route policy, the image routes and the migration chain.
- Release needs the migration and the regenerated database roles on each prod stack. From the dev migration until the
  prod release, sync and the pull refuse that environment, as with any migration.
- Once released, update the opening conditions for guest access in `deploy/prod/README.md`, and document the takedown
  steps there.
