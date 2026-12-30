import { render, screen, waitFor, act, fireEvent } from '@testing-library/react'
import { StrictMode } from 'react'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import MemePage from './MemePage'
import { FeaturesProvider } from '../features/FeaturesProvider'
import type { Stage } from '../features/visibility'
import { ComicsRequestError } from '../api/errors'
import { makeMockApi, DEFAULT_MOCK_MEME } from '../test/mockApi'

function renderMeme(stage: Stage, overrides: Parameters<typeof makeMockApi>[0] = {}) {
  const api = makeMockApi({
    getDescriptions: vi.fn().mockResolvedValue([{ promptKey: 'plain', text: 'a cat', feedback: null }]),
    ...overrides,
  })
  const router = createMemoryRouter(
    [{ path: '/memes/:id', element: <MemePage memesApi={api} /> }],
    { initialEntries: [`/memes/${DEFAULT_MOCK_MEME.id}`] },
  )
  render(
    <StrictMode>
      <FeaturesProvider stage={stage} loadCapabilities={() => Promise.resolve(null)}>
        <RouterProvider router={router} />
      </FeaturesProvider>
    </StrictMode>,
  )
  return api
}

describe('MemePage on a prod build', () => {
  it('shows the meme and the read-only blocks but none of the curator controls', async () => {
    const api = renderMeme('prod')
    await screen.findByText(`Meme ${DEFAULT_MOCK_MEME.id}`)
    await screen.findByText('a cat')
    fireEvent.click(screen.getByRole('tab', { name: 'Stats' }))
    await screen.findByTestId('popularity-value')

    expect(screen.queryByRole('heading', { name: 'Profile' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Situation')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Description note')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Save note' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Flagged')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Approve/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Reject/ })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Set popularity')).not.toBeInTheDocument()

    // nothing the curator controls read or any comics endpoint is asked for
    expect(api.getCuratedProfile).not.toHaveBeenCalled()
    expect(api.getImageIsFlagged).not.toHaveBeenCalled()
    expect(api.comicsByImage).not.toHaveBeenCalled()
    expect(api.comicsAddability).not.toHaveBeenCalled()
    expect(api.listComics).not.toHaveBeenCalled()
    expect(api.getMeme).toHaveBeenCalledTimes(1)
  })
})

function renderContributor(contribute: boolean, overrides: Parameters<typeof makeMockApi>[0] = {}) {
  const api = makeMockApi({
    getDescriptions: vi.fn().mockResolvedValue([]),
    getContributionContext: vi.fn().mockResolvedValue({ note: 'live note', pendingNote: null, pendingFlag: null }),
    ...overrides,
  })
  const router = createMemoryRouter(
    [{ path: '/memes/:id', element: <MemePage memesApi={api} /> }],
    { initialEntries: [`/memes/${DEFAULT_MOCK_MEME.id}`] },
  )
  const snapshot = { features: { contribute } as never, role: 'contributor' as const, auth: { googleWebClientId: null, anonymousAccess: 'browse' as const } }
  render(
    <StrictMode>
      <FeaturesProvider stage="prod" loadCapabilities={() => Promise.resolve(snapshot)}>
        <RouterProvider router={router} />
      </FeaturesProvider>
    </StrictMode>,
  )
  return api
}

describe('MemePage contribution buttons on a prod build', () => {
  it('shows the two buttons to a contributor and opens the dialogs with the live context', async () => {
    const api = renderContributor(true)
    expect(await screen.findByRole('button', { name: 'Suggest a note' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Suggest a flag' })).toBeInTheDocument()
    await waitFor(() => expect(api.getContributionContext).toHaveBeenCalledWith(DEFAULT_MOCK_MEME.id))
    fireEvent.click(screen.getByRole('button', { name: 'Suggest a note' }))
    expect(await screen.findByDisplayValue('live note')).toBeInTheDocument()
  })

  it('shows neither button without the contribute capability and never asks for the context', async () => {
    const api = renderContributor(false)
    await screen.findByText(`Meme ${DEFAULT_MOCK_MEME.id}`)
    await act(async () => {})
    expect(screen.queryByRole('button', { name: 'Suggest a note' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Suggest a flag' })).not.toBeInTheDocument()
    expect(api.getContributionContext).not.toHaveBeenCalled()
  })

  it('shows no buttons when capabilities are missing (fail closed)', async () => {
    renderMeme('prod')
    await screen.findByText(`Meme ${DEFAULT_MOCK_MEME.id}`)
    expect(screen.queryByRole('button', { name: 'Suggest a note' })).not.toBeInTheDocument()
  })
})

describe('MemePage on a dev build', () => {
  it('has no contribution buttons: the curator panel is shown instead', async () => {
    const api = renderMeme('dev')
    await screen.findByLabelText('Situation')
    expect(screen.queryByRole('button', { name: 'Suggest a note' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Suggest a flag' })).not.toBeInTheDocument()
    expect(api.getContributionContext).not.toHaveBeenCalled()
  })

  it('keeps every curator control and the comics block', async () => {
    const api = renderMeme('dev')
    await screen.findByLabelText('Situation')
    await screen.findByLabelText('Description note')
    expect(screen.getByLabelText('Flagged')).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: /^Approve/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Reject/ })).toBeInTheDocument()
    // popularity and the comics block sit in the Stats tab, which loads once opened
    fireEvent.click(screen.getByRole('tab', { name: 'Stats' }))
    expect(await screen.findByLabelText('Set popularity')).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: 'Add to comics…' })).toBeInTheDocument()
    expect(api.comicsByImage).toHaveBeenCalledWith(DEFAULT_MOCK_MEME.id)
  })

  it('renders the meme without a banner when every comics call answers 404', async () => {
    const notFound = () => Promise.reject(new ComicsRequestError(404, {}))
    const api = renderMeme('dev', {
      comicsByImage: vi.fn().mockImplementation(notFound),
      comicsAddability: vi.fn().mockImplementation(notFound),
      listComics: vi.fn().mockImplementation(notFound),
    })
    await screen.findByText(`Meme ${DEFAULT_MOCK_MEME.id}`)
    await screen.findByLabelText('Situation')
    fireEvent.click(screen.getByRole('tab', { name: 'Stats' }))  // the comics block loads once the tab is opened
    await waitFor(() => expect(api.comicsByImage).toHaveBeenCalled())
    await act(async () => {})
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Add to comics…' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Create comics' })).not.toBeInTheDocument()
    expect(screen.queryByTestId('comics-membership')).not.toBeInTheDocument()
  })
})
