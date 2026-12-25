import { screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import type { MemesApi } from "../api/MemesApi"
import { rememberSearch } from "../home/recentSearches"
import { makeMockApi } from "../test/mockApi"
import { expectNoLatin, renderRussian } from "../test/russian"
import type { Meme } from "../types/generated/all"
import { ToastProvider } from "../ui"
import ExplorePage from "./ExplorePage"
import HomePage from "./HomePage"
import RecommendationsPage from "./RecommendationsPage"
import SearchPage from "./SearchPage"
import TrendingMemesPage from "./TrendingMemesPage"

// Virtuoso renders nothing in jsdom; this renders every row.
vi.mock("react-virtuoso", () => ({
  Virtuoso: (props: { data: unknown[]; itemContent: (index: number, item: unknown) => React.ReactNode }) => (
    <div>{props.data.map((row, i) => <div key={i}>{props.itemContent(i, row)}</div>)}</div>
  ),
}))

const meme = (id: string): Meme => ({
  id, imageUrl: `/i/${id}`, text: ["Привет, мир"], flagged: false,
  tags: ["котики", "понедельник"].map(name => ({ name, category: "тема" })),
})
const memes = (n: number, prefix = "м") => Array.from({ length: n }, (_, i) => meme(`${prefix}${i}`))
const feed = (items: Meme[]) => ({ items, hasNext: false })
const trendingFeed = (items: Meme[]) => ({ items: items.map(m => ({ meme: m, popularity: 3 })), hasNext: false })
const down = () => vi.fn().mockRejectedValue(new Error("нет связи"))
const pending = () => vi.fn(() => new Promise<never>(() => undefined))

function show(Page: React.ComponentType<{ memesApi: MemesApi }>, api: MemesApi, path = "/", stage?: "dev") {
  return renderRussian(
    <ToastProvider>
      <MemoryRouter initialEntries={[path]}><Page memesApi={api} /></MemoryRouter>
    </ToastProvider>,
    stage ? { features: { stage } } : {},
  )
}

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
  vi.spyOn(window, "scrollTo").mockImplementation(() => {})
})
afterEach(() => vi.restoreAllMocks())

describe("Home in Russian", () => {
  const api = (overrides: Partial<MemesApi> = {}) => makeMockApi({
    searchMemes: vi.fn().mockImplementation(async (request: { query?: string }) =>
      feed(request.query === undefined ? memes(3) : memes(3, "проба"))),
    getTrendingMemes: vi.fn().mockResolvedValue(trendingFeed(memes(3, "тренд"))),
    ...overrides,
  })

  it("rails and example searches", async () => {
    const { container } = show(HomePage, api())
    expect(await screen.findByRole("group", { name: "Примеры запросов" })).toBeInTheDocument()
    expect(await screen.findByRole("region", { name: "Популярное" })).toBeInTheDocument()
    expect(screen.getByRole("region", { name: "Недавно добавленные" })).toBeInTheDocument()
    expectNoLatin(container)
  })

  it("last searches", async () => {
    rememberSearch("рыжий кот")
    const { container } = show(HomePage, api())
    expect(await screen.findByRole("region", { name: "Популярное" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Очистить историю запросов" })).toHaveTextContent("Очистить")
    expectNoLatin(container)
  })

  it("empty", async () => {
    const { container } = show(HomePage, api({
      searchMemes: vi.fn().mockResolvedValue(feed([])),
      getTrendingMemes: vi.fn().mockResolvedValue(trendingFeed([])),
    }))
    expect(await screen.findByText("Здесь пока пусто, загляните позже.")).toBeInTheDocument()
    expectNoLatin(container)
  })

  it("empty for an uploader: the Upload button stays English", async () => {
    const { container } = show(HomePage, api({
      searchMemes: vi.fn().mockResolvedValue(feed([])),
      getTrendingMemes: vi.fn().mockResolvedValue(trendingFeed([])),
    }), "/", "dev")
    expect(await screen.findByText("Мемов пока нет.")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Upload memes" })).toBeInTheDocument()
    expectNoLatin(container, ["Upload", "memes"])
  })

  it("both feeds failed", async () => {
    const { container } = show(HomePage, api({ searchMemes: down(), getTrendingMemes: down() }))
    expect(await screen.findByText("Не удалось загрузить новые мемы.")).toBeInTheDocument()
    expect(await screen.findByText("Не удалось загрузить популярные мемы.")).toBeInTheDocument()
    expectNoLatin(container)
  })

  it("loading, with the Reply shortcut", async () => {
    const { container } = show(HomePage, api({ searchMemes: pending(), getTrendingMemes: pending() }), "/", "dev")
    expect(await screen.findByRole("link", { name: "Открыть" })).toHaveAttribute("href", "/reply")
    expect(screen.getByText("Ответьте мемом")).toBeInTheDocument()
    expectNoLatin(container)
  })
})

describe("Search in Russian", () => {
  it("results with filters and the miss button", async () => {
    const api = makeMockApi({
      searchMemes: vi.fn().mockResolvedValue({
        ...feed(memes(3)), searchId: "поиск-1",
        facets: [{ name: "тема", buckets: [{ value: "котики", count: 2 }] }],
      }),
    })
    const { container } = show(SearchPage, api, "/search?q=кот")
    expect(await screen.findByRole("button", { name: "Нужного здесь нет" })).toBeInTheDocument()
    expect(await screen.findAllByRole("img", { name: "Мем" })).toHaveLength(3)
    expect(screen.getByPlaceholderText("Поиск мемов...")).toBeInTheDocument()
    expectNoLatin(container)
  })

  it.each([
    ["no match", () => vi.fn().mockResolvedValue(feed([])), "Подходящих мемов нет"],
    ["failed", down, "Не удалось загрузить мемы"],
  ])("%s", async (_, searchMemes, title) => {
    const { container } = show(SearchPage, makeMockApi({ searchMemes: searchMemes() }), "/search?q=кот")
    expect(await screen.findByText(title)).toBeInTheDocument()
    expectNoLatin(container)
  })
})

describe("Explore in Russian", () => {
  it.each([
    ["loaded", () => vi.fn().mockResolvedValue(feed(memes(2))), () => screen.findAllByRole("img", { name: "Мем" })],
    ["empty", () => vi.fn().mockResolvedValue(feed([])), () => screen.findByText("Здесь пока пусто")],
    ["failed", down, () => screen.findByText("Не удалось загрузить мемы")],
  ])("%s", async (_, searchMemes, ready) => {
    const { container } = show(ExplorePage, makeMockApi({ searchMemes: searchMemes() }))
    await ready()
    expect(screen.getByRole("heading", { level: 1, name: "Обзор" })).toBeInTheDocument()
    expectNoLatin(container)
  })
})

describe("Recommendations in Russian", () => {
  it.each([
    ["loaded", () => vi.fn().mockResolvedValue(feed(memes(2))), () => screen.findAllByRole("img", { name: "Мем" })],
    ["empty", () => vi.fn().mockResolvedValue(feed([])), () => screen.findByText("Здесь пока пусто")],
    ["failed", down, () => screen.findByText("Не удалось загрузить мемы")],
  ])("%s", async (_, getRecommendations, ready) => {
    const { container } = show(RecommendationsPage, makeMockApi({ getRecommendations: getRecommendations() }))
    await ready()
    expect(screen.getByRole("heading", { level: 1, name: "Рекомендации" })).toBeInTheDocument()
    expect(screen.getByPlaceholderText("Фильтр рекомендаций...")).toBeInTheDocument()
    expectNoLatin(container)
  })
})

describe("Trending memes in Russian", () => {
  const items = [{ meme: meme("м1"), popularity: 12, windowGain: 4 }]

  it("cards with figures and Show more, and the window switch marks the pressed option", async () => {
    const getTrendingMemes = vi.fn().mockResolvedValue({ items, hasNext: true, nextCursor: "далее" })
    const { container } = show(TrendingMemesPage, makeMockApi({ getTrendingMemes }), "/trending-memes?window=30d")
    expect(await screen.findByRole("button", { name: "Показать ещё" })).toBeInTheDocument()
    expect(screen.getByText("Популярность 12")).toBeInTheDocument()
    expect(screen.getByText("+4 за 30 дней")).toBeInTheDocument()
    const windows = screen.getByRole("group", { name: "Период" })
    expect(within(windows).getByRole("button", { name: "За 30 дней" })).toHaveAttribute("aria-pressed", "true")
    expectNoLatin(container)

    await userEvent.click(within(windows).getByRole("button", { name: "За всё время" }))
    expect(within(windows).getByRole("button", { name: "За всё время" })).toHaveAttribute("aria-pressed", "true")
  })

  it("loading", async () => {
    const { container } = show(TrendingMemesPage, makeMockApi({ getTrendingMemes: pending() }))
    expect(await screen.findByText("Загрузка...")).toBeInTheDocument()
    expectNoLatin(container)
  })

  it.each([
    ["/trending-memes", "Популярных мемов пока нет"],
    ["/trending-memes?window=30d", "За последние 30 дней популярных мемов нет"],
  ])("empty %s", async (path, title) => {
    const { container } = show(TrendingMemesPage, makeMockApi(), path)
    expect(await screen.findByText(title)).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Смотреть мемы" })).toBeInTheDocument()
    expectNoLatin(container)
  })

  it("failed", async () => {
    const { container } = show(TrendingMemesPage, makeMockApi({ getTrendingMemes: down() }))
    expect(await screen.findByText("Не удалось загрузить популярные мемы.")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Повторить" })).toBeInTheDocument()
    expectNoLatin(container)
  })
})
