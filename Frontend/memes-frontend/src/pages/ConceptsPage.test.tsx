import { render, screen, act, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode } from 'react'
import { MemoryRouter } from 'react-router-dom'
import ConceptsPage from './ConceptsPage'
import { makeMockApi } from '../test/mockApi'
import { expectNoLatin, renderRussian } from '../test/russian'

describe('ConceptsPage', () => {
  it('calls listConcepts once per mount (production behaviour)', async () => {
    const api = makeMockApi()
    render(<MemoryRouter><ConceptsPage memesApi={api} /></MemoryRouter>)
    await act(async () => {})
    expect(api.listConcepts).toHaveBeenCalledTimes(1)
  })

  it('renders a row for each concept returned', async () => {
    const api = makeMockApi({
      listConcepts: vi.fn().mockResolvedValue([
        { id: 1, name: 'cats' },
        { id: 2, name: 'dogs' },
      ]),
    })
    render(<MemoryRouter><ConceptsPage memesApi={api} /></MemoryRouter>)
    await waitFor(() => {
      expect(screen.getByText('cats')).toBeInTheDocument()
      expect(screen.getByText('dogs')).toBeInTheDocument()
    })
  })

  it('in StrictMode renders concepts without duplication', async () => {
    const api = makeMockApi({
      listConcepts: vi.fn().mockResolvedValue([{ id: 1, name: 'cats' }]),
    })
    render(
      <StrictMode>
        <MemoryRouter><ConceptsPage memesApi={api} /></MemoryRouter>
      </StrictMode>
    )
    await waitFor(() => expect(screen.getByText('cats')).toBeInTheDocument())
    expect(screen.getAllByText('cats')).toHaveLength(1)
  })
})

describe('ConceptsPage when the list cannot be loaded', () => {
  it('shows the error without an empty table', async () => {
    const api = makeMockApi({ listConcepts: vi.fn().mockRejectedValue(new Error('down')) })
    render(<MemoryRouter><ConceptsPage memesApi={api} /></MemoryRouter>)
    expect(await screen.findByText('Could not load concepts')).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })
})

describe('ConceptsPage in Russian', () => {
  it('leaves no English on the table and the concept pop-up', async () => {
    const api = makeMockApi({ listConcepts: vi.fn().mockResolvedValue([{ id: 1, name: 'коты' }]) })
    const { container } = renderRussian(<MemoryRouter><ConceptsPage memesApi={api} /></MemoryRouter>)
    const row = await screen.findByText('коты')
    expect(screen.getByRole('columnheader', { name: 'Название' })).toBeInTheDocument()
    expectNoLatin(container)

    await userEvent.click(row)
    expect(await screen.findByText('Здесь пока пусто')).toBeInTheDocument()
    expect(screen.getByText('Концепт: коты')).toBeInTheDocument()
    expectNoLatin(document.body)
  })
})
