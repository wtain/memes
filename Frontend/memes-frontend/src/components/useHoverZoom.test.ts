import { act, renderHook } from '@testing-library/react'
import { clipBounds, computeShift, useHoverZoom, ZOOM_DELAY_MS, ZOOM_SCALE } from './useHoverZoom'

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
  const vp = { left: 0, top: 0, right: 1000, bottom: 800 }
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
    act(() => result.current.onPointerEnter())
    act(() => { vi.advanceTimersByTime(ZOOM_DELAY_MS - 1) })
    expect(result.current.zoomed).toBe(false)
    act(() => { vi.advanceTimersByTime(1) })
    expect(result.current.zoomed).toBe(true)
  })

  it('cancels the timer on mouse leave', () => {
    const { result } = setup()
    act(() => result.current.onPointerEnter())
    act(() => { vi.advanceTimersByTime(500) })
    act(() => result.current.onPointerLeave())
    act(() => { vi.advanceTimersByTime(2000) })
    expect(result.current.zoomed).toBe(false)
  })

  it('un-zooms on mouse leave', () => {
    const { result } = setup()
    act(() => result.current.onPointerEnter())
    act(() => { vi.advanceTimersByTime(ZOOM_DELAY_MS) })
    act(() => result.current.onPointerLeave())
    expect(result.current.zoomed).toBe(false)
  })

  it('cancel() stops a pending zoom and un-zooms a zoomed card', () => {
    const { result } = setup()
    act(() => result.current.onPointerEnter())
    act(() => result.current.cancel())
    act(() => { vi.advanceTimersByTime(2000) })
    expect(result.current.zoomed).toBe(false)
    act(() => result.current.onPointerEnter())
    act(() => { vi.advanceTimersByTime(ZOOM_DELAY_MS) })
    act(() => result.current.cancel())
    expect(result.current.zoomed).toBe(false)
  })

  it('never zooms on devices without hover', () => {
    mockMedia(q => q.includes('hover: none'))
    const { result } = setup()
    act(() => result.current.onPointerEnter())
    act(() => { vi.advanceTimersByTime(5000) })
    expect(result.current.zoomed).toBe(false)
  })

  it('never zooms when reduced motion is requested', () => {
    mockMedia(q => q.includes('prefers-reduced-motion'))
    const { result } = setup()
    act(() => result.current.onPointerEnter())
    act(() => { vi.advanceTimersByTime(5000) })
    expect(result.current.zoomed).toBe(false)
  })

  it('ignores a pointerenter that comes from a touch', () => {
    const { result } = setup()
    act(() => result.current.onPointerEnter({ pointerType: 'touch' }))
    act(() => { vi.advanceTimersByTime(5000) })
    expect(result.current.zoomed).toBe(false)
  })

  it('un-zooms on scroll', () => {
    const { result } = setup()
    act(() => result.current.onPointerEnter())
    act(() => { vi.advanceTimersByTime(ZOOM_DELAY_MS) })
    expect(result.current.zoomed).toBe(true)
    act(() => { window.dispatchEvent(new Event('scroll')) })
    expect(result.current.zoomed).toBe(false)
  })

  it('un-zooms when focus leaves the card, not when it moves inside it', () => {
    const { result } = setup()
    const card = document.createElement('div')
    const inner = document.createElement('button')
    card.appendChild(inner)
    act(() => result.current.onPointerEnter())
    act(() => { vi.advanceTimersByTime(ZOOM_DELAY_MS) })
    act(() => result.current.onBlur({ currentTarget: card, relatedTarget: inner }))
    expect(result.current.zoomed).toBe(true)
    act(() => result.current.onBlur({ currentTarget: card, relatedTarget: null }))
    expect(result.current.zoomed).toBe(false)
  })

  it('un-zooms when reduced motion gets turned on', () => {
    let listener: ((e: { matches: boolean }) => void) | undefined
    window.matchMedia = ((q: string) => ({
      matches: false, media: q,
      addEventListener: (_: string, l: (e: { matches: boolean }) => void) => { listener = l },
      removeEventListener() {},
    })) as unknown as typeof window.matchMedia
    const { result } = setup()
    act(() => result.current.onPointerEnter())
    act(() => { vi.advanceTimersByTime(ZOOM_DELAY_MS) })
    act(() => listener?.({ matches: true }))
    expect(result.current.zoomed).toBe(false)
  })

  it('stops counting a zoom once the content (resetKey) changes', () => {
    let key = 'a'
    const hook = renderHook(() => useHoverZoom(key))
    const el = document.createElement('div')
    el.getBoundingClientRect = () => ({ left: 400, top: 300, width: 200, height: 200 }) as DOMRect
    hook.result.current.attach(el)
    act(() => hook.result.current.onPointerEnter())
    act(() => { vi.advanceTimersByTime(ZOOM_DELAY_MS) })
    expect(hook.result.current.zoomed).toBe(true)
    key = 'b'
    hook.rerender()
    expect(hook.result.current.zoomed).toBe(false)
  })

  it('computes a shift when the card is near the viewport edge', () => {
    const { result } = setup({ left: 0, top: 300, width: 200, height: 200 })
    act(() => result.current.onPointerEnter())
    act(() => { vi.advanceTimersByTime(ZOOM_DELAY_MS) })
    expect(result.current.shift.x).toBeGreaterThan(0)
  })

  it('clears its timer on unmount', () => {
    const { result, unmount } = setup()
    act(() => result.current.onPointerEnter())
    unmount()
    expect(vi.getTimerCount()).toBe(0)
  })
})

describe('clipBounds', () => {
  beforeEach(() => {
    Object.defineProperty(window, 'innerWidth', { value: 1000, configurable: true })
    Object.defineProperty(window, 'innerHeight', { value: 800, configurable: true })
  })
  afterEach(() => { document.body.innerHTML = '' })

  it('is the viewport when no ancestor clips', () => {
    const parent = document.createElement('div')
    const child = document.createElement('div')
    parent.appendChild(child)
    document.body.appendChild(parent)
    expect(clipBounds(child)).toEqual({ left: 0, top: 0, right: 1000, bottom: 800 })
  })

  it('is cut down by an ancestor that clips', () => {
    const scroller = document.createElement('div')
    scroller.style.overflowX = 'auto'
    scroller.getBoundingClientRect = () => ({ left: 100, top: 50, right: 700, bottom: 400 }) as DOMRect
    const child = document.createElement('div')
    scroller.appendChild(child)
    document.body.appendChild(scroller)
    expect(clipBounds(child)).toEqual({ left: 100, top: 50, right: 700, bottom: 400 })
  })
})
