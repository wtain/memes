import { act, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import type { ReactNode } from "react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import type { MemesApi } from "../api/MemesApi"
import { LanguageSwitch } from "../i18n/LanguageSwitch"
import { expectNoLatin, renderRussian } from "../test/russian"
import TrendHistoryPage from "./TrendHistoryPage"
import TrendsDatePage from "./TrendsDatePage"
import TrendsPage from "./TrendsPage"

// Recharts draws nothing in jsdom; this shows what the chart is given.
type ChartText = (value: number) => string
vi.mock("recharts", () => ({
  ResponsiveContainer: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  LineChart: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  CartesianGrid: () => null,
  XAxis: () => null,
  YAxis: ({ tickFormatter }: { tickFormatter: ChartText }) => <div data-testid="tick">{tickFormatter(20000)}</div>,
  Tooltip: ({ formatter }: { formatter: ChartText }) => <div data-testid="tooltip">{formatter(30000)}</div>,
  Line: ({ name }: { name: string }) => <div data-testid="series">{name}</div>,
}))

const DATE = "2026-03-05"
const entry = { label: "новости", name: "котики", value: 12345 }

function api(overrides: Partial<MemesApi> = {}): MemesApi {
  return {
    getTrendsDates: vi.fn().mockResolvedValue([DATE]),
    getLatestTrendsRun: vi.fn().mockResolvedValue({ runId: "1" }),
    getTrendsRun: vi.fn().mockResolvedValue([entry]),
    getTrendsHistory: vi.fn().mockResolvedValue([{ ...entry, runId: "1", date: DATE }]),
    ...overrides,
  } as unknown as MemesApi
}
const failing = () => vi.fn().mockRejectedValue(new Error("boom: internal"))

const show = (page: ReactNode, path = "/", route = "*") => renderRussian(
  <MemoryRouter initialEntries={[path]}>
    <LanguageSwitch />
    <Routes><Route path={route} element={page} /></Routes>
  </MemoryRouter>,
)
const history = (memesApi: MemesApi) => show(
  <TrendHistoryPage memesApi={memesApi} />,
  `/trends/history/${encodeURIComponent("новости")}/${encodeURIComponent("котики")}`,
  "/trends/history/:label/:name",
)
const datePage = (memesApi: MemesApi) =>
  show(<TrendsDatePage memesApi={memesApi} />, `/trends/date/${DATE}`, "/trends/date/:date")

const grouped = (n: number) => new Intl.NumberFormat("ru-RU").format(n)

beforeEach(() => {
  localStorage.clear()
  vi.useFakeTimers({ toFake: ["Date"] })
  vi.setSystemTime(new Date(2026, 2, 15))
})
afterEach(() => vi.useRealTimers())

describe("Trends in Russian", () => {
  it("shows the latest run, the table and the calendar", async () => {
    const { container } = show(<TrendsPage memesApi={api()} />)
    expect(await screen.findByText("котики")).toBeInTheDocument()
    expect(screen.getByRole("heading", { name: "Тренды" })).toBeInTheDocument()
    expect(screen.getByText(`Последний успешный запуск: ${DATE}`)).toBeInTheDocument()
    expect(screen.getByText("Март 2026")).toBeInTheDocument()
    for (const day of ["Вс", "Пн", "Вт", "Ср", "Чт", "Пт", "Сб"]) expect(screen.getByText(day)).toBeInTheDocument()
    expect(screen.getByRole("cell", { name: grouped(12345) })).toBeInTheDocument()
    expectNoLatin(container)
  })

  it("follows a language switch without reloading", async () => {
    const memesApi = api()
    show(<TrendsPage memesApi={memesApi} />)
    await screen.findByText("котики")
    await userEvent.click(screen.getByRole("button", { name: "EN" }))
    expect(screen.getByText("March 2026")).toBeInTheDocument()
    expect(screen.getByText("Su")).toBeInTheDocument()
    expect(screen.getByRole("cell", { name: "12345" })).toBeInTheDocument()
    expect(memesApi.getTrendsRun).toHaveBeenCalledTimes(1)
  })

  it("replaces a raw error message with a fixed one", async () => {
    const { container } = show(<TrendsPage memesApi={api({ getLatestTrendsRun: failing() })} />)
    expect(await screen.findByText("Не удалось загрузить тренды.")).toBeInTheDocument()
    expect(screen.queryByText(/boom/)).not.toBeInTheDocument()
    expectNoLatin(container)
  })

  it("says there is no data", async () => {
    const getLatestTrendsRun = vi.fn().mockRejectedValue(new Error("404"))
    const { container } = show(<TrendsPage memesApi={api({ getLatestTrendsRun })} />)
    expect(await screen.findByText("Данных о трендах нет.")).toBeInTheDocument()
    expectNoLatin(container)
  })

  it("shows a date page", async () => {
    const { container } = datePage(api({ getTrendsRun: vi.fn().mockResolvedValue([]) }))
    expect(await screen.findByText("За эту дату трендов нет.")).toBeInTheDocument()
    expectNoLatin(container)
  })

  it("says a date has no data", async () => {
    const getLatestTrendsRun = vi.fn().mockRejectedValue(new Error("404"))
    const { container } = datePage(api({ getLatestTrendsRun }))
    expect(await screen.findByText("За эту дату нет данных о трендах.")).toBeInTheDocument()
    expectNoLatin(container)
  })

  it("shows a trend history with a translated chart", async () => {
    const { container } = history(api())
    expect(await screen.findByRole("columnheader", { name: "Дата" })).toBeInTheDocument()
    expect(screen.getByTestId("series")).toHaveTextContent("Количество")
    expect(screen.getByTestId("tick").textContent).toBe(grouped(20000))
    expect(screen.getByTestId("tooltip").textContent).toBe(grouped(30000))
    expect(screen.getByRole("cell", { name: grouped(12345) })).toBeInTheDocument()
    expectNoLatin(container)
    await act(async () => { screen.getByRole("button", { name: "EN" }).click() })
    expect(screen.getByTestId("series").textContent).toBe("value")
    expect(screen.getByTestId("tooltip").textContent).toBe("30000")
  })

  it("replaces a raw history error", async () => {
    const { container } = history(api({ getTrendsHistory: failing() }))
    expect(await screen.findByText("Не удалось загрузить историю тренда.")).toBeInTheDocument()
    expect(screen.queryByText(/boom/)).not.toBeInTheDocument()
    expectNoLatin(container)
  })

  it("says there is no history", async () => {
    const { container } = history(api({ getTrendsHistory: vi.fn().mockResolvedValue([]) }))
    expect(await screen.findByText("Истории нет.")).toBeInTheDocument()
    expectNoLatin(container)
  })
})
