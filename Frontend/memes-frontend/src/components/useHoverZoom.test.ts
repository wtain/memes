import { act, renderHook } from '@testing-library/react'
import { computeShift, useHoverZoom, ZOOM_DELAY_MS, ZOOM_SCALE } from './useHoverZoom'

function mockMedia(matches: (q: string) => boolean) {
  window.matchMedia = ((q: string) => ({ matches: matches(q), media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia
}

function setup(rect: Partial<DOMRect> = { left: 400, top: 300, width: 200, height: 200 }) {
  const hook = renderHook(() => useHoverZoom())
  const el = document.createElement('div')
  el.getBoundingClientRect = () => ({ ...rect, right: (rect.left ?? 0) + (rect.width ?? 0), bottom: (rect.top ?? 0) + (rect.height ?? 0) }) as DOMRect
  hook.result.current.attach(el)
  return hook
}

describe('computeShift', () => {
  const vp = { width: 1000, height: 800 }
  it('is zero for a centered card', () => {
    expect(computeShift({ left: 400, top: 300, width: 200, height: 200 }, vp)).toEqual({ x: 0, y: 0 })
  })
  it('shifts right when the zoomed card would leave the left edge', () => {
    const s = computeShift({ left: 0, top: 300, width: 200, height: 200 }, vp)
    expect(s.x).toBeGreaterThan(0)
    // zoomed left = 0 - 100*(1.5-1)/... must end on screen
    const zoomedLeft = 0 - (200 * (ZOOM_SCALE - 1)) / 2 + s.x
    expect(zoomedLeft).toBeGreaterThanOrEqual(0)
  })
  it('shifts up when the zoomed card would leave the bottom edge', () => {
    const s = computeShift({ left: 400, top: 650, width: 200, height: 150 }, vp)
    expect(s.y).toBeLessThan(0)
    const zoomedBottom = 800 + (150 * (ZOOM_SCALE - 1)) / 2 + s.y
    expect(zoomedBottom).toBeLessThanOrEqual(800)
  })
})

describe('useHoverZoom', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    mockMedia(() => false)
    Object.defineProperty(window, 'innerWidth', { value: 1000, configurable: true })
    Object.defineProperty(window, 'innerHeight', { value: 800, configurable: true })
  })
  afterEach(() => vi.useRealTimers())

  it('is not zoomed before the delay and zoomed after it', () => {
    const { result } = setup()
    act(() => result.current.onMouseEnter())
    act(() => { vi.advanceTimersByTime(ZOOM_DELAY_MS - 1) })
    expect(result.current.zoomed).toBe(false)
    act(() => { vi.advanceTimersByTime(1) })
    expect(result.current.zoomed).toBe(true)
  })

  it('cancels the timer on mouse leave', () => {
    const { result } = setup()
    act(() => result.current.onMouseEnter())
    act(() => { vi.advanceTimersByTime(500) })
    act(() => result.current.onMouseLeave())
    act(() => { vi.advanceTimersByTime(2000) })
    expect(result.current.zoomed).toBe(false)
  })

  it('un-zooms on mouse leave', () => {
    const { result } = setup()
    act(() => result.current.onMouseEnter())
    act(() => { vi.advanceTimersByTime(ZOOM_DELAY_MS) })
    act(() => result.current.onMouseLeave())
    expect(result.current.zoomed).toBe(false)
  })

  it('cancel() stops a pending zoom and un-zooms a zoomed card', () => {
    const { result } = setup()
    act(() => result.current.onMouseEnter())
    act(() => result.current.cancel())
    act(() => { vi.advanceTimersByTime(2000) })
    expect(result.current.zoomed).toBe(false)
    act(() => result.current.onMouseEnter())
    act(() => { vi.advanceTimersByTime(ZOOM_DELAY_MS) })
    act(() => result.current.cancel())
    expect(result.current.zoomed).toBe(false)
  })

  it('never zooms on coarse pointers', () => {
    mockMedia(q => q.includes('pointer: coarse'))
    const { result } = setup()
    act(() => result.current.onMouseEnter())
    act(() => { vi.advanceTimersByTime(5000) })
    expect(result.current.zoomed).toBe(false)
  })

  it('never zooms when reduced motion is requested', () => {
    mockMedia(q => q.includes('prefers-reduced-motion'))
    const { result } = setup()
    act(() => result.current.onMouseEnter())
    act(() => { vi.advanceTimersByTime(5000) })
    expect(result.current.zoomed).toBe(false)
  })

  it('computes a shift when the card is near the viewport edge', () => {
    const { result } = setup({ left: 0, top: 300, width: 200, height: 200 })
    act(() => result.current.onMouseEnter())
    act(() => { vi.advanceTimersByTime(ZOOM_DELAY_MS) })
    expect(result.current.shift.x).toBeGreaterThan(0)
  })

  it('clears its timer on unmount', () => {
    const { result, unmount } = setup()
    act(() => result.current.onMouseEnter())
    unmount()
    expect(vi.getTimerCount()).toBe(0)
  })
})
