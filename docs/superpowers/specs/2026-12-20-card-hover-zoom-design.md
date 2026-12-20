# Card hover zoom

Status: draft

## Intent
In image lists, a card that stays hovered for 1 second grows to 1.5x around its own center and shrinks back on mouse leave.
The quick-action box keeps its pixel size (it only moves with the card corner), so it covers less of the image.

## Goals / non-goals
- Goals: every `MemeCard` list, mouse devices only; whole card zooms (image, tag footer, cluster/select rows).
- Non-goals: touch devices, reduced-motion users (no zoom), changes to the grid layout (no reflow), a popup clone of the card.

## Approaches
1. CSS `transform: scale(1.5)` on the card + a JS hover timer (chosen). No reflow; needs z-index and no clipping ancestor.
2. Portal clone of the card: avoids clipping, duplicates card state. Rejected.
3. Resize width/height: reflows the grid. Rejected.

## Design
- Hook `useHoverZoom` (`src/components/useHoverZoom.ts`): 1000 ms timer on mouse-enter, cancelled on leave, click,
  OCR overlay opening, blur. Returns `{ zoomed, shift, handlers, ref }`.
- On zoom, measure the card with `getBoundingClientRect`, compute the 1.5x rect around the same center, and compute a
  translate that keeps it inside the viewport only when needed.
- `MemeCard` applies `scale(1.5) translate(...)`, `z-index` raised, `motion-safe` transition; the actions box gets
  `scale(1/1.5)` with `origin-top-right` so its on-screen size is unchanged.
- Disabled under `pointer-coarse` and `prefers-reduced-motion`.
- Ancestors with `overflow` clipping (e.g. `home/Rail.tsx`) are checked and fixed only where they clip the zoom.
- Tests (vitest, fake timers): not zoomed before 1 s, zoomed after, cancelled on leave, counter-scale on actions.
