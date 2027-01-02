# Android: swipe between adjacent results in the image view

Status: implementation

Plan: docs/superpowers/plans/2027-01-02-android-swipe-between-results.md

Issue: https://github.com/wtain/memes/issues/373

## Intent

After opening an image from a results list, swipe left or right to see the next or previous result, without going back to
the grid.

## Behaviour

- **Lists:** Search, Recommendations, Flagged and My suggestions. In My suggestions each image appears once, at its first
  row; rows without an image are skipped.
- **Each image** has its own tags, similar strip, descriptions, actions and contributor context. The flag, save and share
  actions apply to the image shown.
- **Zoom and pan** keep working. A swipe changes the image only when the image is not zoomed in, or is already panned to
  that edge. An image left behind returns to unzoomed.
- **Bars:** hidden or shown stays as it is from one image to the next.
- **Similar images:** tapping a thumbnail makes the similar strip's list (Visual or Semantic, as tapped) the swipe list,
  starting at the tapped image. The list is a fixed copy; the strip itself follows the image shown. Back still goes to the
  grid.
- **Loading more:** within 4 images of the end of the loaded results, the next page is requested, as the grid does. This
  applies to My suggestions too, although its list uses a "Show more" button.
- **Back** returns to the list, scrolled to the last image viewed from that list if it is not already visible. Images seen
  in a similar list do not move it. The list keeps its place until the image was swiped, and new results picked with a
  tag start at the top.
- **Search attribution:** saves from images reached by swiping send the list's `searchId`. After a similar image is tapped
  no `searchId` is sent, as today.

## Non-goals

Swiping on the website; thumbnails or changes to list prefetching (#353); any backend change.

## Approaches considered

- **Read the list from the screen underneath (chosen).** The list's view model stays the only owner of items, cursor and
  loading. Pages loaded while swiping are in the grid on return. Navigation must know which list is underneath.
- **App-wide holder of result lists.** Keeps the detail screen independent of navigation, but adds global state whose
  lifetime must be managed.
- **Copy the ids when opening.** Simplest, but duplicates paging for four lists and the grid does not get the extra pages.

## Design

- A small interface over a result list: the ordered items (id, image URL), whether there is more, "load more", and the
  `searchId` if any. Each of the four list view models is adapted to it. `NavGraph` takes the previous back stack entry's
  view model and hands the adapter to the detail screen, which still knows nothing about `NavController`.
- The swipe area is a horizontal pager holding only the images, with one neighbour each side preloaded. Bars, sheets and
  snackbar stay outside it.
- One `MemeDetailViewModel`, which follows the settled page: it drops the old image's data, cancels its outstanding
  requests and loads the new one's. A save or share already running finishes for the image it started on.
- Tapping a similar thumbnail no longer navigates; the detail screen switches its swipe list in place.
- The last viewed id goes back to the list through the previous entry's `savedStateHandle`.

## Edge cases

- The opened image is not in the list (for example, Android killed the app and the reloaded first page does not contain
  it): it is shown alone, without swiping.
- Android killed the app on a screen opened from a search (it had a `searchId`): the query is lost and the list
  underneath is another one, so the image is shown alone and saves keep the `searchId` it was opened with. Page ids differ
  from page to page, so the reloaded list cannot be recognised by id.
- Android killed the app in a similar list: that list is not kept, the image is shown alone and no `searchId` is sent.
- Loading the next page fails: swiping stops at the last loaded image; the next swipe near the end tries again. The list
  screen shows its usual error.
- An image fails to load: the usual error message; swiping still works.

## Testing

- JVM tests: each adapter (order, de-duplication, load more, `searchId`) and the view model following the page (old
  results ignored, `searchId` on saves, similar list switch).
- The zoom and swipe handover depends on telephoto inside a pager and can only be checked on an emulator or device.

`AndroidClient/CLAUDE.md` is updated with the new detail screen behaviour (its note that a similar tap pushes a new
destination is already out of date).
