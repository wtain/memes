import { useCallback, useEffect, useRef, useState } from "react"

export const ZOOM_DELAY_MS = 1000
export const ZOOM_SCALE = 1.5
const EDGE_MARGIN = 8

type Rect = { left: number; top: number; width: number; height: number }
export type ZoomShift = { x: number; y: number }

const NO_SHIFT: ZoomShift = { x: 0, y: 0 }

function shiftAxis(start: number, size: number, viewport: number): number {
  const grow = (size * (ZOOM_SCALE - 1)) / 2
  const zoomedStart = start - grow
  const zoomedEnd = start + size + grow
  if (size * ZOOM_SCALE + 2 * EDGE_MARGIN >= viewport) return 0
  if (zoomedStart < EDGE_MARGIN) return EDGE_MARGIN - zoomedStart
  if (zoomedEnd > viewport - EDGE_MARGIN) return viewport - EDGE_MARGIN - zoomedEnd
  return 0
}

/** Translate (px) that keeps the card, scaled around its own center, inside the viewport. */
export function computeShift(rect: Rect, viewport: { width: number; height: number }): ZoomShift {
  return {
    x: shiftAxis(rect.left, rect.width, viewport.width),
    y: shiftAxis(rect.top, rect.height, viewport.height),
  }
}

function zoomAllowed(): boolean {
  if (typeof window.matchMedia !== "function") return true
  return !window.matchMedia("(pointer: coarse)").matches && !window.matchMedia("(prefers-reduced-motion: reduce)").matches
}

/** Zooms an element after it has been hovered for ZOOM_DELAY_MS. Mouse devices only, never with reduced motion. */
export function useHoverZoom() {
  const elRef = useRef<HTMLDivElement | null>(null)
  /** Callback ref: keeps the element private so callers never hold a ref object during render. */
  const attach = useCallback((el: HTMLDivElement | null) => { elRef.current = el }, [])
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const [zoomed, setZoomed] = useState(false)
  const [shift, setShift] = useState<ZoomShift>(NO_SHIFT)

  const clearTimer = useCallback(() => {
    if (timerRef.current) clearTimeout(timerRef.current)
    timerRef.current = null
  }, [])

  const cancel = useCallback(() => {
    clearTimer()
    setZoomed(false)
    setShift(NO_SHIFT)
  }, [clearTimer])

  const onMouseEnter = useCallback(() => {
    clearTimer()
    if (!zoomAllowed()) return
    timerRef.current = setTimeout(() => {
      timerRef.current = null
      const el = elRef.current
      if (!el) return
      setShift(computeShift(el.getBoundingClientRect(), { width: window.innerWidth, height: window.innerHeight }))
      setZoomed(true)
    }, ZOOM_DELAY_MS)
  }, [clearTimer])

  useEffect(() => clearTimer, [clearTimer])

  return { attach, zoomed, shift, onMouseEnter, onMouseLeave: cancel, cancel }
}
