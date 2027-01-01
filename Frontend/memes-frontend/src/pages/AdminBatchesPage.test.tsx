import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import AdminBatchesPage from './AdminBatchesPage'
import { makeMockApi } from '../test/mockApi'
import type {
  BatchMetricsResponse, BatchProgress, IngestionBulk, RunStatusResponse, RunListResponse,
} from '../types/generated/all'

function makeRun(overrides: Partial<RunStatusResponse> = {}): RunStatusResponse {
  return {
    run_id: 'run-1',
    batch_name: 'trends_batch',
    trigger: 'manual',
    status: 'completed',
    created_at: '2026-07-31T00:00:00Z',
    completed_at: '2026-07-31T00:01:00Z',
    error: null,
    progress: null,
    ...overrides,
  }
}

function makeList(items: RunStatusResponse[], total = items.length): RunListResponse {
  return { items, total }
}

describe('AdminBatchesPage', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('renders one row per admin batch and the run history table', async () => {
    const api = makeMockApi({
      listBatchRuns: vi.fn().mockResolvedValue(makeList([makeRun()])),
    })
    render(<AdminBatchesPage memesApi={api} />)

    // 'trends_batch' appears twice once the run history loads: once as the trigger row's
    // batch label, once as the history table's Batch cell for the seeded run.
    await waitFor(() => expect(screen.getAllByText('trends_batch')).toHaveLength(2))
    expect(screen.getByText('move_flagged')).toBeInTheDocument()
    expect(screen.getByText('unregister_deleted_images')).toBeInTheDocument()
  })

  it('renders trigger rows from listBatchNames, not a hardcoded list', async () => {
    const listBatchNames = vi.fn().mockResolvedValue({ names: ['build_bow'] })
    const api = makeMockApi({
      listBatchNames,
      listBatchRuns: vi.fn().mockResolvedValue(makeList([])),
    })
    render(<AdminBatchesPage memesApi={api} />)

    await waitFor(() => expect(screen.getByText('build_bow')).toBeInTheDocument())
    expect(listBatchNames).toHaveBeenCalledTimes(1)
    expect(screen.queryByText('trends_batch')).not.toBeInTheDocument()
    expect(screen.getAllByText('Run')).toHaveLength(1)
  })

  it('requires a second click to trigger a batch run', async () => {
    const trigger = vi.fn().mockResolvedValue({ run_id: 'run-2', status: 'running' })
    const listBatchRuns = vi.fn().mockResolvedValue(makeList([]))
    const api = makeMockApi({ listBatchRuns, triggerBatchRun: trigger })
    const user = userEvent.setup()
    render(<AdminBatchesPage memesApi={api} />)

    await waitFor(() => expect(screen.getByText('trends_batch')).toBeInTheDocument())
    const runButtons = screen.getAllByText('Run')
    await user.click(runButtons[0])
    expect(trigger).not.toHaveBeenCalled()
    expect(screen.getByText('Confirm?')).toBeInTheDocument()

    await user.click(screen.getByText('Confirm?'))
    await waitFor(() => expect(trigger).toHaveBeenCalledWith('trends_batch'))
    await waitFor(() => expect(listBatchRuns).toHaveBeenCalledTimes(2)) // initial load + reload after trigger
  })

  it('cancels the first batch confirm when a different batch is clicked', async () => {
    const trigger = vi.fn().mockResolvedValue({ run_id: 'run-2', status: 'running' })
    const api = makeMockApi({
      listBatchRuns: vi.fn().mockResolvedValue(makeList([])),
      triggerBatchRun: trigger,
    })
    const user = userEvent.setup()
    render(<AdminBatchesPage memesApi={api} />)

    await waitFor(() => expect(screen.getByText('trends_batch')).toBeInTheDocument())
    const runButtons = screen.getAllByText('Run')
    await user.click(runButtons[0]) // trends_batch -> Confirm?
    await user.click(runButtons[1]) // move_flagged -> Confirm?, cancels trends_batch's

    expect(screen.getAllByText('Run')).toHaveLength(2) // trends_batch reverted, unregister still "Run"
    expect(screen.getAllByText('Confirm?')).toHaveLength(1)

    await user.click(screen.getByText('Confirm?'))
    await waitFor(() => expect(trigger).toHaveBeenCalledWith('move_flagged'))
    expect(trigger).not.toHaveBeenCalledWith('trends_batch')
  })

  it('reverts to "Run" if not confirmed within the timeout', async () => {
    vi.useFakeTimers()
    const api = makeMockApi({ listBatchRuns: vi.fn().mockResolvedValue(makeList([])) })
    render(<AdminBatchesPage memesApi={api} />)

    await act(async () => { await vi.advanceTimersByTimeAsync(0) }) // flush initial load
    fireEvent.click(screen.getAllByText('Run')[0])
    expect(screen.getByText('Confirm?')).toBeInTheDocument()

    await act(async () => { await vi.advanceTimersByTimeAsync(3000) })
    expect(screen.queryByText('Confirm?')).not.toBeInTheDocument()
    expect(screen.getAllByText('Run')).toHaveLength(3)
  })

  it('shows an inline error for a 409 without affecting other rows', async () => {
    const trigger = vi.fn().mockRejectedValue(new Error('trends_batch is already running'))
    const api = makeMockApi({
      listBatchRuns: vi.fn().mockResolvedValue(makeList([])),
      triggerBatchRun: trigger,
    })
    const user = userEvent.setup()
    render(<AdminBatchesPage memesApi={api} />)

    await waitFor(() => expect(screen.getByText('trends_batch')).toBeInTheDocument())
    const runButtons = screen.getAllByText('Run')
    await user.click(runButtons[0])
    await user.click(screen.getByText('Confirm?'))

    await waitFor(() => expect(screen.getByText('trends_batch is already running')).toBeInTheDocument())
    expect(screen.getAllByText('Run')).toHaveLength(3) // move_flagged/unregister rows unaffected
  })

  it('polls the run list while a run is active, and stops once nothing is running', async () => {
    vi.useFakeTimers()
    const listBatchRuns = vi.fn()
      .mockResolvedValueOnce(makeList([makeRun({ status: 'running' })]))
      .mockResolvedValueOnce(makeList([makeRun({ status: 'completed' })]))
    const api = makeMockApi({ listBatchRuns })
    render(<AdminBatchesPage memesApi={api} />)

    await act(async () => { await vi.advanceTimersByTimeAsync(0) })
    expect(listBatchRuns).toHaveBeenCalledTimes(1)

    await act(async () => { await vi.advanceTimersByTimeAsync(4000) })
    expect(listBatchRuns).toHaveBeenCalledTimes(2)

    await act(async () => { await vi.advanceTimersByTimeAsync(4000) })
    expect(listBatchRuns).toHaveBeenCalledTimes(2) // no more polling once status is completed
  })

  it('disables the Run button and shows "Triggering…" while the trigger request is in flight', async () => {
    let resolveTrigger: (value: { run_id: string; status: string }) => void = () => {}
    const trigger = vi.fn().mockReturnValue(new Promise((resolve) => { resolveTrigger = resolve }))
    const listBatchRuns = vi.fn().mockResolvedValue(makeList([]))
    const api = makeMockApi({ listBatchRuns, triggerBatchRun: trigger })
    const user = userEvent.setup()
    render(<AdminBatchesPage memesApi={api} />)

    await waitFor(() => expect(screen.getByText('trends_batch')).toBeInTheDocument())
    const runButtons = screen.getAllByText('Run')
    await user.click(runButtons[0])
    await user.click(screen.getByText('Confirm?'))

    await waitFor(() => expect(trigger).toHaveBeenCalledWith('trends_batch'))
    const triggeringButton = screen.getByText('Triggering…')
    expect(triggeringButton).toBeInTheDocument()
    expect(triggeringButton).toBeDisabled()
    // Other rows remain untouched.
    expect(screen.getAllByText('Run')).toHaveLength(2)

    await act(async () => {
      resolveTrigger({ run_id: 'run-2', status: 'running' })
      await Promise.resolve()
    })

    await waitFor(() => expect(screen.queryByText('Triggering…')).not.toBeInTheDocument())
    expect(screen.getAllByText('Run')).toHaveLength(3)
  })

  it('clears a stale trigger error once a fresh load shows the batch running', async () => {
    const trigger = vi.fn().mockRejectedValue(new Error('trends_batch is already running'))
    const listBatchRuns = vi.fn()
      .mockResolvedValueOnce(makeList([], 25)) // initial load; total=25 enables Next
      .mockResolvedValue(makeList([makeRun({ status: 'running' })])) // every reload after that (paging also refreshes the latest runs)
    const api = makeMockApi({ listBatchRuns, triggerBatchRun: trigger })
    const user = userEvent.setup()
    render(<AdminBatchesPage memesApi={api} />)

    await waitFor(() => expect(screen.getByText('trends_batch')).toBeInTheDocument())
    const runButtons = screen.getAllByText('Run')
    await user.click(runButtons[0])
    await user.click(screen.getByText('Confirm?'))

    await waitFor(() => expect(screen.getByText('trends_batch is already running')).toBeInTheDocument())

    // A later load (here: triggered by paging, standing in for "the poll picking up the
    // run that actually started") sees the batch running and should clear the stale
    // error automatically, without any new trigger attempt on that batch.
    await user.click(screen.getByText('Next'))

    await waitFor(() => expect(screen.queryByText('trends_batch is already running')).not.toBeInTheDocument())
    expect(trigger).toHaveBeenCalledTimes(1) // error cleared by load(), not by re-triggering
  })

  it('paginates using Prev/Next based on total', async () => {
    const listBatchRuns = vi.fn().mockResolvedValue(makeList([makeRun()], 25))
    const api = makeMockApi({ listBatchRuns })
    const user = userEvent.setup()
    render(<AdminBatchesPage memesApi={api} />)

    await waitFor(() => expect(screen.getByText('Page 1 of 2')).toBeInTheDocument())
    expect(screen.getByText('Prev')).toBeDisabled()

    await user.click(screen.getByText('Next'))
    await waitFor(() => expect(listBatchRuns).toHaveBeenCalledWith(20, 20))
    expect(screen.getByText('Next')).toBeDisabled()
  })

  it('shows the recut outcomes panel', async () => {
    const api = makeMockApi({ listBatchRuns: vi.fn().mockResolvedValue(makeList([])) })
    render(<AdminBatchesPage memesApi={api} />)

    expect(await screen.findByText('Recut outcomes')).toBeInTheDocument()
    await waitFor(() => expect(api.getBatchMetrics).toHaveBeenCalledWith('recut'))
  })

  it('shows one panel per ingestion review tier, each with its own empty text', async () => {
    const api = makeMockApi({ listBatchRuns: vi.fn().mockResolvedValue(makeList([])) })
    render(<AdminBatchesPage memesApi={api} />)

    expect(await screen.findByText('Ingestion duplicates: Tier A')).toBeInTheDocument()
    expect(screen.getByText('Ingestion duplicates: Tier B')).toBeInTheDocument()
    await waitFor(() => expect(api.getBatchMetrics).toHaveBeenCalledWith('ingest_tier_a'))
    expect(api.getBatchMetrics).toHaveBeenCalledWith('ingest_tier_b')
    expect(await screen.findByText('No tier A duplicate candidates yet')).toBeInTheDocument()
    expect(await screen.findByText('No tier B duplicate candidates yet')).toBeInTheDocument()
  })

  it('explains in the tier panels that the number is a reject share, not a precision', async () => {
    const recut: BatchMetricsResponse = {
      process: 'recut',
      items: [],
      unattributed: { counts: { proposed: 0, adjusted: 0, approved: 0, rejected: 0 }, metrics: { approve_rate: null, decided_share: null, pending: 0, adjusted_share: null } },
    }
    const tier = (process: string): BatchMetricsResponse => ({
      process,
      items: [{
        run_id: 'r1', run_created_at: '2026-10-30T09:00:00Z',
        counts: { proposed: 4, rejected: 2, kept: 1 },
        metrics: { reject_share: 0.6667, decided_share: 0.75, pending: 1 },
      }],
      unattributed: { counts: { proposed: 0, rejected: 0, kept: 0 }, metrics: { reject_share: null, decided_share: null, pending: 0 } },
    })
    const getBatchMetrics = vi.fn((process: string) =>
      Promise.resolve(process === 'recut' || process === 'library_duplicates' ? recut : tier(process)))
    const api = makeMockApi({ listBatchRuns: vi.fn().mockResolvedValue(makeList([])), getBatchMetrics })
    render(<AdminBatchesPage memesApi={api} />)

    expect(await screen.findAllByText(/Reject share, not precision/)).toHaveLength(2)
    expect(screen.getAllByText('66.7%')).toHaveLength(2)
  })

  it('shows the library duplicates panel with its title, empty text and call', async () => {
    const api = makeMockApi({ listBatchRuns: vi.fn().mockResolvedValue(makeList([])) })
    render(<AdminBatchesPage memesApi={api} />)

    expect(await screen.findByText('Library duplicates')).toBeInTheDocument()
    await waitFor(() => expect(api.getBatchMetrics).toHaveBeenCalledWith('library_duplicates'))
    expect(await screen.findByText('No library duplicate decisions yet')).toBeInTheDocument()
  })

  it('shows the library confirm share and says it is not detector precision', async () => {
    const library: BatchMetricsResponse = {
      process: 'library_duplicates',
      items: [],
      unattributed: { counts: { confirmed: 3, dismissed: 1 }, metrics: { confirm_share: 0.75 } },
    }
    const getBatchMetrics = vi.fn((process: string) => Promise.resolve(
      process === 'library_duplicates' ? library : { process, items: [], unattributed: { counts: {}, metrics: {} } }))
    const api = makeMockApi({ listBatchRuns: vi.fn().mockResolvedValue(makeList([])), getBatchMetrics })
    render(<AdminBatchesPage memesApi={api} />)

    expect(await screen.findByText('Confirmed')).toBeInTheDocument()
    expect(screen.getByText('Dismissed')).toBeInTheDocument()
    expect(screen.getByText('Confirm share')).toBeInTheDocument()
    expect(screen.getByText('75.0%')).toBeInTheDocument()
    expect(screen.getByText(/Counts images in decided groups, not detector precision/)).toBeInTheDocument()
  })

  it('a failing metrics fetch leaves the page usable', async () => {
    const api = makeMockApi({
      listBatchRuns: vi.fn().mockResolvedValue(makeList([])),
      getBatchMetrics: vi.fn().mockRejectedValue(new Error('metrics down')),
    })
    render(<AdminBatchesPage memesApi={api} />)

    expect((await screen.findAllByText('metrics down')).length).toBeGreaterThan(0)   // one per panel
    expect(screen.getByText('move_flagged')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Run' }).length).toBeGreaterThan(0)
  })

  describe('duration and timestamps', () => {
    it('shows how long a finished run took, and the friendly time with the exact one on hover', async () => {
      const api = makeMockApi({ listBatchRuns: vi.fn().mockResolvedValue(makeList([makeRun()])) })
      render(<AdminBatchesPage memesApi={api} />)

      expect(await screen.findByRole('columnheader', { name: 'Duration' })).toBeInTheDocument()
      expect(screen.getByText('1m')).toBeInTheDocument() // 00:00:00 -> 00:01:00
      const created = screen.getAllByText(/ago|2026/, { selector: 'td time' })[0] // Created, then Completed
      expect(created).toHaveAttribute('title', expect.stringContaining('2026'))
      expect(created).toHaveAttribute('dateTime', '2026-07-31T00:00:00Z')
    })

    it('shows a dash instead of a duration for a failed run that never recorded its end', async () => {
      const api = makeMockApi({
        listBatchRuns: vi.fn().mockResolvedValue(makeList([makeRun({ status: 'failed', completed_at: null })])),
      })
      render(<AdminBatchesPage memesApi={api} />)

      await screen.findByText('Page 1 of 1')
      const row = screen.getAllByRole('row')[1] // the first data row, after the header
      expect(within(row).getAllByText('—').length).toBeGreaterThanOrEqual(2) // completed and duration
    })
  })

  describe('filters', () => {
    it('filters the batch list by name', async () => {
      const user = userEvent.setup()
      const api = makeMockApi({ listBatchRuns: vi.fn().mockResolvedValue(makeList([])) })
      render(<AdminBatchesPage memesApi={api} />)
      await screen.findByText('move_flagged')

      await user.type(screen.getByPlaceholderText('Filter batches…'), 'FLAG')

      expect(screen.getByText('move_flagged')).toBeInTheDocument()
      expect(screen.queryByText('trends_batch')).not.toBeInTheDocument()
      expect(screen.queryByText('unregister_deleted_images')).not.toBeInTheDocument()
    })

    it('says so when no batch matches the filter', async () => {
      const user = userEvent.setup()
      const api = makeMockApi({ listBatchRuns: vi.fn().mockResolvedValue(makeList([])) })
      render(<AdminBatchesPage memesApi={api} />)
      await screen.findByText('move_flagged')

      await user.type(screen.getByPlaceholderText('Filter batches…'), 'zzz')

      expect(screen.getByText('No batch matches.')).toBeInTheDocument()
    })

    it('offers every run status and asks the server for the chosen one, from the first page', async () => {
      const user = userEvent.setup()
      const listBatchRuns = vi.fn().mockResolvedValue(makeList([makeRun()], 45))
      const api = makeMockApi({ listBatchRuns })
      render(<AdminBatchesPage memesApi={api} />)
      await screen.findByText('Page 1 of 3')
      await user.click(screen.getByText('Next'))
      await waitFor(() => expect(listBatchRuns).toHaveBeenCalledWith(20, 20))

      const select = screen.getByLabelText('Status')
      expect(within(select).getAllByRole('option').map((o) => o.textContent))
        .toEqual(['All statuses', 'running', 'completed', 'failed', 'aborted'])
      await user.selectOptions(select, 'failed')

      await waitFor(() => expect(listBatchRuns).toHaveBeenCalledWith(20, 0, { status: 'failed' }))
      expect(await screen.findByText('Page 1 of 3')).toBeInTheDocument()
    })

    it('asks the server for runs of batches whose name matches the typed text', async () => {
      const user = userEvent.setup()
      const listBatchRuns = vi.fn().mockResolvedValue(makeList([makeRun()]))
      const api = makeMockApi({ listBatchRuns })
      render(<AdminBatchesPage memesApi={api} />)
      await screen.findByText('Page 1 of 1')

      await user.type(screen.getByPlaceholderText('Filter runs by batch name…'), 'descr')

      await waitFor(() => expect(listBatchRuns).toHaveBeenCalledWith(20, 0, { name: 'descr' }))
      expect(screen.getByPlaceholderText('Filter runs by batch name…')).toHaveFocus() // typing never reloads the page away
    })

    it('keeps the batch rows showing the latest run while the history is filtered', async () => {
      const user = userEvent.setup()
      const listBatchRuns = vi.fn((_limit?: number, _offset?: number, filters?: { status?: string }) =>
        Promise.resolve(filters?.status ? makeList([]) : makeList([makeRun({ status: 'failed' })])))
      const api = makeMockApi({ listBatchRuns })
      render(<AdminBatchesPage memesApi={api} />)
      await waitFor(() => expect(screen.getAllByText('failed').length).toBeGreaterThan(0))

      await user.selectOptions(screen.getByLabelText('Status'), 'completed')

      await waitFor(() => expect(screen.getByText('No runs match.')).toBeInTheDocument())
      expect(screen.getAllByText('failed').length).toBeGreaterThan(0) // trends_batch row still shows its latest run
    })
  })

  describe('stats', () => {
    const renderWith = async (run: RunStatusResponse) => {
      const api = makeMockApi({ listBatchRuns: vi.fn().mockResolvedValue(makeList([run])) })
      render(<AdminBatchesPage memesApi={api} />)
      await waitFor(() => expect(screen.getAllByText('trends_batch')).toHaveLength(2))
    }

    it('shows what the run recorded, the whole object in the tooltip', async () => {
      await renderWith(makeRun({ stats: { skipped_out_of_memory: 2, steps: { ocr: 'done' } } }))
      const cell = screen.getByText('skipped_out_of_memory: 2')
      expect(cell).toHaveAttribute('title', expect.stringContaining('"ocr": "done"'))
    })

    it('shows nothing for a run that recorded no stats', async () => {
      await renderWith(makeRun({ stats: null }))
      expect(screen.queryByText(/skipped_out_of_memory/)).not.toBeInTheDocument()
    })
  })

  describe('progress', () => {
    const progress = (over: Partial<BatchProgress> = {}): BatchProgress => ({
      label: 'images', unit: 'images', done: 5203, total: 12336, rate_per_min: 19.7,
      step: { index: 2, count: 8, label: 'extract_text_from_memes' },
      updated_at: new Date(Date.now() - 20_000).toISOString(), ...over,
    })
    const renderWith = async (run: RunStatusResponse) => {
      const api = makeMockApi({ listBatchRuns: vi.fn().mockResolvedValue(makeList([run])) })
      render(<AdminBatchesPage memesApi={api} />)
      await waitFor(() => expect(screen.getAllByText('trends_batch')).toHaveLength(2))
    }

    it('renders progress bar and step line for a running run', async () => {
      await renderWith(makeRun({ status: 'running', completed_at: null, progress: progress() }))
      expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '42')
      expect(screen.getAllByText('5,203 / 12,336 images').length).toBeGreaterThan(0)
      expect(screen.getByText('step 2 of 8: extract_text_from_memes')).toBeInTheDocument()
      expect(screen.getByText('about 6 h left')).toBeInTheDocument()
      expect(screen.getByText(/updated \d+ s ago/)).toBeInTheDocument()
      expect(screen.queryByText(/stalled/i)).not.toBeInTheDocument()
    })

    it('renders no progress for a run whose progress is null', async () => {
      await renderWith(makeRun({ status: 'running', completed_at: null, progress: null }))
      expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
      expect(screen.queryByText(/updated \d+/)).not.toBeInTheDocument()
    })

    it('shows the stalled hint', async () => {
      await renderWith(makeRun({
        status: 'running', completed_at: null,
        progress: progress({ updated_at: new Date(Date.now() - 10 * 60_000).toISOString() }),
      }))
      const hint = screen.getByText('no update for 10 min')
      expect(hint).toHaveClass('text-amber-600')
      expect(screen.queryByText(/stalled/i)).not.toBeInTheDocument()
    })

    it('renders a step-only running run as a step line without bar or counts', async () => {
      await renderWith(makeRun({
        status: 'running', completed_at: null,
        progress: progress({ done: null, total: null, rate_per_min: null, unit: null }),
      }))
      expect(screen.getByText('step 2 of 8: extract_text_from_memes')).toBeInTheDocument()
      expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
      expect(screen.queryByText(/\d+ \/ \d+/)).not.toBeInTheDocument()
      expect(screen.queryByText(/ items$/)).not.toBeInTheDocument()
    })

    it('ticks the "updated N s ago" text each second and clears its timers on unmount', async () => {
      vi.useFakeTimers()
      vi.setSystemTime(new Date('2026-11-23T12:00:00Z'))
      const run = makeRun({
        status: 'running', completed_at: null,
        progress: progress({ updated_at: '2026-11-23T11:59:40Z' }),
      })
      const api = makeMockApi({ listBatchRuns: vi.fn().mockResolvedValue(makeList([run])) })
      const { unmount } = render(<AdminBatchesPage memesApi={api} />)
      await act(async () => { await vi.advanceTimersByTimeAsync(0) })
      expect(screen.getByText('updated 20 s ago')).toBeInTheDocument()

      await act(async () => { await vi.advanceTimersByTimeAsync(1000) })
      expect(screen.getByText('updated 21 s ago')).toBeInTheDocument()
      await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
      expect(screen.getByText('updated 23 s ago')).toBeInTheDocument()

      unmount()
      expect(vi.getTimerCount()).toBe(0)
    })

    it('keeps the final figure in the runs table for a completed run', async () => {
      await renderWith(makeRun({ status: 'completed', progress: progress({ done: 12336 }) }))
      expect(screen.getByText('12,336 / 12,336')).toBeInTheDocument()
      expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
    })
  })

  describe('ingestion bulks', () => {
    const openBulk = (id: string, name: string): IngestionBulk => ({
      id, name, status: 'open', stage: 'tier_a_review', created_at: '2026-11-29T00:00:00Z', completed_at: null,
      merged_into: null, stats: {}, pending_count: 1, tier_remaining: 1, job_running: false,
    })

    it('starts a bulk with the limit and name, then refreshes the runs and bulks', async () => {
      const startIngestionBulk = vi.fn().mockResolvedValue({ run_id: 'run-9', status: 'running' })
      const listIngestionBulks = vi.fn().mockResolvedValue({ items: [] })
      const listBatchRuns = vi.fn().mockResolvedValue(makeList([]))
      const api = makeMockApi({ startIngestionBulk, listIngestionBulks, listBatchRuns })
      const user = userEvent.setup()
      render(<AdminBatchesPage memesApi={api} />)

      await user.type(await screen.findByLabelText('Bulk limit'), '50')
      await user.type(screen.getByLabelText('Bulk name'), 'Weekend dump')
      const runsBefore = listBatchRuns.mock.calls.length
      const bulksBefore = listIngestionBulks.mock.calls.length
      await user.click(screen.getByRole('button', { name: 'Start bulk' }))

      await waitFor(() => expect(startIngestionBulk).toHaveBeenCalledWith({ limit: 50, name: 'Weekend dump' }))
      await waitFor(() => expect(listBatchRuns.mock.calls.length).toBeGreaterThan(runsBefore))
      await waitFor(() => expect(listIngestionBulks.mock.calls.length).toBeGreaterThan(bulksBefore))
    })

    it('starts a bulk with nulls when limit and name are left empty', async () => {
      const startIngestionBulk = vi.fn().mockResolvedValue({ run_id: 'run-9', status: 'running' })
      const api = makeMockApi({ startIngestionBulk })
      render(<AdminBatchesPage memesApi={api} />)
      await userEvent.click(await screen.findByRole('button', { name: 'Start bulk' }))
      await waitFor(() => expect(startIngestionBulk).toHaveBeenCalledWith({ limit: null, name: null }))
    })

    it('shows the reason when starting a bulk fails', async () => {
      const startIngestionBulk = vi.fn().mockRejectedValue(new Error('ingest_auto_prep is already running'))
      const api = makeMockApi({ startIngestionBulk })
      render(<AdminBatchesPage memesApi={api} />)
      await userEvent.click(await screen.findByRole('button', { name: 'Start bulk' }))
      expect(await screen.findByText('ingest_auto_prep is already running')).toBeInTheDocument()
    })

    it('sends no bulk_id and shows no picker when no bulk is open', async () => {
      const trigger = vi.fn().mockResolvedValue({ run_id: 'run-2', status: 'running' })
      const api = makeMockApi({
        listBatchNames: vi.fn().mockResolvedValue({ names: ['ingest_promote'] }),
        listIngestionBulks: vi.fn().mockResolvedValue({ items: [] }),
        triggerBatchRun: trigger,
      })
      const user = userEvent.setup()
      render(<AdminBatchesPage memesApi={api} />)

      await user.click(await screen.findByText('Run'))
      expect(screen.queryByLabelText('Bulk for ingest_promote')).toBeNull()
      await user.click(screen.getByText('Confirm?'))
      await waitFor(() => expect(trigger).toHaveBeenCalledWith('ingest_promote'))
    })

    it('with one open bulk, a bulk-level job still needs the bulk picked before Run is enabled', async () => {
      const trigger = vi.fn().mockResolvedValue({ run_id: 'run-2', status: 'running' })
      const api = makeMockApi({
        listBatchNames: vi.fn().mockResolvedValue({ names: ['ingest_promote'] }),
        listIngestionBulks: vi.fn().mockResolvedValue({ items: [openBulk('b1', 'Alpha')] }),
        triggerBatchRun: trigger,
      })
      const user = userEvent.setup()
      render(<AdminBatchesPage memesApi={api} />)

      const select = await screen.findByLabelText('Bulk for ingest_promote')
      expect(select).toHaveValue('')
      expect(screen.getByRole('option', { name: 'Choose a bulk' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Run' })).toBeDisabled()

      await user.selectOptions(select, 'b1')
      expect(screen.getByRole('button', { name: 'Run' })).toBeEnabled()
      await user.click(screen.getByText('Run'))
      await user.click(screen.getByText('Confirm?'))
      await waitFor(() => expect(trigger).toHaveBeenCalledWith('ingest_promote', { bulk_id: 'b1' }))
    })

    it('with one open bulk, ingest_auto_prep offers a new bulk (the default) or that bulk', async () => {
      const trigger = vi.fn().mockResolvedValue({ run_id: 'run-2', status: 'running' })
      const api = makeMockApi({
        listBatchNames: vi.fn().mockResolvedValue({ names: ['ingest_auto_prep'] }),
        listIngestionBulks: vi.fn().mockResolvedValue({ items: [openBulk('b1', 'Alpha')] }),
        triggerBatchRun: trigger,
      })
      const user = userEvent.setup()
      render(<AdminBatchesPage memesApi={api} />)

      const select = await screen.findByLabelText('Bulk for ingest_auto_prep')
      expect(screen.getByRole('option', { name: 'New bulk' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Run' })).toBeEnabled()
      await user.click(screen.getByText('Run'))
      await user.click(screen.getByText('Confirm?'))
      await waitFor(() => expect(trigger).toHaveBeenCalledWith('ingest_auto_prep'))

      await user.selectOptions(select, 'b1')
      await user.click(screen.getByText('Run'))
      await user.click(screen.getByText('Confirm?'))
      await waitFor(() => expect(trigger).toHaveBeenCalledWith('ingest_auto_prep', { bulk_id: 'b1' }))
    })

    it('sends the chosen bulk_id for bulk-level jobs when several bulks are open, and only for those', async () => {
      const trigger = vi.fn().mockResolvedValue({ run_id: 'run-2', status: 'running' })
      const api = makeMockApi({
        listBatchNames: vi.fn().mockResolvedValue({ names: ['ingest_promote', 'trends_batch'] }),
        listIngestionBulks: vi.fn().mockResolvedValue({ items: [openBulk('b1', 'Alpha'), openBulk('b2', 'Beta')] }),
        triggerBatchRun: trigger,
      })
      const user = userEvent.setup()
      render(<AdminBatchesPage memesApi={api} />)

      const select = await screen.findByLabelText('Bulk for ingest_promote')
      expect(screen.queryByLabelText('Bulk for trends_batch')).toBeNull()
      await user.selectOptions(select, 'b2')
      await user.click(screen.getAllByText('Run')[0])
      await user.click(screen.getByText('Confirm?'))
      await waitFor(() => expect(trigger).toHaveBeenCalledWith('ingest_promote', { bulk_id: 'b2' }))

      await user.click(screen.getAllByText('Run')[1])
      await user.click(screen.getByText('Confirm?'))
      await waitFor(() => expect(trigger).toHaveBeenCalledWith('trends_batch'))
    })

    it.each(['ingest_find_duplicates_tier_b', 'ingest_text_filter', 'ingest_promote'])(
      'shows no default bulk for %s: Run stays disabled until one is picked', async (job) => {
        const trigger = vi.fn().mockResolvedValue({ run_id: 'run-2', status: 'running' })
        const api = makeMockApi({
          listBatchNames: vi.fn().mockResolvedValue({ names: [job] }),
          listIngestionBulks: vi.fn().mockResolvedValue({ items: [openBulk('b1', 'Alpha'), openBulk('b2', 'Beta')] }),
          triggerBatchRun: trigger,
        })
        const user = userEvent.setup()
        render(<AdminBatchesPage memesApi={api} />)
        const select = await screen.findByLabelText(`Bulk for ${job}`)
        expect(select).toHaveValue('')
        const run = screen.getByRole('button', { name: 'Run' })
        expect(run).toBeDisabled()
        await user.click(run)
        expect(screen.queryByText('Confirm?')).toBeNull()
        expect(trigger).not.toHaveBeenCalled()

        await user.selectOptions(select, 'b2')
        await user.click(screen.getByText('Run'))
        await user.click(screen.getByText('Confirm?'))
        await waitFor(() => expect(trigger).toHaveBeenCalledWith(job, { bulk_id: 'b2' }))
      })

    it('lets ingest_auto_prep start a new bulk or continue an open one', async () => {
      const trigger = vi.fn().mockResolvedValue({ run_id: 'run-2', status: 'running' })
      const api = makeMockApi({
        listBatchNames: vi.fn().mockResolvedValue({ names: ['ingest_auto_prep'] }),
        listIngestionBulks: vi.fn().mockResolvedValue({ items: [openBulk('b1', 'Alpha'), openBulk('b2', 'Beta')] }),
        triggerBatchRun: trigger,
      })
      const user = userEvent.setup()
      render(<AdminBatchesPage memesApi={api} />)
      const select = await screen.findByLabelText('Bulk for ingest_auto_prep')
      await user.click(screen.getByText('Run'))
      await user.click(screen.getByText('Confirm?'))
      await waitFor(() => expect(trigger).toHaveBeenCalledWith('ingest_auto_prep')) // default: a new bulk

      await user.selectOptions(select, 'b1')
      await user.click(screen.getByText('Run'))
      await user.click(screen.getByText('Confirm?'))
      await waitFor(() => expect(trigger).toHaveBeenCalledWith('ingest_auto_prep', { bulk_id: 'b1' }))
    })
  })
})
