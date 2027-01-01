import { act } from "@testing-library/react"

/**
 * jsdom has no matchMedia. This stubs it so that every query matches while the screen is narrow;
 * call the returned function to resize. Undo with vi.unstubAllGlobals().
 */
export function stubViewport(initiallyNarrow: boolean): (narrow: boolean) => void {
  let narrow = initiallyNarrow
  const listeners = new Set<() => void>()
  vi.stubGlobal("matchMedia", (media: string) => ({
    media,
    get matches() { return narrow },
    addEventListener: (_: "change", listener: () => void) => { listeners.add(listener) },
    removeEventListener: (_: "change", listener: () => void) => { listeners.delete(listener) },
  }))
  return next => act(() => {
    narrow = next
    listeners.forEach(listener => listener())
  })
}
