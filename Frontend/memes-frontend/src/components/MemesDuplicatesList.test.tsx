import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemesDuplicatesList } from './MemesDuplicatesList'
import { makeMockApi } from '../test/mockApi'
import type { Meme } from '../types/generated/all'
import { getCardImg } from '../test/cardQueries'

const CURSOR_DEBOUNCE_MS = 300

// Captures the callback props Virtuoso is given so tests can invoke them directly (the mock
// below never calls them itself -- it only renders `data`/`itemContent`).
const capturedProps: {
  rangeChanged?: (range: { startIndex: number }) => void
  endReached?: () => void
  startReached?: () => void
  firstItemIndex?: number
} = {}

vi.mock('react-virtuoso', () => ({
  Virtuoso: (props: {
    data: unknown[]
    itemContent: (index: number, item: unknown) => React.ReactNode
    rangeChanged?: (range: { startIndex: number }) => void
    endReached?: () => void
    startReached?: () => void
    firstItemIndex?: number
  }) => {
    capturedProps.rangeChanged = props.rangeChanged
    capturedProps.endReached = props.endReached
    capturedProps.startReached = props.startReached
    capturedProps.firstItemIndex = props.firstItemIndex
    return (
      <div>
        {props.data.map((item, i) => (
          <div key={i}>{props.itemContent(i, item)}</div>
        ))}
      </div>
    )
  },
}))

function clusterMeme(id: string, clusterId: number): Meme {
  return { id, imageUrl: `/images/${id}.jpg`, text: [], tags: [], clusterId }
}

beforeEach(() => {
  // A fresh (no initialCursor) mount scrolls to top -- see the effect in
  // MemesDuplicatesList.tsx. jsdom doesn't implement window.scrollTo, so this avoids noisy
  // "Not implemented" stderr output, matching the existing pattern in MemesList.test.tsx.
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('MemesDuplicatesList', () => {
  it('calls iterateDuplicates on mount with no cursor by default', async () => {
    const api = makeMockApi()
    render(<MemesDuplicatesList memesApi={api} />)
    await waitFor(() => {
      expect(api.iterateDuplicates).toHaveBeenCalledWith(40, undefined, 0.2)
    })
  })

  it('starts from the URL-provided initialCursor', async () => {
    const api = makeMockApi()
    render(<MemesDuplicatesList memesApi={api} initialCursor="deep-link" />)
    await waitFor(() => {
      expect(api.iterateDuplicates).toHaveBeenCalledWith(40, "deep-link", 0.2)
    })
  })

  it('scrolls to top on a fresh open with no cursor (regression)', async () => {
    // Regression test: without this, a fresh open of this page (e.g. after navigating away
    // and back) left the browser's window scroll position wherever it was on the previous
    // page. Virtuoso's useWindowScroll mode reconciled its freshly-loaded content against that
    // leftover offset, which showed up as rapid scroll-jumping and a wrong cursor getting
    // written to the URL almost immediately instead of starting from the beginning.
    const api = makeMockApi()
    render(<MemesDuplicatesList memesApi={api} />)
    await waitFor(() => expect(api.iterateDuplicates).toHaveBeenCalled())
    expect(window.scrollTo).toHaveBeenCalledWith({ top: 0 })
  })

  it('does not force-scroll to top when resuming from a URL cursor', async () => {
    // The whole point of initialCursor is to preserve scroll position across a genuine
    // return-to-this-page navigation -- resuming must not snap back to the top.
    const api = makeMockApi()
    render(<MemesDuplicatesList memesApi={api} initialCursor="deep-link" />)
    await waitFor(() => expect(api.iterateDuplicates).toHaveBeenCalled())
    expect(window.scrollTo).not.toHaveBeenCalled()
  })

  it('groups same-cluster members into one row and renders them together', async () => {
    const api = makeMockApi({
      iterateDuplicates: vi.fn().mockResolvedValue({
        items: [clusterMeme('a', 1), clusterMeme('b', 1), clusterMeme('c', 2)],
        hasNext: false,
      }),
    })
    render(<MemesDuplicatesList memesApi={api} />)
    await waitFor(() => {
      expect(getCardImg('a')).toBeInTheDocument()
      expect(getCardImg('b')).toBeInTheDocument()
      expect(getCardImg('c')).toBeInTheDocument()
    })
  })

  it('shows "Nothing to show" when there are no clusters', async () => {
    render(<MemesDuplicatesList memesApi={makeMockApi()} />)
    await waitFor(() => {
      expect(screen.getByText('Nothing to show')).toBeInTheDocument()
    })
  })

  it('does not over-count a cluster that straddles an evicted page boundary (regression)', async () => {
    // Cluster 2 straddles pages 1 and 2 (member 'b' in page 1, member 'c' in page 2). When page 1
    // is evicted (on the 5th page load, with the default maxPages=4), cluster 2's row survives --
    // it just loses member 'b' -- because 'c' keeps it alive in the window. Only cluster 1's row
    // actually disappears. The row-index shift must therefore be 1, not 2 (the raw count of
    // distinct clusters page 1 happened to touch, which over-counts the surviving straddler).
    const iterateDuplicates = vi.fn()
      .mockResolvedValueOnce({ items: [clusterMeme('a', 1), clusterMeme('b', 2)], nextCursor: 'c1', hasNext: true })
      .mockResolvedValueOnce({ items: [clusterMeme('c', 2), clusterMeme('d', 3)], nextCursor: 'c2', hasNext: true })
      .mockResolvedValueOnce({ items: [clusterMeme('e', 4), clusterMeme('f', 5)], nextCursor: 'c3', hasNext: true })
      .mockResolvedValueOnce({ items: [clusterMeme('g', 6), clusterMeme('h', 7)], nextCursor: 'c4', hasNext: true })
      .mockResolvedValueOnce({ items: [clusterMeme('i', 8), clusterMeme('j', 9)], hasNext: false }) // evicts page 1
    const api = makeMockApi({ iterateDuplicates })

    render(<MemesDuplicatesList memesApi={api} />)
    await waitFor(() => expect(getCardImg('b')).toBeInTheDocument()) // mount

    for (const id of ['d', 'f', 'h', 'j']) {
      await act(async () => { capturedProps.endReached?.() })
      await waitFor(() => expect(getCardImg(id)).toBeInTheDocument())
    }
    expect(iterateDuplicates).toHaveBeenCalledTimes(5)

    expect(capturedProps.firstItemIndex).toBe(10_001)
  })

  it('does not over-count a cluster that straddles a cold-backward prepend boundary (regression)', async () => {
    // Mirror of the eviction case above, for the opposite direction: cluster 2 straddles the
    // mount page (member 'c') and the cold-backward-prepended page before it (member 'b'). The
    // prepend should only count cluster 1's row as newly added -- cluster 2 already had a row
    // before the prepend, just with fewer members.
    const iterateDuplicates = vi.fn()
      .mockResolvedValueOnce({ items: [clusterMeme('c', 2), clusterMeme('d', 3)], hasNext: false }) // mount, cursor 'mid'
      .mockResolvedValueOnce({ items: [clusterMeme('x', 1), clusterMeme('b', 2)], hasNext: false }) // cold-backward prepend
    const api = makeMockApi({ iterateDuplicates })

    render(<MemesDuplicatesList memesApi={api} initialCursor="mid" />)
    await waitFor(() => expect(getCardImg('d')).toBeInTheDocument()) // mount

    await act(async () => { capturedProps.startReached?.() })
    await waitFor(() => expect(getCardImg('x')).toBeInTheDocument())
    expect(iterateDuplicates).toHaveBeenCalledTimes(2)

    expect(capturedProps.firstItemIndex).toBe(9_999)
  })

  describe('onCursorChange row-to-cursor mapping', () => {
    afterEach(() => {
      vi.useRealTimers()
    })

    it('computes the debounced cursor from the row\'s actual item position, not its raw row index (regression)', async () => {
      vi.useFakeTimers()
      const api = makeMockApi({
        iterateDuplicates: vi.fn()
          .mockResolvedValueOnce({
            items: [clusterMeme('a', 1), clusterMeme('b', 1), clusterMeme('c', 1)], // row 0, 3 members
            nextCursor: 'cursor-2',
            hasNext: true,
          })
          .mockResolvedValueOnce({
            items: [clusterMeme('d', 2), clusterMeme('e', 2)], // row 1, item-space offset 3
            hasNext: false,
          }),
      })
      const onCursorChange = vi.fn()
      render(<MemesDuplicatesList memesApi={api} onCursorChange={onCursorChange} />)

      await act(async () => { await vi.advanceTimersByTimeAsync(0) }) // flush the initial (row 0) page load
      expect(api.iterateDuplicates).toHaveBeenCalledTimes(1)

      // Load the second page so row 1 (cluster 2) lands in a *different* page than row 0, giving
      // it a distinct cursor -- without this, both rows would resolve to the same single-page
      // cursor and the test couldn't distinguish correct (item-space) from buggy (row-space) math.
      await act(async () => {
        capturedProps.endReached?.()
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(api.iterateDuplicates).toHaveBeenCalledTimes(2)

      // Both pages loaded via forward fetches with nothing evicted, so rowFirstItemIndex and the
      // hook's own firstItemIndex are still at their shared starting value (10_000) -- row index 1
      // is therefore virtual index 10_001.
      await act(async () => {
        capturedProps.rangeChanged?.({ startIndex: 10_001 })
        await vi.advanceTimersByTimeAsync(CURSOR_DEBOUNCE_MS)
      })

      // Row-space math (the bug) would resolve virtual index 10_001 directly against item-space
      // page boundaries and land inside page 1 (items 0-2, cursor undefined). Item-space math
      // (the fix) converts row 1 to its true item offset (3), landing in page 2 -- 'cursor-2'.
      expect(onCursorChange).toHaveBeenCalledWith('cursor-2')
    })

    it('does not call onCursorChange after unmount if the debounce timer was still pending', async () => {
      vi.useFakeTimers()
      const api = makeMockApi({
        iterateDuplicates: vi.fn().mockResolvedValue({
          items: [clusterMeme('a', 1)],
          hasNext: false,
        }),
      })
      const onCursorChange = vi.fn()
      const { unmount } = render(<MemesDuplicatesList memesApi={api} onCursorChange={onCursorChange} />)

      await act(async () => { await vi.advanceTimersByTimeAsync(0) }) // flush the initial page load

      act(() => { capturedProps.rangeChanged?.({ startIndex: 10_000 }) }) // starts the debounce timer
      unmount()

      await act(async () => { await vi.advanceTimersByTimeAsync(CURSOR_DEBOUNCE_MS) })

      expect(onCursorChange).not.toHaveBeenCalled()
    })
  })
})

describe('MemesDuplicatesList dismiss/undo', () => {
  it('dismisses a cluster in place, showing member thumbnails and an inline undo button', async () => {
    const api = makeMockApi({
      iterateDuplicates: vi.fn().mockResolvedValue({
        items: [clusterMeme('a', 1), clusterMeme('b', 1)],
        facets: [], hasNext: false,
      }),
      dismissDuplicateCluster: vi.fn().mockResolvedValue({
        pairs: [{ image_id1: 'a', image_id2: 'b' }],
      }),
    })
    render(<MemesDuplicatesList memesApi={api} />)

    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select all' }))
    const button = await screen.findByRole('button', { name: 'Not duplicates' })
    fireEvent.click(button)

    await waitFor(() => {
      expect(api.dismissDuplicateCluster).toHaveBeenCalledWith(1)
    })
    expect(await screen.findByText('Marked as not duplicates')).toBeInTheDocument()
    // Member thumbnails stay visible on the dismissed row so distinct clusters remain
    // visually distinguishable, rather than collapsing to identical placeholder text.
    expect(screen.getByAltText('a')).toBeInTheDocument()
    expect(screen.getByAltText('b')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument()
  })

  it('undoes a dismissal in place and restores the row', async () => {
    const api = makeMockApi({
      iterateDuplicates: vi.fn().mockResolvedValue({
        items: [clusterMeme('a', 1), clusterMeme('b', 1)],
        facets: [], hasNext: false,
      }),
      dismissDuplicateCluster: vi.fn().mockResolvedValue({
        pairs: [{ image_id1: 'a', image_id2: 'b' }],
      }),
      undoDismissDuplicates: vi.fn().mockResolvedValue(undefined),
    })
    render(<MemesDuplicatesList memesApi={api} />)

    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select all' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Not duplicates' }))
    await screen.findByText('Marked as not duplicates')

    fireEvent.click(screen.getByRole('button', { name: 'Undo' }))

    await waitFor(() => {
      expect(api.undoDismissDuplicates).toHaveBeenCalledWith([{ image_id1: 'a', image_id2: 'b' }])
    })
    expect(await screen.findByRole('button', { name: 'Not duplicates' })).toBeInTheDocument()
  })

  it('keeps each dismissed cluster independently undoable, not just the most recent', async () => {
    const api = makeMockApi({
      iterateDuplicates: vi.fn().mockResolvedValue({
        items: [
          clusterMeme('a', 1), clusterMeme('b', 1),
          clusterMeme('c', 2), clusterMeme('d', 2),
        ],
        facets: [], hasNext: false,
      }),
      dismissDuplicateCluster: vi.fn().mockImplementation((clusterId: number) =>
        Promise.resolve({
          pairs: clusterId === 1
            ? [{ image_id1: 'a', image_id2: 'b' }]
            : [{ image_id1: 'c', image_id2: 'd' }],
        })
      ),
      undoDismissDuplicates: vi.fn().mockResolvedValue(undefined),
    })
    render(<MemesDuplicatesList memesApi={api} />)

    const selectAllCheckboxes = await screen.findAllByRole('checkbox', { name: 'Select all' })
    expect(selectAllCheckboxes).toHaveLength(2)
    fireEvent.click(selectAllCheckboxes[0])
    fireEvent.click(selectAllCheckboxes[1])

    const dismissButtons = await screen.findAllByRole('button', { name: 'Not duplicates' })
    expect(dismissButtons).toHaveLength(2)

    fireEvent.click(dismissButtons[0])
    await waitFor(() => expect(api.dismissDuplicateCluster).toHaveBeenCalledWith(1))
    fireEvent.click(await screen.findByRole('button', { name: 'Not duplicates' })) // cluster 2's, now the only one left
    await waitFor(() => expect(api.dismissDuplicateCluster).toHaveBeenCalledWith(2))

    // Both rows dismissed, each with its own working Undo -- not just the last one.
    expect(screen.getAllByText('Marked as not duplicates')).toHaveLength(2)
    const undoButtons = screen.getAllByRole('button', { name: 'Undo' })
    expect(undoButtons).toHaveLength(2)

    fireEvent.click(undoButtons[0]) // undo cluster 1 specifically
    await waitFor(() => {
      expect(api.undoDismissDuplicates).toHaveBeenCalledWith([{ image_id1: 'a', image_id2: 'b' }])
    })

    // Cluster 1's row is back to normal; cluster 2's stays dismissed with its own Undo intact.
    expect(await screen.findByRole('button', { name: 'Not duplicates' })).toBeInTheDocument()
    expect(screen.getAllByText('Marked as not duplicates')).toHaveLength(1)
    expect(screen.getAllByRole('button', { name: 'Undo' })).toHaveLength(1)
  })
})

// The card also exposes its OCR excerpt as a visually hidden image description; the Details panel is the other copy.
const detailsText = () => screen.queryAllByText('alpha words (0.9)').filter(el => !el.classList.contains('sr-only'))

describe('MemesDuplicatesList details panel', () => {
  async function renderCluster(overrides = {}) {
    const members = [
      { ...clusterMeme('a', 1), text: ['alpha words (0.9)'] },
      { ...clusterMeme('b', 1), text: [] },
    ]
    const api = makeMockApi({
      iterateDuplicates: vi.fn().mockResolvedValue({ items: members, hasNext: false, facets: [] }),
      ...overrides,
    })
    render(<MemesDuplicatesList memesApi={api} />)
    await screen.findByRole('button', { name: 'Details' })
    return api
  }

  it('is collapsed by default and fetches nothing until opened', async () => {
    const api = await renderCluster()
    expect(detailsText()).toHaveLength(0)
    expect(api.getClusterSimilarity).not.toHaveBeenCalled()
  })

  it('opening Details shows member OCR text and fetches once', async () => {
    const api = await renderCluster()
    const toggle = screen.getByRole('button', { name: 'Details' })
    expect(toggle.className).toContain('min-h-11')
    fireEvent.click(toggle)
    await waitFor(() => expect(detailsText()).toHaveLength(1))
    await waitFor(() => expect(api.getClusterSimilarity).toHaveBeenCalledTimes(1))
    expect(api.getClusterSimilarity).toHaveBeenCalledWith(1)
  })

  it('closing and reopening does not fetch again', async () => {
    const api = await renderCluster()
    fireEvent.click(screen.getByRole('button', { name: 'Details' }))
    await waitFor(() => expect(detailsText()).toHaveLength(1))
    fireEvent.click(screen.getByRole('button', { name: 'Details' }))
    fireEvent.click(screen.getByRole('button', { name: 'Details' }))
    await waitFor(() => expect(api.getClusterSimilarity).toHaveBeenCalledTimes(1))
  })

  it('selecting two members after opening Details still makes one request', async () => {
    const api = await renderCluster()
    fireEvent.click(screen.getByRole('button', { name: 'Details' }))
    await waitFor(() => expect(detailsText()).toHaveLength(1))
    fireEvent.click(screen.getByLabelText('Select all'))
    await waitFor(() => expect(api.getClusterSimilarity).toHaveBeenCalledTimes(1))
  })

  it('shows a retry after a failed fetch and recovers', async () => {
    const getClusterSimilarity = vi.fn()
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValueOnce({ pairs: [], capped: false })
    await renderCluster({ getClusterSimilarity })
    fireEvent.click(screen.getByRole('button', { name: 'Details' }))
    fireEvent.click(await screen.findByRole('button', { name: /retry/i }))
    await waitFor(() => expect(screen.queryByRole('button', { name: /retry/i })).not.toBeInTheDocument())
    expect(getClusterSimilarity).toHaveBeenCalledTimes(2)
  })

  it('a card badge with a null overlap shows no score and does not crash', async () => {
    const getClusterSimilarity = vi.fn().mockResolvedValue({
      pairs: [{ image_id1: 'a', image_id2: 'b', overlap: null, candidates: [] }], capped: false,
    })
    await renderCluster({ getClusterSimilarity })
    fireEvent.click(screen.getByLabelText('Select all'))
    await waitFor(() => expect(getClusterSimilarity).toHaveBeenCalled())
    expect(screen.queryByText(/NaN/)).not.toBeInTheDocument()
  })
})

describe('MemesDuplicatesList partial selection', () => {
  it('leaves the Not duplicates button disabled until 2+ members are selected', async () => {
    const api = makeMockApi({
      iterateDuplicates: vi.fn().mockResolvedValue({
        items: [clusterMeme('a', 1), clusterMeme('b', 1), clusterMeme('c', 1)],
        facets: [], hasNext: false,
      }),
    })
    render(<MemesDuplicatesList memesApi={api} />)

    const notDuplicatesButton = await screen.findByRole('button', { name: 'Not duplicates' })
    expect(notDuplicatesButton).toBeDisabled()

    const checkboxes = await screen.findAllByRole('checkbox', { name: 'Select' })
    fireEvent.click(checkboxes[0])
    expect(notDuplicatesButton).toBeDisabled()

    fireEvent.click(checkboxes[1])
    expect(notDuplicatesButton).not.toBeDisabled()
  })

  it('dismisses only the selected subset, leaving unselected members visible', async () => {
    const api = makeMockApi({
      iterateDuplicates: vi.fn().mockResolvedValue({
        items: [clusterMeme('a', 1), clusterMeme('b', 1), clusterMeme('c', 1)],
        facets: [], hasNext: false,
      }),
      dismissDuplicateCluster: vi.fn().mockResolvedValue({
        pairs: [{ image_id1: 'a', image_id2: 'b' }],
      }),
    })
    render(<MemesDuplicatesList memesApi={api} />)

    const checkboxes = await screen.findAllByRole('checkbox', { name: 'Select' })
    fireEvent.click(checkboxes[0])
    fireEvent.click(checkboxes[1])
    fireEvent.click(await screen.findByRole('button', { name: 'Not duplicates' }))

    await waitFor(() => {
      expect(api.dismissDuplicateCluster).toHaveBeenCalledWith(1, ['a', 'b'])
    })
    // c was never selected -- the row is NOT fully collapsed, c's card is still rendered
    expect(screen.queryByText('Marked as not duplicates')).not.toBeInTheDocument()
    expect(getCardImg('c')).toBeInTheDocument()
  })

  it('requires exactly one keeper before enabling "Duplicates — keep best"', async () => {
    const api = makeMockApi({
      iterateDuplicates: vi.fn().mockResolvedValue({
        items: [clusterMeme('a', 1), clusterMeme('b', 1)],
        facets: [], hasNext: false,
      }),
    })
    render(<MemesDuplicatesList memesApi={api} />)

    const checkboxes = await screen.findAllByRole('checkbox', { name: 'Select' })
    fireEvent.click(checkboxes[0])
    fireEvent.click(checkboxes[1])
    const keepBestButton = await screen.findByRole('button', { name: 'Duplicates — keep best' })
    expect(keepBestButton).toBeDisabled()

    const keeperRadios = await screen.findAllByRole('radio', { name: 'Keeper' })
    fireEvent.click(keeperRadios[0])
    expect(keepBestButton).not.toBeDisabled()
  })

  it('flags every selected non-keeper with reason duplicate_review, and undo unflags exactly those', async () => {
    const api = makeMockApi({
      iterateDuplicates: vi.fn().mockResolvedValue({
        items: [clusterMeme('a', 1), clusterMeme('b', 1), clusterMeme('c', 1)],
        facets: [], hasNext: false,
      }),
      markImageIsFlagged: vi.fn().mockResolvedValue(undefined),
      unmarkImageIsFlagged: vi.fn().mockResolvedValue(undefined),
    })
    render(<MemesDuplicatesList memesApi={api} />)

    const checkboxes = await screen.findAllByRole('checkbox', { name: 'Select' })
    fireEvent.click(checkboxes[0])  // a
    fireEvent.click(checkboxes[1])  // b
    const keeperRadios = await screen.findAllByRole('radio', { name: 'Keeper' })
    fireEvent.click(keeperRadios[0])  // a is keeper
    fireEvent.click(await screen.findByRole('button', { name: 'Duplicates — keep best' }))

    await waitFor(() => {
      expect(api.markImageIsFlagged).toHaveBeenCalledWith('b', 'duplicate_review', 'a')
    })
    const flaggedIds = vi.mocked(api.markImageIsFlagged).mock.calls.map(c => c[0])
    expect(flaggedIds).toContain('b')
    expect(flaggedIds.every(id => id !== 'a')).toBe(true)

    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }))
    await waitFor(() => {
      expect(api.unmarkImageIsFlagged).toHaveBeenCalledWith('b')
    })
    expect(api.unmarkImageIsFlagged).not.toHaveBeenCalledWith('a')
  })

  it('shows a one-line hint on how Select, Keeper and Flag fit together', async () => {
    const api = makeMockApi({
      iterateDuplicates: vi.fn().mockResolvedValue({
        items: [clusterMeme('a', 1), clusterMeme('b', 1)],
        facets: [], hasNext: false,
      }),
    })
    render(<MemesDuplicatesList memesApi={api} />)

    const hint = await screen.findByTestId('duplicates-hint')
    expect(hint).toHaveTextContent('Select the images to judge')
    expect(hint).toHaveTextContent('Flag')
  })

  it('"Select all" toggles off an already-fully-selected row instead of being a no-op', async () => {
    const api = makeMockApi({
      iterateDuplicates: vi.fn().mockResolvedValue({
        items: [clusterMeme('a', 1), clusterMeme('b', 1)],
        facets: [], hasNext: false,
      }),
    })
    render(<MemesDuplicatesList memesApi={api} />)

    const selectAllCheckbox = await screen.findByRole('checkbox', { name: 'Select all' })
    fireEvent.click(selectAllCheckbox)
    expect(selectAllCheckbox).toBeChecked()
    const notDuplicatesButton = await screen.findByRole('button', { name: 'Not duplicates' })
    expect(notDuplicatesButton).not.toBeDisabled()

    fireEvent.click(selectAllCheckbox)

    expect(selectAllCheckbox).not.toBeChecked()
    expect(notDuplicatesButton).toBeDisabled()
  })

  it('labels a fully-resolved row that mixed dismiss and keep-best differently from a pure dismiss', async () => {
    const api = makeMockApi({
      iterateDuplicates: vi.fn().mockResolvedValue({
        items: [clusterMeme('a', 1), clusterMeme('b', 1), clusterMeme('c', 1)],
        facets: [], hasNext: false,
      }),
      markImageIsFlagged: vi.fn().mockResolvedValue(undefined),
      dismissDuplicateCluster: vi.fn().mockResolvedValue({
        pairs: [{ image_id1: 'a', image_id2: 'c' }],
      }),
    })
    render(<MemesDuplicatesList memesApi={api} />)

    // Keep-best resolves b (a stays the keeper, still visible).
    const checkboxes = await screen.findAllByRole('checkbox', { name: 'Select' })
    fireEvent.click(checkboxes[0])  // a
    fireEvent.click(checkboxes[1])  // b
    fireEvent.click((await screen.findAllByRole('radio', { name: 'Keeper' }))[0])  // a is keeper
    fireEvent.click(await screen.findByRole('button', { name: 'Duplicates — keep best' }))
    await waitFor(() => expect(api.markImageIsFlagged).toHaveBeenCalledWith('b', 'duplicate_review', 'a'))

    // Then a dismiss resolves the last two remaining (a, c), fully resolving the row.
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select all' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Not duplicates' }))

    expect(await screen.findByText('Resolved (not duplicates + kept best)')).toBeInTheDocument()
    expect(screen.queryByText('Marked as not duplicates')).not.toBeInTheDocument()
  })
})
