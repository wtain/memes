import { describe, expect, it } from 'vitest'
import { statsSummary, statsTitle } from './batchStats'

describe('statsSummary', () => {
  it('lists the flat entries and leaves nested objects to the tooltip', () => {
    expect(statsSummary({ skipped_out_of_memory: 2, note: 'x', ok: true, steps: { a: 1 }, none: null }, 100))
      .toBe('skipped_out_of_memory: 2, note: x, ok: true')
  })

  it('is empty when the run recorded nothing', () => {
    expect(statsSummary(null, 40)).toBe('')
    expect(statsSummary(undefined, 40)).toBe('')
    expect(statsSummary({}, 40)).toBe('')
  })

  it('cuts a long line', () => {
    expect(statsSummary({ aaaa: 11111, bbbb: 22222 }, 10)).toBe('aaaa: 1111…')
  })
})

describe('statsTitle', () => {
  it('shows the whole object, nested parts included', () => {
    expect(statsTitle({ a: 1, steps: { x: 'done' } })).toBe('{\n  "a": 1,\n  "steps": {\n    "x": "done"\n  }\n}')
  })

  it('is undefined when there is nothing to show', () => {
    expect(statsTitle(null)).toBeUndefined()
    expect(statsTitle({})).toBeUndefined()
  })

  it('cuts a huge object', () => {
    const title = statsTitle({ big: 'x'.repeat(5000) })
    expect(title!.length).toBeLessThanOrEqual(2001)
  })
})
