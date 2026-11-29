import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom'
import IngestionReviewPage from './IngestionReviewPage'
import { makeMockApi } from '../test/mockApi'
import { BulkRequiredError, type MemesApi } from '../api/MemesApi'
import type {
  IngestionBulk, IngestionClusterPage, IngestionCluster, IngestionRunStatus, IngestionTierBReviewItem,
} from '../types/generated/all'

function bulk(id: string, overrides: Partial<IngestionBulk> = {}): IngestionBulk {
  return {
    id, name: `bulk ${id}`, status: 'open', stage: 'tier_a_review', created_at: '2026-11-29T00:00:00Z',
    completed_at: null, merged_into: null, stats: {}, pending_count: 5, tier_remaining: 3, job_running: false,
    ...overrides,
  }
}

// Every test that is not about bulks sees one open bulk "r1" (the run status below carries run_id r1).
function makeApi(overrides: Partial<MemesApi> = {}): MemesApi {
  return makeMockApi({
    listIngestionBulks: vi.fn().mockResolvedValue({ items: [bulk('r1')] }),
    ...overrides,
  })
}

function Where() {
  const loc = useLocation()
  return <div data-testid="where">{loc.search}</div>
}

// IngestionReviewPage keeps the selected bulk in the URL, so it needs a router.
function renderPage(api: MemesApi, initial = '/ingestion') {
  return render(
    <MemoryRouter initialEntries={[initial]}>
      <IngestionReviewPage memesApi={api} />
      <Where />
    </MemoryRouter>
  )
}

// Virtuoso mock: mirrors src/components/MemesDuplicatesList.test.tsx. The mock never calls the
// callback props itself -- it captures `endReached` so the pagination tests can drive it, and
// renders every item so assertions can find them (jsdom has no real scrolling).
const capturedProps: { endReached?: () => void } = {}
vi.mock('react-virtuoso', () => ({
  Virtuoso: (props: {
    data: unknown[]
    itemContent: (index: number, item: unknown) => React.ReactNode
    endReached?: () => void
  }) => {
    capturedProps.endReached = props.endReached
    return <div>{props.data.map((item, i) => <div key={i}>{props.itemContent(i, item)}</div>)}</div>
  },
}))

const runStatus: IngestionRunStatus = {
  run_id: 'r1', status: 'started', stage: 'tier_a_review', stats: {}, tier_remaining: null, blocked_total: null,
  created_at: '', completed_at: null,
}

function cl(id: string, dist = 0.05): IngestionCluster {
  return {
    members: [
      { image_id: `${id}-1`, filename: `${id}-1.jpg`, status: 'pending', ocr_text: 'текст' },
      { image_id: `${id}-2`, filename: `${id}-2.jpg`, status: 'active', ocr_text: 'текст' },
    ],
    edges: [{ image_id1: `${id}-1`, image_id2: `${id}-2`, distance: dist, match_source: 'clip', distance_source: 'clip' }],
    total_members: 2,
  }
}
const page = (items: IngestionCluster[], next: string | null = null): IngestionClusterPage =>
  ({ items, next_cursor: next, has_next: next !== null })

const tierBStatus = { ...runStatus, stage: 'tier_b_review' }

function tbItem(sid: string, candIds: [string, 'pending' | 'active'][], dist = 0.08): IngestionTierBReviewItem {
  return {
    image: { image_id: sid, filename: `${sid}.jpg`, status: 'pending', ocr_text: null },
    candidates: candIds.map(([cid, st], i) => ({
      member: { image_id: cid, filename: `${cid}.jpg`, status: st, ocr_text: null },
      distance: dist + i * 0.01, match_source: 'in_batch', distance_source: 'clip',
    })),
    total_candidates: candIds.length,
  }
}
const tbPage = (items: IngestionTierBReviewItem[], next: string | null = null) =>
  ({ items, next_cursor: next, has_next: next !== null })

beforeEach(() => {
  capturedProps.endReached = undefined
  vi.clearAllMocks()
})

describe('IngestionReviewPage', () => {
  it('loads the first page and renders clusters', async () => {
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters: vi.fn().mockResolvedValue(page([cl('a'), cl('b')])),
    })
    renderPage(api)
    expect(await screen.findByText('a-1.jpg')).toBeInTheDocument()
    expect(screen.getByText('b-1.jpg')).toBeInTheDocument()
    expect(api.getIngestionClusters).toHaveBeenCalledWith('tier_a', undefined, 'r1')
  })

  it('shows the full OCR text for a member, not a clamped preview', async () => {
    const longOcr = 'Очень длинный текст который никогда не должен обрезаться в этом интерфейсе полностью'
    const clWithOcr: IngestionCluster = {
      members: [{ image_id: 'x-1', filename: 'x-1.jpg', status: 'pending', ocr_text: longOcr }],
      edges: [],
      total_members: 1,
    }
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters: vi.fn().mockResolvedValue(page([clWithOcr])),
    })
    renderPage(api)
    expect(await screen.findByText(longOcr)).toBeInTheDocument()
    expect(document.querySelector('.line-clamp-3')).toBeNull()
  })

  it('fetches the next page when the list end is reached', async () => {
    const getIngestionClusters = vi.fn()
      .mockResolvedValueOnce(page([cl('a')], 'CURSOR1'))
      .mockResolvedValueOnce(page([cl('b')]))
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters,
    })
    renderPage(api)
    await screen.findByText('a-1.jpg')

    await act(async () => { capturedProps.endReached?.() })

    await waitFor(() => expect(getIngestionClusters).toHaveBeenCalledWith('tier_a', 'CURSOR1', 'r1'))
    expect(await screen.findByText('b-1.jpg')).toBeInTheDocument()
  })

  it('exposes a "Load more" button while more pages remain and fetches on click', async () => {
    const getIngestionClusters = vi.fn()
      .mockResolvedValueOnce(page([cl('a')], 'CURSOR1'))
      .mockResolvedValueOnce(page([cl('b')]))
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters,
    })
    renderPage(api)
    await screen.findByText('a-1.jpg')

    await userEvent.click(screen.getByRole('button', { name: /load more/i }))

    await waitFor(() => expect(getIngestionClusters).toHaveBeenCalledWith('tier_a', 'CURSOR1', 'r1'))
    expect(await screen.findByText('b-1.jpg')).toBeInTheDocument()
    // last page reached -- the button is gone
    expect(screen.queryByRole('button', { name: /load more/i })).toBeNull()
  })

  it('optimistically removes a fully-resolved cluster on submit and does not refetch page 1', async () => {
    const getIngestionClusters = vi.fn().mockResolvedValue(page([cl('a'), cl('b')]))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({ rejected: ['a-1'], kept: [], failed: [], move_failed: [] })
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters, resolveIngestionCluster,
    })
    renderPage(api)
    await screen.findByText('a-1.jpg')
    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[0])
    await userEvent.click(screen.getAllByRole('button', { name: /^submit decisions$/i })[0])
    await waitFor(() => expect(screen.queryByText('a-1.jpg')).toBeNull())
    expect(screen.getByText('b-1.jpg')).toBeInTheDocument()
    expect(getIngestionClusters).toHaveBeenCalledTimes(1) // no reload on the happy path
  })

  it('keeps "Submitting…" on the submitted cluster, not whatever slides into its list slot', async () => {
    // Regression: `submitting` must be keyed by the cluster object. With an index key, removing
    // cluster a mid-request shifts cluster b into index 0 and b's button wrongly shows "Submitting…".
    const getIngestionClusters = vi.fn().mockResolvedValue(page([cl('a'), cl('b')]))
    const resolveIngestionCluster = vi.fn().mockImplementation(() => new Promise(() => {})) // never resolves
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters, resolveIngestionCluster,
    })
    renderPage(api)
    await screen.findByText('a-1.jpg')
    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[0]) // a-1
    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[1]) // b-1
    await userEvent.click(screen.getAllByRole('button', { name: /^submit decisions$/i })[0]) // submit cluster a

    await waitFor(() => expect(screen.queryByText('a-1.jpg')).toBeNull()) // a optimistically removed
    const bSubmit = screen.getByRole('button', { name: /^submit decisions$/i }) // only cluster b's remains
    expect(bSubmit).toBeEnabled()
    expect(bSubmit).toHaveTextContent(/^submit decisions$/i) // not "Submitting…"
  })

  it('prunes a decision the server silently skipped so it cannot be resubmitted', async () => {
    // The backend can resolve a submitted decision to a no-op (target no longer pending -- e.g.
    // reject_image's own guard returns None): the id comes back in none of
    // rejected/kept/failed/move_failed. The payload-scoped prune must still clear it.
    const clMixed: IngestionCluster = {
      members: [
        { image_id: 'm-1', filename: 'm-1.jpg', status: 'pending', ocr_text: null },
        { image_id: 'm-2', filename: 'm-2.jpg', status: 'pending', ocr_text: null },
        { image_id: 'm-3', filename: 'm-3.jpg', status: 'active', ocr_text: null },
      ],
      edges: [],
      total_members: 3,
    }
    const getIngestionClusters = vi.fn().mockResolvedValue(page([clMixed]))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({ rejected: [], kept: [], failed: [], move_failed: [] })
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters, resolveIngestionCluster,
    })
    renderPage(api)
    await screen.findByText('m-1.jpg')

    // decide only m-1 -> cluster is not fully resolved -> not optimistically removed -> stays visible
    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[0])
    expect(screen.getAllByRole('button', { name: /^reject$/i })[0].className).toContain('bg-red-600')
    await userEvent.click(screen.getByRole('button', { name: /^submit decisions$/i }))

    await waitFor(() => expect(resolveIngestionCluster).toHaveBeenCalledTimes(1))
    await waitFor(() =>
      expect(screen.getAllByRole('button', { name: /^reject$/i })[0].className).not.toContain('bg-red-600')
    )
    expect(getIngestionClusters).toHaveBeenCalledTimes(1) // no reload
    expect(screen.queryByText(/Submit all decisions/i)).toBeNull() // no decision left anywhere
  })

  it('does not offer decisions for a member a reload shows is already resolved', async () => {
    // Regression (decision-staleness guard): after a member is resolved, a reload that returns it
    // as read-only `active` context must not carry a prior decision forward or show Keep/Reject.
    const clA: IngestionCluster = {
      members: [{ image_id: 'p-1', filename: 'p-1.jpg', status: 'pending', ocr_text: null }], edges: [], total_members: 1,
    }
    const clB: IngestionCluster = {
      members: [{ image_id: 'p-2', filename: 'p-2.jpg', status: 'pending', ocr_text: null }], edges: [], total_members: 1,
    }
    const clAfter: IngestionCluster = {
      members: [
        { image_id: 'p-2', filename: 'p-2.jpg', status: 'active', ocr_text: null },
        { image_id: 'p-3', filename: 'p-3.jpg', status: 'pending', ocr_text: null },
      ],
      edges: [],
      total_members: 2,
    }
    const getIngestionClusters = vi.fn()
      .mockResolvedValueOnce(page([clA, clB]))
      .mockResolvedValueOnce(page([clAfter]))
    const resolveIngestionCluster = vi.fn()
      .mockResolvedValueOnce({ rejected: ['p-1'], kept: [], failed: [], move_failed: [] })
      .mockResolvedValueOnce({ rejected: ['p-2'], kept: [], failed: [], move_failed: [] })
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters, resolveIngestionCluster,
    })
    renderPage(api)
    await screen.findByText('p-1.jpg')

    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[0]) // p-1
    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[1]) // p-2 (left un-submitted for now)
    await userEvent.click(screen.getAllByRole('button', { name: /^submit decisions$/i })[0]) // submit clA
    await waitFor(() => expect(screen.queryByText('p-1.jpg')).toBeNull())

    await userEvent.click(screen.getByRole('button', { name: /^submit decisions$/i })) // submit clB -> empties queue -> reload
    await waitFor(() => expect(getIngestionClusters).toHaveBeenCalledTimes(2))
    await screen.findByText('p-3.jpg')

    expect(screen.getAllByRole('button', { name: /^reject$/i })).toHaveLength(1) // only p-3 is actionable
    expect(screen.queryByText(/Submit all decisions/i)).toBeNull()
  })

  it('Tier B "Keep all" then "Submit decisions" sends keep for the subject and each pending candidate', async () => {
    const getIngestionRunStatus = vi.fn().mockResolvedValue(tierBStatus)
    const getIngestionTierBReview = vi.fn().mockResolvedValue(tbPage([
      tbItem('s1', [['c1', 'pending'], ['c2', 'active'], ['c3', 'pending']]),
    ]))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({ rejected: [], kept: ['s1', 'c1', 'c3'], failed: [], move_failed: [] })
    renderPage(makeApi({ getIngestionRunStatus, getIngestionTierBReview, resolveIngestionCluster }))
    await screen.findByText('s1.jpg')

    await userEvent.click(screen.getByRole('button', { name: /^keep all$/i }))
    await userEvent.click(screen.getByRole('button', { name: /^submit decisions$/i }))

    await waitFor(() => expect(resolveIngestionCluster).toHaveBeenCalledTimes(1))
    const [tier, payload] = resolveIngestionCluster.mock.calls[0]
    expect(tier).toBe('tier_b')
    expect(payload).toHaveLength(3)
    expect(payload).toEqual(expect.arrayContaining([
      { image_id: 's1', decision: 'keep' }, { image_id: 'c1', decision: 'keep' }, { image_id: 'c3', decision: 'keep' },
    ]))
  })

  it('Tier B "Keep all" sets keep even on members already marked keep (it does not toggle them off)', async () => {
    const getIngestionRunStatus = vi.fn().mockResolvedValue(tierBStatus)
    const getIngestionTierBReview = vi.fn().mockResolvedValue(tbPage([tbItem('s1', [['c1', 'pending']])]))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({ rejected: [], kept: ['s1', 'c1'], failed: [], move_failed: [] })
    renderPage(makeApi({ getIngestionRunStatus, getIngestionTierBReview, resolveIngestionCluster }))
    await screen.findByText('s1.jpg')

    await userEvent.click(screen.getAllByRole('button', { name: /^keep$/i })[0]) // subject only
    await userEvent.click(screen.getByRole('button', { name: /^keep all$/i }))
    await userEvent.click(screen.getByRole('button', { name: /^submit decisions$/i }))

    await waitFor(() => expect(resolveIngestionCluster).toHaveBeenCalledTimes(1))
    expect(resolveIngestionCluster.mock.calls[0][1]).toEqual(expect.arrayContaining([
      { image_id: 's1', decision: 'keep' }, { image_id: 'c1', decision: 'keep' },
    ]))
    expect(resolveIngestionCluster.mock.calls[0][1]).toHaveLength(2)
  })

  it('reloads the queue when the last visible cluster is resolved and no more pages remain', async () => {
    const getIngestionRunStatus = vi.fn()
      .mockResolvedValueOnce(runStatus)
      .mockResolvedValueOnce({ ...runStatus, stage: 'tier_b_review' })
    const getIngestionClusters = vi.fn().mockResolvedValueOnce(page([cl('a')]))
    const getIngestionTierBReview = vi.fn().mockResolvedValue(tbPage([]))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({ rejected: ['a-1'], kept: [], failed: [], move_failed: [] })
    const api = makeApi({ getIngestionRunStatus, getIngestionClusters, getIngestionTierBReview, resolveIngestionCluster })
    renderPage(api)
    await screen.findByText('a-1.jpg')
    await userEvent.click(screen.getByRole('button', { name: /^reject$/i }))
    await userEvent.click(screen.getByRole('button', { name: /^submit decisions$/i }))

    // last visible cluster resolved + no more pages -> the page reloads and, because run status
    // has advanced, the reload pulls the Tier B queue rather than a second cluster fetch.
    await waitFor(() => expect(getIngestionRunStatus).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(getIngestionTierBReview).toHaveBeenCalled())
    expect(getIngestionClusters).toHaveBeenCalledTimes(1)
    expect(await screen.findByText('Ingestion Review — Tier B')).toBeInTheDocument()
  })

  it('reloads (page 1) when "Submit all" clears the loaded page but more pages remain', async () => {
    // Regression: without the reload, clusters.length === 0 unmounts <Virtuoso> (endReached dead),
    // the "no clusters" message needs !hasNext, and the old reload gate needed !hasNext too --
    // leaving just a bare "Load more" button. The reload pulls the next page-1 work instead.
    const getIngestionClusters = vi.fn()
      .mockResolvedValueOnce(page([cl('a'), cl('b')], 'CURSOR1')) // has_next: true
      .mockResolvedValueOnce(page([cl('c')]))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({ rejected: ['a-1', 'b-1'], kept: [], failed: [], move_failed: [] })
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters, resolveIngestionCluster,
    })
    renderPage(api)
    await screen.findByText('a-1.jpg')
    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[0])
    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[1])
    await userEvent.click(screen.getByRole('button', { name: /submit all decisions/i }))
    await userEvent.click(screen.getByRole('button', { name: /confirm/i }))

    await waitFor(() => expect(getIngestionClusters).toHaveBeenCalledTimes(2))
    expect(await screen.findByText('c-1.jpg')).toBeInTheDocument()
    expect(screen.queryByText('a-1.jpg')).toBeNull()
  })

  it('renders and submits across several small clusters split from one blob', async () => {
    // three subgroups the server split out of one union-find component
    const subgroups: IngestionCluster[] = [1, 2, 3].map((n) => ({
      members: [{ image_id: `s${n}-1`, filename: `s${n}-1.jpg`, status: 'pending', ocr_text: null }],
      edges: [],
      total_members: 1,
    }))
    const getIngestionClusters = vi.fn().mockResolvedValue(page(subgroups))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({
      rejected: ['s1-1', 's2-1', 's3-1'], kept: [], failed: [], move_failed: [],
    })
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters, resolveIngestionCluster,
    })
    renderPage(api)
    await screen.findByText('s1-1.jpg')
    expect(screen.getByText('s2-1.jpg')).toBeInTheDocument()
    expect(screen.getByText('s3-1.jpg')).toBeInTheDocument()

    for (const btn of screen.getAllByRole('button', { name: /^reject$/i })) {
      await userEvent.click(btn)
    }
    await userEvent.click(screen.getByRole('button', { name: /submit all decisions/i }))
    await userEvent.click(screen.getByRole('button', { name: /confirm/i }))

    await waitFor(() => {
      const [, payload] = resolveIngestionCluster.mock.calls[0]
      expect(payload).toHaveLength(3)
    })
  })

  it('submits only the decided members of a cluster, not the ones left unchanged', async () => {
    const cl3: IngestionCluster = {
      members: [
        { image_id: 'q-1', filename: 'q-1.jpg', status: 'pending', ocr_text: null },
        { image_id: 'q-2', filename: 'q-2.jpg', status: 'pending', ocr_text: null },
        { image_id: 'q-3', filename: 'q-3.jpg', status: 'pending', ocr_text: null },
      ],
      edges: [],
      total_members: 3,
    }
    const getIngestionClusters = vi.fn().mockResolvedValue(page([cl3]))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({ rejected: ['q-1'], kept: [], failed: [], move_failed: [] })
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters, resolveIngestionCluster,
    })
    renderPage(api)
    await screen.findByText('q-1.jpg')

    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[0]) // q-1 only
    await userEvent.click(screen.getByRole('button', { name: /^submit decisions$/i }))

    await waitFor(() => expect(resolveIngestionCluster).toHaveBeenCalledTimes(1))
    // exactly the one decided member -- q-2 and q-3 (left unchanged) are not in the payload
    expect(resolveIngestionCluster).toHaveBeenCalledWith('tier_a', [{ image_id: 'q-1', decision: 'reject' }], 'r1')
  })

  it('"Submit all" resolves a partial cluster and a full one together, keeping the partial visible', async () => {
    const partial: IngestionCluster = {
      members: [
        { image_id: 'p-1', filename: 'p-1.jpg', status: 'pending', ocr_text: null },
        { image_id: 'p-2', filename: 'p-2.jpg', status: 'pending', ocr_text: null },
      ],
      edges: [],
      total_members: 2,
    }
    const getIngestionClusters = vi.fn().mockResolvedValue(page([partial, cl('f')]))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({ rejected: ['p-1', 'f-1'], kept: [], failed: [], move_failed: [] })
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters, resolveIngestionCluster,
    })
    renderPage(api)
    await screen.findByText('p-1.jpg')

    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[0]) // p-1 (partial: p-2 left)
    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[2]) // f-1 (fully resolves cl('f'))
    await userEvent.click(screen.getByRole('button', { name: /submit all decisions/i })) // arm confirm
    await userEvent.click(screen.getByRole('button', { name: /confirm/i }))

    await waitFor(() => expect(resolveIngestionCluster).toHaveBeenCalledTimes(1))
    const [, payload] = resolveIngestionCluster.mock.calls[0]
    expect(payload).toEqual(expect.arrayContaining([
      { image_id: 'p-1', decision: 'reject' }, { image_id: 'f-1', decision: 'reject' },
    ]))
    expect(payload).toHaveLength(2) // p-2, left unchanged, is not submitted

    // the fully-resolved cluster is gone; the partial one stays with its undecided member actionable
    await waitFor(() => expect(screen.queryByText('f-1.jpg')).toBeNull())
    expect(screen.getByText('p-1.jpg')).toBeInTheDocument()
    expect(screen.getByText('p-1.jpg').parentElement).toHaveTextContent('rejected') // decided -> read-only
    expect(screen.getByRole('button', { name: /^reject$/i })).toBeInTheDocument() // p-2 still decidable
    expect(getIngestionClusters).toHaveBeenCalledTimes(1) // partial cluster still visible -> no reload
  })

  it('flips just-resolved members of a surviving cluster to read-only context', async () => {
    // A partially-resolved cluster stays in the list; its resolved members must stop offering
    // Keep/Reject (else, with the decision highlight pruned, the tile reads as "submit failed").
    const cl3: IngestionCluster = {
      members: [
        { image_id: 'q-1', filename: 'q-1.jpg', status: 'pending', ocr_text: null },
        { image_id: 'q-2', filename: 'q-2.jpg', status: 'pending', ocr_text: null },
        { image_id: 'q-3', filename: 'q-3.jpg', status: 'pending', ocr_text: null },
      ],
      edges: [],
      total_members: 3,
    }
    const getIngestionClusters = vi.fn().mockResolvedValue(page([cl3]))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({ rejected: ['q-1'], kept: ['q-2'], failed: [], move_failed: [] })
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters, resolveIngestionCluster,
    })
    renderPage(api)
    await screen.findByText('q-1.jpg')

    expect(screen.getAllByRole('button', { name: /^reject$/i })).toHaveLength(3)
    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[0]) // q-1
    await userEvent.click(screen.getAllByRole('button', { name: /^keep$/i })[1]) // q-2
    await userEvent.click(screen.getByRole('button', { name: /^submit decisions$/i }))

    await waitFor(() => expect(resolveIngestionCluster).toHaveBeenCalledTimes(1))
    // q-1 and q-2 lose their controls; q-3 keeps its; the cluster stays in the list.
    await waitFor(() => expect(screen.getAllByRole('button', { name: /^reject$/i })).toHaveLength(1))
    expect(screen.getByText('q-1.jpg')).toBeInTheDocument()
    // status label stays truthful per the server outcome, not a blanket "active"
    expect(screen.getByText('q-1.jpg').parentElement).toHaveTextContent('rejected')
    expect(screen.getByText('q-2.jpg').parentElement).toHaveTextContent('active')
    expect(getIngestionClusters).toHaveBeenCalledTimes(1) // no reload -- cluster still visible
  })

  it('re-inserts the cluster and shows a message when the server reports a failed decision', async () => {
    const getIngestionClusters = vi.fn().mockResolvedValue(page([cl('a')]))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({
      rejected: [], kept: [], failed: [{ image_id: 'a-1', decision: 'reject', error: 'boom' }], move_failed: [],
    })
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters, resolveIngestionCluster,
    })
    renderPage(api)
    await screen.findByText('a-1.jpg')
    await userEvent.click(screen.getByRole('button', { name: /^reject$/i }))
    await userEvent.click(screen.getByRole('button', { name: /^submit decisions$/i }))
    expect(await screen.findByText(/failed to apply/i)).toBeInTheDocument()
    expect(screen.getByText('a-1.jpg')).toBeInTheDocument() // back in the list
    // the failed decision stays selected, ready to retry
    expect(screen.getByRole('button', { name: /^reject$/i }).className).toContain('bg-red-600')
    expect(getIngestionClusters).toHaveBeenCalledTimes(1) // still visible clusters -> no reload
  })

  it('rolls the cluster back and shows the error inline when the submit request throws', async () => {
    const getIngestionClusters = vi.fn().mockResolvedValue(page([cl('a')]))
    const resolveIngestionCluster = vi.fn().mockRejectedValue(new Error('network down'))
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters, resolveIngestionCluster,
    })
    renderPage(api)
    await screen.findByText('a-1.jpg')
    await userEvent.click(screen.getByRole('button', { name: /^reject$/i }))
    await userEvent.click(screen.getByRole('button', { name: /^submit decisions$/i }))
    expect(await screen.findByText('network down')).toBeInTheDocument()
    expect(screen.getByText('a-1.jpg')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^reject$/i }).className).toContain('bg-red-600')
  })

  it('keeps the "Submit all" bar and submits every decision after confirming', async () => {
    const getIngestionClusters = vi.fn()
      .mockResolvedValueOnce(page([cl('a'), cl('b')]))
      .mockResolvedValue(page([]))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({ rejected: ['a-1', 'b-1'], kept: [], failed: [], move_failed: [] })
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters, resolveIngestionCluster,
    })
    renderPage(api)
    await screen.findByText('a-1.jpg')
    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[0])
    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[1])
    await userEvent.click(screen.getByRole('button', { name: /submit all decisions/i })) // arm confirm
    await userEvent.click(screen.getByRole('button', { name: /confirm/i }))
    await waitFor(() => expect(resolveIngestionCluster).toHaveBeenCalledWith('tier_a',
      expect.arrayContaining([
        { image_id: 'a-1', decision: 'reject' }, { image_id: 'b-1', decision: 'reject' },
      ]), 'r1'))
    await waitFor(() => expect(screen.queryByText('a-1.jpg')).toBeNull())
  })

  it('shows a move-failed summary without treating it as a hard error', async () => {
    const getIngestionClusters = vi.fn()
      .mockResolvedValueOnce(page([cl('a')]))
      .mockResolvedValue(page([]))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({
      rejected: ['a-1'], kept: [], failed: [],
      move_failed: [{ image_id: 'a-1', error: 'file locked' }],
    })
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters, resolveIngestionCluster,
    })
    renderPage(api)
    await screen.findByText('a-1.jpg')
    await userEvent.click(screen.getByRole('button', { name: /^reject$/i }))
    await userEvent.click(screen.getByRole('button', { name: /^submit decisions$/i }))
    expect(await screen.findByText(/file move failed/i)).toBeInTheDocument()
    expect(screen.getByText(/No Tier A clusters need review right now\./i)).toBeInTheDocument()
  })

  it('shows the no-run message when there is no active ingestion run', async () => {
    const api = makeApi({ getIngestionRunStatus: vi.fn().mockResolvedValue(null) })
    renderPage(api)
    expect(await screen.findByText(/no ingestion run/i)).toBeInTheDocument()
  })

  it('shows the OCR pre-pass waiting message without fetching clusters', async () => {
    const getIngestionClusters = vi.fn()
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue({ ...runStatus, stage: 'ocr_prepass' }),
      getIngestionClusters,
    })
    renderPage(api)
    expect(await screen.findByText(/OCR is running/i)).toBeInTheDocument()
    expect(getIngestionClusters).not.toHaveBeenCalled()
  })

  it('clears local decisions when the review tier changes', async () => {
    const getIngestionRunStatus = vi.fn()
      .mockResolvedValueOnce({ ...runStatus, stage: 'tier_a_review' })
      .mockResolvedValueOnce({ ...runStatus, stage: 'tier_b_review' })
    const getIngestionClusters = vi.fn().mockResolvedValueOnce(page([cl('a')]))
    // After the tier flips, the Tier B queue is what renders -- give it a subject tile so there
    // is still a Keep button to assert the (now-cleared) decision highlight against.
    const getIngestionTierBReview = vi.fn().mockResolvedValue(tbPage([tbItem('a', [['a-2', 'active']])]))
    const api = makeApi({ getIngestionRunStatus, getIngestionClusters, getIngestionTierBReview })
    const { rerender } = renderPage(api)
    await screen.findByText('a-1.jpg')
    await userEvent.click(screen.getByRole('button', { name: /^keep$/i }))
    expect(screen.getByRole('button', { name: /^keep$/i }).className).toContain('bg-green-600')

    rerender(<MemoryRouter initialEntries={["/ingestion"]}><IngestionReviewPage memesApi={api} key="2" /></MemoryRouter>)
    await screen.findByText('Ingestion Review — Tier B')
    await waitFor(() => {
      const keep = screen.getAllByRole('button', { name: /^keep$/i })[0]
      expect(keep.className).not.toContain('bg-green-600')
    })
  })

  it('opens a lightbox with the full image when a thumbnail is clicked, and closes it', async () => {
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters: vi.fn().mockResolvedValue(page([cl('a')])),
    })
    renderPage(api)
    await screen.findByText('a-1.jpg')

    await userEvent.click(screen.getByRole('button', { name: /open a-1\.jpg full size/i }))

    // The peek modal renders the filename as a heading and an enlarged image alongside a ✕ close.
    const modal = (await screen.findByRole('heading', { name: 'a-1.jpg' })).closest('div.fixed') as HTMLElement
    expect(within(modal).getByRole('img')).toHaveAttribute('src', api.getImageUrlById('a-1'))

    await userEvent.click(within(modal).getByText('✕'))
    await waitFor(() => expect(screen.queryByRole('heading', { name: 'a-1.jpg' })).toBeNull())
  })

  it('disables the per-cluster submit until a decision is made', async () => {
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters: vi.fn().mockResolvedValue(page([cl('a')])),
    })
    renderPage(api)
    await screen.findByText('a-1.jpg')
    expect(screen.getByRole('button', { name: /^submit decisions$/i })).toBeDisabled()
  })

  it('shows a Retry button on load failure and recovers when clicked', async () => {
    const getIngestionRunStatus = vi.fn()
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValueOnce(runStatus)
    const api = makeApi({
      getIngestionRunStatus,
      getIngestionClusters: vi.fn().mockResolvedValue(page([cl('a')])),
    })
    renderPage(api)
    await screen.findByText('boom')
    await userEvent.click(screen.getByRole('button', { name: /retry/i }))
    expect(await screen.findByText('a-1.jpg')).toBeInTheDocument()
    expect(screen.queryByText('boom')).toBeNull()
  })
})

describe('IngestionReviewPage — tier B', () => {
  it('renders per-image cards from the tier-b review endpoint, not clusters', async () => {
    const getIngestionTierBReview = vi.fn().mockResolvedValue(tbPage([tbItem('s1', [['c1', 'active']])]))
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(tierBStatus),
      getIngestionTierBReview,
    })
    renderPage(api)
    expect(await screen.findByText('s1.jpg')).toBeInTheDocument()
    expect(screen.getByText('c1.jpg')).toBeInTheDocument()
    expect(getIngestionTierBReview).toHaveBeenCalledWith(undefined, 'r1')
  })

  it('removes a card once its subject is decided and submitted', async () => {
    const getIngestionTierBReview = vi.fn().mockResolvedValue(tbPage([tbItem('s1', [['c1', 'active']]), tbItem('s2', [['c3', 'active']])]))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({ rejected: ['s1'], kept: [], failed: [], move_failed: [] })
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(tierBStatus),
      getIngestionTierBReview, resolveIngestionCluster,
    })
    renderPage(api)
    await screen.findByText('s1.jpg')
    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[0])  // s1 subject
    await userEvent.click(screen.getAllByRole('button', { name: /^submit decisions$/i })[0])
    await waitFor(() => expect(resolveIngestionCluster).toHaveBeenCalledWith('tier_b', [{ image_id: 's1', decision: 'reject' }], 'r1'))
    await waitFor(() => expect(screen.queryByText('s1.jpg')).toBeNull())
    expect(screen.getByText('s2.jpg')).toBeInTheDocument()
  })

  it('a decision on an in-batch candidate shown on two cards reflects on both', async () => {
    // s1's card lists c1 (pending); c1 also has its own card
    const getIngestionTierBReview = vi.fn().mockResolvedValue(
      tbPage([tbItem('s1', [['c1', 'pending']]), tbItem('c1', [['x9', 'active']])]))
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(tierBStatus),
      getIngestionTierBReview,
    })
    renderPage(api)
    await screen.findByText('s1.jpg')
    // reject c1 from s1's card (the 2nd reject button: [0]=s1 subject, [1]=c1 candidate, [2]=c1 subject-card)
    const rejects = screen.getAllByRole('button', { name: /^reject$/i })
    await userEvent.click(rejects[1])
    // both c1 tiles now show the reject highlight
    await waitFor(() => {
      const highlighted = screen.getAllByRole('button', { name: /^reject$/i }).filter(b => b.className.includes('bg-red-600'))
      expect(highlighted.length).toBe(2)
    })
  })

  it('submit all dedupes a decision shared across cards and does not strand the decided image\'s own card', async () => {
    // s1's card lists c1 (pending) as a candidate; c1 also has its own subject card with candidate x9
    const getIngestionTierBReview = vi.fn().mockResolvedValue(
      tbPage([tbItem('s1', [['c1', 'pending']]), tbItem('c1', [['x9', 'active']])])
    )
    const resolveIngestionCluster = vi.fn().mockResolvedValue({ rejected: ['c1'], kept: [], failed: [], move_failed: [] })
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(tierBStatus),
      getIngestionTierBReview, resolveIngestionCluster,
    })
    renderPage(api)
    await screen.findByText('s1.jpg')
    const rejects = screen.getAllByRole('button', { name: /^reject$/i })
    await userEvent.click(rejects[1])  // [0]=s1 subject, [1]=c1 candidate on s1's card, [2]=c1's own subject
    // sticky bar's image count is deduped to 1 even though c1 is decided on one card and appears
    // as the subject of another (the card count is legitimately 2 here -- both cards currently
    // show an actionable decision on c1's shared id -- so it stays a per-card count, not deduped)
    expect(screen.getByRole('button', { name: /submit all decisions \(2 groups, 1 image\)/i })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /submit all decisions/i }))
    await userEvent.click(await screen.findByRole('button', { name: /^confirm\?/i }))
    await waitFor(() => expect(resolveIngestionCluster).toHaveBeenCalledWith('tier_b', [{ image_id: 'c1', decision: 'reject' }], 'r1'))
    // c1's own subject card is dropped (its subject was resolved) -- x9 was only visible there
    await waitFor(() => expect(screen.queryByText('x9.jpg')).toBeNull())
    // c1.jpg now appears exactly once -- as the (now read-only) candidate on s1's card, not also as a subject heading
    expect(screen.getAllByText('c1.jpg')).toHaveLength(1)
  })

  it('reloads the tier-B queue directly when the last visible card is resolved', async () => {
    const getIngestionTierBReview = vi.fn()
      .mockResolvedValueOnce(tbPage([tbItem('s1', [['c1', 'active']])]))
      .mockResolvedValueOnce(tbPage([tbItem('s2', [['c2', 'active']])]))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({ rejected: ['s1'], kept: [], failed: [], move_failed: [] })
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(tierBStatus),
      getIngestionTierBReview, resolveIngestionCluster,
    })
    renderPage(api)
    await screen.findByText('s1.jpg')
    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[0])
    await userEvent.click(screen.getByRole('button', { name: /^submit decisions$/i }))
    await waitFor(() => expect(getIngestionTierBReview).toHaveBeenCalledTimes(2))
    expect(await screen.findByText('s2.jpg')).toBeInTheDocument()
  })
})

describe('IngestionReviewPage — progress visibility', () => {
  it('shows tier_remaining and blocked_total in the banner when present', async () => {
    const status = { ...runStatus, stage: 'tier_a_review', tier_remaining: 5, blocked_total: 9 }
    const api = makeApi({ getIngestionRunStatus: vi.fn().mockResolvedValue(status) })
    renderPage(api)
    await screen.findByText(/5/)
    expect(screen.getByText(/still need/i)).toBeInTheDocument()
    expect(screen.getByText(/9/)).toBeInTheDocument()
  })

  it('does not show progress numbers when tier_remaining is null', async () => {
    // hash_dedup (not ocr_prepass -- that stage renders a DIFFERENT no-tier message, "OCR is
    // running...", per IngestionReviewPage.tsx's own stage-message branch) is any stage with no
    // active tier; this test only needs "no tier -> tier_remaining is null", not which message.
    const status = { ...runStatus, stage: 'hash_dedup', tier_remaining: null, blocked_total: null }
    const api = makeApi({ getIngestionRunStatus: vi.fn().mockResolvedValue(status) })
    renderPage(api)
    await screen.findByText(/Candidates haven't been computed/i)
    expect(screen.queryByText(/still need/i)).toBeNull()
  })

  it('refreshes status after a partial submit that leaves units visible, without a full reload', async () => {
    const first = { ...runStatus, stage: 'tier_b_review', tier_remaining: 5, blocked_total: 5 }
    // Distinct numbers (4 and 6, not both 4) -- identical values make `findByText(/4/)` match two
    // separate elements ("4" and "4 blocked from promotion") and throw as ambiguous.
    const second = { ...first, tier_remaining: 4, blocked_total: 6 }
    const getIngestionRunStatus = vi.fn().mockResolvedValueOnce(first).mockResolvedValueOnce(second)
    const getIngestionTierBReview = vi.fn().mockResolvedValue(
      tbPage([tbItem('s1', [['c1', 'active']]), tbItem('s2', [['c2', 'active']])]))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({ rejected: ['s1'], kept: [], failed: [], move_failed: [] })
    const api = makeApi({ getIngestionRunStatus, getIngestionTierBReview, resolveIngestionCluster })
    renderPage(api)
    await screen.findByText('s1.jpg')
    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[0])
    await userEvent.click(screen.getAllByRole('button', { name: /^submit decisions$/i })[0])
    await waitFor(() => expect(getIngestionRunStatus).toHaveBeenCalledTimes(2))
    expect(getIngestionTierBReview).toHaveBeenCalledTimes(1)  // no full reload -- s2's card is still visible
    expect(screen.getByText('s2.jpg')).toBeInTheDocument()
    await screen.findByText(/4/)  // banner reflects the refreshed tier_remaining count
  })

  it('shows a delta message after a submit that reduced tier_remaining', async () => {
    const first = { ...runStatus, stage: 'tier_b_review', tier_remaining: 5, blocked_total: 5 }
    const second = { ...first, tier_remaining: 3, blocked_total: 3 }
    const getIngestionRunStatus = vi.fn().mockResolvedValueOnce(first).mockResolvedValueOnce(second)
    const getIngestionTierBReview = vi.fn().mockResolvedValue(
      tbPage([tbItem('s1', [['c1', 'active']]), tbItem('s2', [['c2', 'active']])]))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({ rejected: ['s1'], kept: [], failed: [], move_failed: [] })
    const api = makeApi({ getIngestionRunStatus, getIngestionTierBReview, resolveIngestionCluster })
    renderPage(api)
    await screen.findByText('s1.jpg')
    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[0])
    await userEvent.click(screen.getAllByRole('button', { name: /^submit decisions$/i })[0])
    await screen.findByText(/fewer image.*remaining/i)
  })

  it('a failed progress refresh after a partial submit does not surface a page error', async () => {
    const first = { ...runStatus, stage: 'tier_b_review', tier_remaining: 5, blocked_total: 5 }
    const getIngestionRunStatus = vi.fn().mockResolvedValueOnce(first).mockRejectedValueOnce(new Error('boom'))
    const getIngestionTierBReview = vi.fn().mockResolvedValue(
      tbPage([tbItem('s1', [['c1', 'active']]), tbItem('s2', [['c2', 'active']])]))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({ rejected: ['s1'], kept: [], failed: [], move_failed: [] })
    const api = makeApi({ getIngestionRunStatus, getIngestionTierBReview, resolveIngestionCluster })
    renderPage(api)
    await screen.findByText('s1.jpg')
    await userEvent.click(screen.getAllByRole('button', { name: /^reject$/i })[0])
    await userEvent.click(screen.getAllByRole('button', { name: /^submit decisions$/i })[0])
    await waitFor(() => expect(getIngestionRunStatus).toHaveBeenCalledTimes(2))
    expect(screen.queryByText('boom')).toBeNull()
    expect(screen.getByText('s2.jpg')).toBeInTheDocument()  // submit's own success path unaffected
  })

  it('re-scopes the "since you opened this page" baseline to the new tier after Tier A -> Tier B auto-advance', async () => {
    // Finding #4 (final review, 2026-09-13): progressBaselineRef used to be captured once ever,
    // never re-captured when the active tier changed -- so after an auto-advance (a Tier A submit
    // that empties the queue triggers load(), which can pick up the tier_b_review stage), the
    // banner's delta compared a Tier A tier_remaining against a Tier B one: a meaningless number.
    // Numbers are chosen so the OLD buggy behavior would show a nonzero, wrong delta (50 - 20 =
    // 30) while the fixed behavior (baseline recaptured at the new tier) shows 0.
    const first = { ...runStatus, stage: 'tier_a_review', tier_remaining: 50, blocked_total: 60 }
    const second = { ...runStatus, stage: 'tier_b_review', tier_remaining: 20, blocked_total: 25 }
    const getIngestionRunStatus = vi.fn().mockResolvedValueOnce(first).mockResolvedValueOnce(second)
    const getIngestionClusters = vi.fn().mockResolvedValueOnce(page([cl('a')]))
    const getIngestionTierBReview = vi.fn().mockResolvedValue(tbPage([]))
    const resolveIngestionCluster = vi.fn().mockResolvedValue({ rejected: ['a-1'], kept: [], failed: [], move_failed: [] })
    const api = makeApi({
      getIngestionRunStatus, getIngestionClusters, getIngestionTierBReview, resolveIngestionCluster,
    })
    renderPage(api)
    await screen.findByText('a-1.jpg')
    await screen.findByText(/still need/i) // initial Tier A banner visible

    await userEvent.click(screen.getByRole('button', { name: /^reject$/i }))
    await userEvent.click(screen.getByRole('button', { name: /^submit decisions$/i }))

    // last visible cluster resolved -> reload -> run status has advanced to tier_b_review
    await waitFor(() => expect(getIngestionRunStatus).toHaveBeenCalledTimes(2))
    expect(await screen.findByText('Ingestion Review — Tier B')).toBeInTheDocument()

    const banner = await screen.findByText(/since you opened this page/i)
    expect(banner.textContent).toContain('-0') // baseline recaptured at the new tier's own value
    expect(banner.textContent).not.toContain('-30') // the stale cross-tier subtraction (50 - 20)
  })
})

describe('IngestionReviewPage bulks', () => {
  const twoBulks = () => ({
    items: [bulk('r1', { name: 'Alpha' }), bulk('r2', { name: 'Beta', pending_count: 9, tier_remaining: 7 })],
  })
  const statusFor = (id: string) => (bulkId?: string) =>
    Promise.resolve({ ...runStatus, run_id: bulkId ?? id })

  it('shows no selector with a single open bulk', async () => {
    const api = makeApi({
      getIngestionRunStatus: vi.fn().mockResolvedValue(runStatus),
      getIngestionClusters: vi.fn().mockResolvedValue(page([cl('a')])),
    })
    renderPage(api)
    await screen.findByText('a-1.jpg')
    expect(screen.queryByRole('group', { name: /bulks/i })).toBeNull()
  })

  it('renders every open bulk with its name, stage, counts and job badge, and loads the first by default', async () => {
    const list = twoBulks()
    list.items[1].job_running = true
    const getIngestionClusters = vi.fn().mockResolvedValue(page([cl('a')]))
    const api = makeApi({
      listIngestionBulks: vi.fn().mockResolvedValue(list),
      getIngestionRunStatus: vi.fn().mockImplementation(statusFor('r1')),
      getIngestionClusters,
    })
    renderPage(api)
    await screen.findByText('a-1.jpg')

    const group = screen.getByRole('group', { name: /bulks/i })
    const alpha = within(group).getByRole('button', { name: /Alpha/ })
    const beta = within(group).getByRole('button', { name: /Beta/ })
    expect(alpha).toHaveAttribute('aria-pressed', 'true')
    expect(beta).toHaveAttribute('aria-pressed', 'false')
    expect(within(beta).getByText(/tier_a_review/)).toBeInTheDocument()
    expect(within(beta).getByText(/9 pending/)).toBeInTheDocument()
    expect(within(beta).getByText(/7 to review/)).toBeInTheDocument()
    expect(within(beta).getByText(/job running/i)).toBeInTheDocument()
    expect(within(alpha).queryByText(/job running/i)).toBeNull()
    expect(getIngestionClusters).toHaveBeenCalledWith('tier_a', undefined, 'r1')
  })

  it('switching bulks reloads the queue of the chosen one and records it in the URL', async () => {
    const getIngestionRunStatus = vi.fn().mockImplementation((id?: string) =>
      Promise.resolve({ ...runStatus, run_id: id ?? 'r1' }))
    const getIngestionClusters = vi.fn().mockImplementation((_tier: string, _cursor?: string, id?: string) =>
      Promise.resolve(page([cl(id === 'r2' ? 'b' : 'a')])))
    const api = makeApi({
      listIngestionBulks: vi.fn().mockResolvedValue(twoBulks()),
      getIngestionRunStatus, getIngestionClusters,
    })
    renderPage(api)
    await screen.findByText('a-1.jpg')

    await userEvent.click(within(screen.getByRole('group', { name: /bulks/i })).getByRole('button', { name: /Beta/ }))

    expect(await screen.findByText('b-1.jpg')).toBeInTheDocument()
    expect(screen.queryByText('a-1.jpg')).toBeNull()
    expect(getIngestionRunStatus).toHaveBeenLastCalledWith('r2')
    expect(getIngestionClusters).toHaveBeenLastCalledWith('tier_a', undefined, 'r2')
    expect(screen.getByTestId('where')).toHaveTextContent('?bulk=r2')
  })

  it('opens the bulk named in the URL, and the tier follows that bulk', async () => {
    const getIngestionTierBReview = vi.fn().mockResolvedValue(tbPage([tbItem('s1', [['c1', 'active']])]))
    const api = makeApi({
      listIngestionBulks: vi.fn().mockResolvedValue({
        items: [bulk('r1', { name: 'Alpha' }), bulk('r2', { name: 'Beta', stage: 'tier_b_review' })],
      }),
      getIngestionRunStatus: vi.fn().mockImplementation((id?: string) =>
        Promise.resolve({ ...runStatus, run_id: id, stage: id === 'r2' ? 'tier_b_review' : 'tier_a_review' })),
      getIngestionTierBReview,
    })
    renderPage(api, '/ingestion?bulk=r2')
    expect(await screen.findByText('s1.jpg')).toBeInTheDocument()
    expect(getIngestionTierBReview).toHaveBeenCalledWith(undefined, 'r2')
  })

  it('shows the selector prompt, not an error banner, on a bulk_required answer', async () => {
    const api = makeApi({
      listIngestionBulks: vi.fn().mockResolvedValue(twoBulks()),
      getIngestionRunStatus: vi.fn().mockRejectedValue(new BulkRequiredError()),
    })
    renderPage(api)
    expect(await screen.findByText(/choose a bulk/i)).toBeInTheDocument()
    expect(screen.getByRole('group', { name: /bulks/i })).toBeInTheDocument()
    expect(screen.queryByText(/bulk_required/)).toBeNull()
    expect(screen.queryByRole('button', { name: /retry/i })).toBeNull()
  })

  it('shows the empty state when no bulk is open', async () => {
    const api = makeApi({ listIngestionBulks: vi.fn().mockResolvedValue({ items: [] }) })
    renderPage(api)
    expect(await screen.findByText(/no ingestion run is currently in progress/i)).toBeInTheDocument()
    expect(api.getIngestionRunStatus).not.toHaveBeenCalled()
  })

  describe('stale responses and reachability', () => {
    function deferred<T>() {
      let resolve!: (v: T) => void
      const promise = new Promise<T>((r) => { resolve = r })
      return { promise, resolve }
    }
    function GoR2() {
      const navigate = useNavigate()
      return <button onClick={() => navigate('/ingestion?bulk=r2')}>go-r2</button>
    }
    function renderWithNav(api: MemesApi) {
      return render(
        <MemoryRouter initialEntries={['/ingestion']}>
          <IngestionReviewPage memesApi={api} />
          <GoR2 />
          <Where />
        </MemoryRouter>
      )
    }
    const statusByBulk = (id?: string) => Promise.resolve({ ...runStatus, run_id: id ?? 'r1' })

    it('a slow load for the previous bulk does not overwrite the newly selected bulk', async () => {
      const slowA = deferred<IngestionClusterPage>()
      const getIngestionClusters = vi.fn().mockImplementation((_t: string, _c?: string, id?: string) =>
        id === 'r2' ? Promise.resolve(page([cl('b')])) : slowA.promise)
      const api = makeApi({
        listIngestionBulks: vi.fn().mockResolvedValue(twoBulks()),
        getIngestionRunStatus: vi.fn().mockImplementation(statusByBulk),
        getIngestionClusters,
      })
      renderWithNav(api)
      await waitFor(() => expect(getIngestionClusters).toHaveBeenCalledWith('tier_a', undefined, 'r1'))

      await userEvent.click(screen.getByText('go-r2'))
      expect(await screen.findByText('b-1.jpg')).toBeInTheDocument()

      await act(async () => { slowA.resolve(page([cl('a')])) })
      expect(screen.queryByText('a-1.jpg')).toBeNull()
      expect(screen.getByText('b-1.jpg')).toBeInTheDocument()
      expect(screen.getByRole('button', { name: /Beta/ })).toHaveAttribute('aria-pressed', 'true')
    })

    it('loadMore of the previous bulk is dropped after a switch', async () => {
      const slowMore = deferred<IngestionClusterPage>()
      const getIngestionClusters = vi.fn().mockImplementation((_t: string, cursor?: string, id?: string) => {
        if (id === 'r2') return Promise.resolve(page([cl('b')], 'C2'))
        return cursor ? slowMore.promise : Promise.resolve(page([cl('a')], 'C1'))
      })
      const api = makeApi({
        listIngestionBulks: vi.fn().mockResolvedValue(twoBulks()),
        getIngestionRunStatus: vi.fn().mockImplementation(statusByBulk),
        getIngestionClusters,
      })
      renderWithNav(api)
      await screen.findByText('a-1.jpg')
      await userEvent.click(screen.getByRole('button', { name: /load more/i }))
      await waitFor(() => expect(getIngestionClusters).toHaveBeenCalledWith('tier_a', 'C1', 'r1'))

      await userEvent.click(screen.getByText('go-r2'))
      expect(await screen.findByText('b-1.jpg')).toBeInTheDocument()
      await act(async () => { slowMore.resolve(page([cl('late')], 'X')) })

      expect(screen.queryByText('late-1.jpg')).toBeNull()
      await userEvent.click(screen.getByRole('button', { name: /load more/i }))
      await waitFor(() => expect(getIngestionClusters).toHaveBeenCalledWith('tier_a', 'C2', 'r2'))
    })

    it('a submit finishing after a switch does not reload the old bulk', async () => {
      const slowResolve = deferred<{ rejected: string[]; kept: string[]; failed: []; move_failed: [] }>()
      const getIngestionClusters = vi.fn().mockImplementation((_t: string, _c?: string, id?: string) =>
        Promise.resolve(page([cl(id === 'r2' ? 'b' : 'a')])))
      const api = makeApi({
        listIngestionBulks: vi.fn().mockResolvedValue(twoBulks()),
        getIngestionRunStatus: vi.fn().mockImplementation(statusByBulk),
        getIngestionClusters,
        resolveIngestionCluster: vi.fn().mockReturnValue(slowResolve.promise),
      })
      renderWithNav(api)
      await screen.findByText('a-1.jpg')
      await userEvent.click(screen.getByRole('button', { name: /^reject$/i }))
      await userEvent.click(screen.getByRole('button', { name: /^submit decisions$/i }))
      await waitFor(() => expect(api.resolveIngestionCluster).toHaveBeenCalledWith(
        'tier_a', [{ image_id: 'a-1', decision: 'reject' }], 'r1'))

      await userEvent.click(screen.getByText('go-r2'))
      expect(await screen.findByText('b-1.jpg')).toBeInTheDocument()
      await act(async () => { slowResolve.resolve({ rejected: ['a-1'], kept: [], failed: [], move_failed: [] }) })

      const r1Loads = getIngestionClusters.mock.calls.filter((c) => c[2] === 'r1')
      expect(r1Loads).toHaveLength(1) // the first load only; no reload of the old bulk
      expect(screen.getByText('b-1.jpg')).toBeInTheDocument()
      expect(screen.getByTestId('where')).toHaveTextContent('?bulk=r2')
    })

    it('the selector stays available when the selected bulk status call fails', async () => {
      const api = makeApi({
        listIngestionBulks: vi.fn().mockResolvedValue(twoBulks()),
        getIngestionRunStatus: vi.fn().mockImplementation((id?: string) =>
          id === 'r1' ? Promise.reject(new Error('boom')) : statusByBulk(id)),
        getIngestionClusters: vi.fn().mockResolvedValue(page([cl('b')])),
      })
      renderPage(api)
      expect(await screen.findByText('boom')).toBeInTheDocument()
      await userEvent.click(within(screen.getByRole('group', { name: /bulks/i })).getByRole('button', { name: /Beta/ }))
      expect(await screen.findByText('b-1.jpg')).toBeInTheDocument()
    })

    it('the selector stays available when the selected bulk has no run', async () => {
      const api = makeApi({
        listIngestionBulks: vi.fn().mockResolvedValue(twoBulks()),
        getIngestionRunStatus: vi.fn().mockImplementation((id?: string) =>
          id === 'r1' ? Promise.resolve(null) : statusByBulk(id)),
        getIngestionClusters: vi.fn().mockResolvedValue(page([cl('b')])),
      })
      renderPage(api)
      expect(await screen.findByText(/no ingestion run is currently in progress/i)).toBeInTheDocument()
      await userEvent.click(within(screen.getByRole('group', { name: /bulks/i })).getByRole('button', { name: /Beta/ }))
      expect(await screen.findByText('b-1.jpg')).toBeInTheDocument()
    })
  })

  describe('merge', () => {
    function mergeApi(items: IngestionBulk[], extra: Partial<MemesApi> = {}) {
      return makeApi({
        listIngestionBulks: vi.fn().mockResolvedValue({ items }),
        getIngestionRunStatus: vi.fn().mockImplementation(statusFor('r1')),
        getIngestionClusters: vi.fn().mockResolvedValue(page([cl('a')])),
        ...extra,
      })
    }

    it('offers no merge into a bulk at a different stage', async () => {
      const api = mergeApi([bulk('r1', { name: 'Alpha' }), bulk('r2', { name: 'Beta', stage: 'tier_b_review' })])
      renderPage(api)
      await screen.findByText('a-1.jpg')
      expect(screen.queryByRole('button', { name: /merge into/i })).toBeNull()
    })

    it('offers no merge while a job runs on either bulk', async () => {
      const selectedBusy = mergeApi([bulk('r1', { name: 'Alpha', job_running: true }), bulk('r2', { name: 'Beta' })])
      const { unmount } = renderPage(selectedBusy)
      await screen.findByText('a-1.jpg')
      expect(screen.queryByRole('button', { name: /merge into/i })).toBeNull()
      unmount()

      const targetBusy = mergeApi([bulk('r1', { name: 'Alpha' }), bulk('r2', { name: 'Beta', job_running: true })])
      renderPage(targetBusy)
      await screen.findByText('a-1.jpg')
      expect(screen.queryByRole('button', { name: /merge into/i })).toBeNull()
    })

    it('merges the selected bulk into a same-stage bulk after a confirming second click, then opens the target', async () => {
      const mergeIngestionBulk = vi.fn().mockResolvedValue(bulk('r2', { name: 'Beta' }))
      const api = mergeApi([bulk('r1', { name: 'Alpha' }), bulk('r2', { name: 'Beta' })], { mergeIngestionBulk })
      renderPage(api)
      await screen.findByText('a-1.jpg')

      await userEvent.click(screen.getByRole('button', { name: /merge into beta/i }))
      expect(mergeIngestionBulk).not.toHaveBeenCalled()
      await userEvent.click(screen.getByRole('button', { name: /confirm merge into beta/i }))

      await waitFor(() => expect(mergeIngestionBulk).toHaveBeenCalledWith('r1', 'r2'))
      await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('?bulk=r2'))
    })

    it('shows the reason of a refused merge instead of a generic error', async () => {
      const mergeIngestionBulk = vi.fn().mockRejectedValue(new Error('a job is running on the bulk'))
      const api = mergeApi([bulk('r1', { name: 'Alpha' }), bulk('r2', { name: 'Beta' })], { mergeIngestionBulk })
      renderPage(api)
      await screen.findByText('a-1.jpg')

      await userEvent.click(screen.getByRole('button', { name: /merge into beta/i }))
      await userEvent.click(screen.getByRole('button', { name: /confirm merge into beta/i }))

      expect(await screen.findByText('a job is running on the bulk')).toBeInTheDocument()
      expect(screen.getByRole('group', { name: /bulks/i })).toBeInTheDocument()
    })
  })
})
