import { useSyncExternalStore } from "react"

/** Below Tailwind's `md`: the full header of a Russian admin needs about 720 px. */
const NARROW = "(max-width: 767.98px)"

// jsdom has no matchMedia: without a stub (src/test/viewport.ts) the screen counts as wide.
const query = () => (typeof window.matchMedia === "function" ? window.matchMedia(NARROW) : null)

function subscribe(onChange: () => void) {
  const list = query()
  list?.addEventListener("change", onChange)
  return () => list?.removeEventListener("change", onChange)
}

export function useIsNarrow(): boolean {
  return useSyncExternalStore(subscribe, () => query()?.matches ?? false)
}
