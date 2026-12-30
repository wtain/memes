import { act, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { StrictMode } from "react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import type { MemesApi } from "../api/MemesApi"
import { TooManyRequestsError } from "../api/errors"
import { MemeDetails } from "../components/MemeDetails"
import { DEFAULT_MOCK_MEME, makeMockApi } from "../test/mockApi"
import { expectNoLatin, renderRussian } from "../test/russian"
import ConceptPage from "./ConceptPage"
import ConceptsPage from "./ConceptsPage"
import ExplorePage from "./ExplorePage"
import HomePage from "./HomePage"
import MemePage from "./MemePage"
import RecommendationsPage from "./RecommendationsPage"
import SearchPage from "./SearchPage"
import TrendingMemesPage from "./TrendingMemesPage"

const captured: { endReached?: () => void; startReached?: () => void } = {}
vi.mock("react-virtuoso", () => ({
  Virtuoso: (props: { data: unknown[]; itemContent: (index: number, item: unknown) => React.ReactNode; endReached?: () => void; startReached?: () => void }) => {
    captured.endReached = props.endReached
    captured.startReached = props.startReached
    return <div>{props.data.map((row, i) => <div key={i}>{props.itemContent(i, row)}</div>)}</div>
  },
}))

const EN = "Too many requests. Try again in a minute, or sign in."
const RU = "Слишком много запросов. Попробуйте через минуту или войдите."

type Page = React.ComponentType<{ memesApi: MemesApi }>
type Method = "searchMemes" | "getRecommendations" | "getTrendingMemes" | "getMeme" | "listConcepts" | "getConcept" | "getTopImagesForConcept"

const PAGES: [name: string, Page, path: string, route: string, method: Method, generic: string][] = [
  ["Home, recent", HomePage, "/", "/", "searchMemes", "Could not load recent memes."],
  ["Home, trending", HomePage, "/", "/", "getTrendingMemes", "Could not load trending memes."],
  ["Explore", ExplorePage, "/explore", "/explore", "searchMemes", "Could not load memes"],
  ["Search", SearchPage, "/search?q=cat", "/search", "searchMemes", "Could not load memes"],
  ["Recommendations", RecommendationsPage, "/recommendations", "/recommendations", "getRecommendations", "Could not load memes"],
  ["Trending memes", TrendingMemesPage, "/trending-memes", "/trending-memes", "getTrendingMemes", "Could not load trending memes."],
  ["Meme", MemePage, "/memes/m1", "/memes/:id", "getMeme", "Could not load this meme"],
  ["Concepts", ConceptsPage, "/concepts", "/concepts", "listConcepts", "Could not load concepts"],
  ["Concept", ConceptPage, "/concepts/1", "/concepts/:id", "getConcept", "Could not load concepts"],
  ["Concept memes", ConceptPage, "/concepts/1", "/concepts/:id", "getTopImagesForConcept", "Could not load memes"],
]

const failing = (method: Method, error: Error) => makeMockApi({
  getConcept: vi.fn().mockResolvedValue({ id: 1, name: "коты" }),
  [method]: vi.fn().mockRejectedValue(error),
})
const tree = (Page: Page, path: string, route: string, api: MemesApi) => (
  <MemoryRouter initialEntries={[path]}>
    <Routes><Route path={route} element={<Page memesApi={api} />} /></Routes>
  </MemoryRouter>
)

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
  vi.spyOn(window, "scrollTo").mockImplementation(() => {})
})
afterEach(() => vi.restoreAllMocks())

describe("a load refused with 429", () => {
  it.each(PAGES)("%s says so instead of the generic error", async (_, Page, path, route, method, generic) => {
    render(<StrictMode>{tree(Page, path, route, failing(method, new TooManyRequestsError()))}</StrictMode>)
    expect(await screen.findByText(EN)).toBeInTheDocument()
    expect(screen.queryByText(generic)).not.toBeInTheDocument()
  })

  it.each(PAGES)("%s keeps the generic error for another failure", async (_, Page, path, route, method, generic) => {
    render(tree(Page, path, route, failing(method, new Error("down"))))
    expect(await screen.findByText(generic)).toBeInTheDocument()
    expect(screen.queryByText(EN)).not.toBeInTheDocument()
  })

  it.each(PAGES)("%s in Russian", async (_, Page, path, route, method) => {
    const { container } = renderRussian(tree(Page, path, route, failing(method, new TooManyRequestsError())))
    expect(await screen.findByText(RU)).toBeInTheDocument()
    expectNoLatin(container)
  })

  it("does not suggest that the meme was removed", async () => {
    render(tree(MemePage, "/memes/m1", "/memes/:id", failing("getMeme", new TooManyRequestsError())))
    await screen.findByText(EN)
    expect(screen.queryByText(/may have been removed/)).not.toBeInTheDocument()
  })

  it("keeps the loaded cards when a later page is refused", async () => {
    const searchMemes = vi.fn()
      .mockResolvedValueOnce({ items: [DEFAULT_MOCK_MEME], hasNext: true, nextCursor: "c" })
      .mockRejectedValue(new TooManyRequestsError())
    render(tree(ExplorePage, "/explore", "/explore", makeMockApi({ searchMemes })))
    await screen.findByRole("img", { name: "Meme" })
    await act(async () => { captured.endReached?.() })
    expect(await screen.findByText(EN)).toBeInTheDocument()
    expect(screen.getByRole("img", { name: "Meme" })).toBeInTheDocument()
  })

  it("Try again reloads the concept list, the concept and its memes", async () => {
    for (const [, Page, path, route, method] of PAGES.filter(([name]) => name.startsWith("Concept"))) {
      const api = failing(method, new TooManyRequestsError())
      const { unmount } = render(tree(Page, path, route, api))
      const button = await screen.findByRole("button", { name: "Try again" })
      vi.mocked(api[method]).mockResolvedValue(
        (method === "listConcepts" ? [] : method === "getConcept" ? { id: 1, name: "cats" } : { items: [], hasNext: false }) as never)
      await userEvent.click(button)
      await waitFor(() => expect(screen.queryByText(EN)).not.toBeInTheDocument())
      expect(api[method]).toHaveBeenCalledTimes(2)
      unmount()
    }
  })

  it("the Similar tab's error clears once the other source answers", async () => {
    const similarMemes = vi.fn()
      .mockRejectedValueOnce(new TooManyRequestsError())
      .mockResolvedValue({ items: [], hasNext: false })
    render(<MemoryRouter><MemeDetails meme={DEFAULT_MOCK_MEME} memesApi={makeMockApi({ similarMemes })} /></MemoryRouter>)
    await userEvent.click(screen.getByRole("tab", { name: "Similar" }))
    await screen.findByText(EN)
    await userEvent.click(screen.getByRole("button", { name: "Semantic" }))
    expect(await screen.findByText("No semantic similarity available for this image yet")).toBeInTheDocument()
    expect(screen.queryByText(EN)).not.toBeInTheDocument()
  })

  it("says so when an earlier page is refused on the way back, and keeps the cards", async () => {
    let page = 0
    let refuse = false
    const searchMemes = vi.fn(async () => {
      if (refuse) throw new TooManyRequestsError()
      page += 1
      return { items: [{ ...DEFAULT_MOCK_MEME, id: `p${page}` }], hasNext: true, nextCursor: `c${page}` }
    })
    render(tree(ExplorePage, "/explore", "/explore", makeMockApi({ searchMemes })))
    await screen.findByRole("img", { name: "Meme" })
    // Five pages: the first one is evicted, so going back has to fetch it again.
    for (let i = 0; i < 4; i++) await act(async () => { captured.endReached?.() })
    refuse = true
    await act(async () => { captured.startReached?.() })
    expect(searchMemes).toHaveBeenCalledTimes(6)
    expect(await screen.findByRole("alert")).toHaveTextContent(EN)
    expect(screen.getAllByRole("img", { name: "Meme" })).toHaveLength(4)
  })

  it("the Similar tab does not claim there are no similar images", async () => {
    const api = makeMockApi({ similarMemes: vi.fn().mockRejectedValue(new TooManyRequestsError()) })
    render(<MemoryRouter><MemeDetails meme={DEFAULT_MOCK_MEME} memesApi={api} /></MemoryRouter>)
    await userEvent.click(screen.getByRole("tab", { name: "Similar" }))
    expect(await screen.findByText(EN)).toBeInTheDocument()
    expect(screen.queryByText("No similar images found")).not.toBeInTheDocument()
  })
})

describe("RecommendationsPage filter", () => {
  it("asks once for a typed word, not once per letter", async () => {
    const api = makeMockApi({ getRecommendations: vi.fn().mockResolvedValue({ items: [], hasNext: false }) })
    render(tree(RecommendationsPage, "/recommendations", "/recommendations", api))
    await waitFor(() => expect(api.getRecommendations).toHaveBeenCalledTimes(1))
    await userEvent.type(screen.getByPlaceholderText("Filter recommendations..."), "cats")
    await waitFor(() => expect(api.getRecommendations).toHaveBeenLastCalledWith("cats", 36, undefined))
    expect(api.getRecommendations).toHaveBeenCalledTimes(2)
  })
})
