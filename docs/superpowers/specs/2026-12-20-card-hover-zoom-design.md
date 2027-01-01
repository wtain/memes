# Card hover zoom

Status: done

## Intent
In image lists, a card that stays hovered for 500 ms grows to 2x around its own center and shrinks back on mouse leave.
The quick-action box keeps its pixel size (it only moves with the card corner), so it covers less of the image.

## Goals / non-goals
- Goals: every `MemeCard` list, mouse devices only; whole card zooms (image, tag footer, cluster/select rows).
- Non-goals: touch devices, reduced-motion users (no zoom), changes to the grid layout (no reflow), a popup clone of the card.

## Approaches
1. CSS `transform: scale(2)` on the card + a JS hover timer (chosen). No reflow; needs z-index and no clipping ancestor.
2. Portal clone of the card: avoids clipping, duplicates card state. Rejected.
3. Resize width/height: reflows the grid. Rejected.

## Design
- Hook `useHoverZoom` (`src/components/useHoverZoom.ts`): 500 ms timer on mouse-enter, cancelled on leave, click,
  OCR overlay opening, blur. Returns `{ zoomed, shift, handlers, ref }`.
- On zoom, measure the card with `getBoundingClientRect`, compute the 2x rect around the same center, and compute a
  translate that keeps it inside the viewport only when needed.
- `MemeCard` applies `scale(2) translate(...)`, `z-index` raised, `motion-safe` transition; the actions box gets
  `scale(1/2)` with `origin-top-right` so its on-screen size is unchanged.
- Disabled under `pointer-coarse` and `prefers-reduced-motion`.
- Ancestors with `overflow` clipping (e.g. `home/Rail.tsx`) are checked and fixed only where they clip the zoom.
- Tests (vitest, fake timers): not zoomed before 500 ms, zoomed after, cancelled on leave, counter-scale on actions.

## Implementation notes
- `home/Rail.tsx` scrolls with `overflow-x-auto`, which clips on both axes: the scroller got padding undone by negative margins, and the header got `relative z-10` so it stays clickable.
- The hook exposes a callback ref (`attach`) and `MemeCard` destructures the result: the React Compiler lint rejects a hook result whose `ref` property is passed to `ref=`.
- The shift is clamped against the viewport cut down by every clipping ancestor (`clipBounds`), so the Rail padding is only `px-4` and the modal strip is covered too.
- Zoom is driven by pointer events (`pointerType` touch is ignored) and also cancelled on blur, scroll, a changed meme and reduced motion turning on.
- Not clipped by anything else in the list pages.
- No visual check in a browser: the dev backends' CORS allow only their own frontend ports. Covered by vitest only.
- Tuned after first use: 500 ms delay and 2x (was 1 s and 1.5x). The Rail vertical padding grew to 7rem to fit the larger zoom.
- Cards with a Select row (`selectable`, the duplicates review) never zoom: the checkbox must not move away from the pointer.
