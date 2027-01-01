# Review: Android swipe between results (#373)

Self-review by the implementer against the spec; no independent reviewer.

## Fixed

- Back after opening a partly visible thumbnail scrolled the list. It now scrolls only when the image is not visible.
- Re-selecting the current similar source could show "No similar images" for a moment: the replaced request's answer
  was applied.
- `PageviewDestinations.NAV_ROUTES` still listed the old detail route.

## Accepted

- The loading spinner and a short absence of the bottom bar show on each swipe while the image's details load; the
  details of neighbouring images are not preloaded.
- Tapping a similar image no longer records a page view, because it no longer navigates.

## Not verified

No device or emulator on the machine used. The instrumented tests were compiled, not run (CI runs them). To check by
hand before closing the spec:

1. Swipe on an unzoomed image; zoom in, pan to the edge and swipe.
2. Swipe past the first page of a search, then go Back.
3. Tap a similar image, swipe, go Back.
4. The same from Recommendations, Flagged and My suggestions.
