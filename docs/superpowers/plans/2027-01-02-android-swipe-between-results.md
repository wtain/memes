# Android swipe between results: Implementation Plan

> **For agentic workers:** execute with superpowers:executing-plans.

**Goal:** swipe left and right between the results of the list an image was opened from.

**Architecture:** `NavGraph` adapts the previous back stack entry's list view model to a `ResultList`. One
`MemeDetailViewModel` follows the settled page of a `HorizontalPager`.

**Tech Stack:** Kotlin, Compose foundation pager, Hilt, telephoto 0.19.0.

**Spec:** `docs/superpowers/specs/2027-01-01-android-swipe-between-results-design.md`

## Global Constraints

- Android only; no backend change. No note text, comment or id in a log line.
- Next page is requested within 4 images of the end. One neighbour is preloaded each side.
- `searchId` comes from the list; none after a similar image is tapped.

## Review Focus

- An answer for the previous image arrives after a swipe: it is ignored.
- A failed flag toggle after a swipe must not put the old image back.
- A save still running while swiping: the new image's save button is not busy.
- A suggestions page that adds no new image still lets the next page load.
- The list does not contain the image: shown alone.

## Tasks

- [ ] **1. `ui/results/ResultList.kt`**: `ResultItem(id, imageUrl)`, `ResultListState(items, hasNext, searchId, loaded)`,
  `interface ResultList { val results: Flow<ResultListState>; fun loadMore() }`, `asResultList()` on the four list view
  models. Tests in `ui/results/ResultListTest.kt` (order, de-duplication, rows without image, `searchId`, load more).
- [ ] **2. `MemeDetailViewModel`**: `attach(list)`, `show(id)`, `openSimilar(id)`; state gains `currentId`, `pages`,
  `listVersion`, `fromList`. Tests in `ui/detail/MemeDetailPagingTest.kt`, one per Review Focus line plus load-more and
  similar switch.
- [ ] **3. `MemeDetailScreen`**: pager (tag `detail_pager`), params `resultList` and `onViewed` replace
  `onNavigateToMeme`. Swipe test in `androidTest/.../MemeDetailScreenTest.kt`.
- [ ] **4. `NavGraph`, `MemeGrid`, four list screens**: wire `resultList`; `last_viewed` in the list entry's
  `savedStateHandle`; scroll to it only if not fully visible. Remove the unused `source` route argument.
- [ ] **5. Docs, verification, PR**: `AndroidClient/CLAUDE.md`, spec status;
  `gradlew :app:testDebugUnitTest :app:compileDebugAndroidTestKotlin :app:assembleDebug`.
