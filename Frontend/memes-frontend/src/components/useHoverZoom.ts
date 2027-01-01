import { useCallback, useEffect, useRef, useState } from "react"

export const ZOOM_DELAY_MS = 500
export const ZOOM_SCALE = 2
const EDGE_MARGIN = 8

type Rect = { left: number; top: number; width: number; height: number }
export type Bounds = { left: number; top: number; right: number; bottom: number }
export type ZoomShift = { x: number; y: number }

const NO_SHIFT: ZoomShift = { x: 0, y: 0 }

function shiftAxis(start: number, size: number, min: number, max: number): number {
  const grow = (size * (ZOOM_SCALE - 1)) / 2
  const zoomedStart = start - grow
  const zoomedEnd = start + size + grow
  if (size * ZOOM_SCALE + 2 * EDGE_MARGIN >= max - min) return 0
  if (zoomedStart < min + EDGE_MARGIN) return min + EDGE_MARGIN - zoomedStart
  if (zoomedEnd > max - EDGE_MARGIN) return max - EDGE_MARGIN - zoomedEnd
  return 0
}

/** Translate (px) that keeps the card, scaled around its own center, inside `bounds`. */
export function computeShift(rect: Rect, bounds: Bounds): ZoomShift {
  return {
    x: shiftAxis(rect.left, rect.width, bounds.left, bounds.right),
    y: shiftAxis(rect.top, rect.height, bounds.top, bounds.bottom),
  }
}

/** The viewport, cut down by every ancestor that clips its content (overflow other than visible). */
export function clipBounds(el: Element): Bounds {
  const bounds: Bounds = { left: 0, top: 0, right: window.innerWidth, bottom: window.innerHeight }
  for (let node = el.parentElement; node; node = node.parentElement) {
    const { overflowX, overflowY } = window.getComputedStyle(node)
    if (overflowX === "visible" && overflowY === "visible") continue
    const r = node.getBoundingClientRect()
    bounds.left = Math.max(bounds.left, r.left)
    bounds.top = Math.max(bounds.top, r.top)
    bounds.right = Math.min(bounds.right, r.right)
    bounds.bottom = Math.min(bounds.bottom, r.bottom)
  }
  return bounds
}

const REDUCED_MOTION = "(prefers-reduced-motion: reduce)"
const NO_HOVER = "(hover: none)"

function matches(query: string): boolean {
  return typeof window.matchMedia === "function" && window.matchMedia(query).matches
}

/**
 * Zooms an element after it has been hovered for ZOOM_DELAY_MS. Real mouse (or pen) hover only: a tap that
 * synthesises a pointerenter, a device without hover and reduced motion never zoom. `resetKey` identifies the
 * content: a zoom started for another key no longer counts. `enabled: false` turns the zoom off.
 */
export function useHoverZoom(resetKey: string = "", enabled: boolean = true) {
  const elRef = useRef<HTMLDivElement | null>(null)
  /** Callback ref: keeps the element private so callers never hold a ref object during render. */
  const attach = useCallback((el: HTMLDivElement | null) => { elRef.current = el }, [])
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const [zoomKey, setZoomKey] = useState<string | null>(null)
  const [shift, setShift] = useState<ZoomShift>(NO_SHIFT)
  const zoomed = zoomKey === resetKey

  const clearTimer = useCallback(() => {
    if (timerRef.current) clearTimeout(timerRef.current)
    timerRef.current = null
  }, [])

  const cancel = useCallback(() => {
    clearTimer()
    setZoomKey(null)
    setShift(NO_SHIFT)
  }, [clearTimer])

  const onPointerEnter = useCallback((e?: { pointerType?: string }) => {
    clearTimer()
    if (!enabled || e?.pointerType === "touch" || matches(NO_HOVER) || matches(REDUCED_MOTION)) return
    timerRef.current = setTimeout(() => {
      timerRef.current = null
      const el = elRef.current
      if (!el) return
      setShift(computeShift(el.getBoundingClientRect(), clipBounds(el)))
      setZoomKey(resetKey)
    }, ZOOM_DELAY_MS)
  }, [clearTimer, resetKey, enabled])

  // Pending timer on unmount.
  useEffect(() => clearTimer, [clearTimer])

  // While zoomed: scrolling anything moves the card under a stale shift, and turning reduced motion on must undo it.
  useEffect(() => {
    if (!zoomed) return
    window.addEventListener("scroll", cancel, { capture: true, passive: true })
    const mq = typeof window.matchMedia === "function" ? window.matchMedia(REDUCED_MOTION) : null
    const onChange = (e: { matches: boolean }) => { if (e.matches) cancel() }
    mq?.addEventListener("change", onChange)
    return () => {
      window.removeEventListener("scroll", cancel, { capture: true })
      mq?.removeEventListener("change", onChange)
    }
  }, [zoomed, cancel])

  /** For `onBlur`: keyboard focus leaving the card cancels the zoom. */
  const onBlur = useCallback((e: { currentTarget: Element; relatedTarget: EventTarget | null }) => {
    if (!(e.relatedTarget instanceof Node) || !e.currentTarget.contains(e.relatedTarget)) cancel()
  }, [cancel])

  return { attach, zoomed, shift, onPointerEnter, onPointerLeave: cancel, onBlur, cancel }
}
