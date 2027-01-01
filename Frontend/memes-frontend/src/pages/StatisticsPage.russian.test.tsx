import { act, screen } from "@testing-library/react"
import type { MemesApi } from "../api/MemesApi"
import { MemoryRouter } from "react-router-dom"
import { LanguageSwitch } from "../i18n/LanguageSwitch"
import { chooseLanguage } from "../test/chooseLanguage"
import { expectNoLatin, renderRussian } from "../test/russian"
import type { StatisticsResponse } from "../types/generated/all"
import StatisticsPage from "./StatisticsPage"

function makeStats(flagged: number, computedAt: string | null = null): StatisticsResponse {
  return {
    memes: {
      total: 12345, pending: 1, rejected: 2, with_embeddings: 9, with_ocr: 8, with_tags: 4,
      without_tags: 6, with_descriptions: 5, with_concept_tags: 3, flagged,
      duplicate_clusters: 2, ocr_missing_text_heavy_classification: 1,
      text_heavy_missing_embeddings: 2, embeddings_missing_lemmas: 3,
    },
    content: {
      ocr_texts: 20, tags: 8, tag_keys: 3, tag_values: 6, concepts: 4, concept_image_sets: 2,
      concept_images: 7, descriptions_approved: 1, descriptions_rejected: 1,
      descriptions_feedback_total: 2,
    },
    trends: { runs: 1, trend_sources: 2 },
    comics: { draft: 2, built: 3, panelsKept: 7, panelsRetired: 4, builtUnprocessed: 1 },
    computed_at: computedAt,
  }
}

function setup() {
  let resolve!: (v: StatisticsResponse) => void
  let resolveLive!: (v: StatisticsResponse) => void
  let reject!: (e: Error) => void
  let rejectLive!: (e: Error) => void
  const snapshot = new Promise<StatisticsResponse>((res, rej) => { resolve = res; reject = rej })
  const live = new Promise<StatisticsResponse>((res, rej) => { resolveLive = res; rejectLive = rej })
  const getStatistics = vi.fn((options?: { live?: boolean }) => (options?.live ? live : snapshot))
  const view = renderRussian(<MemoryRouter>
    <LanguageSwitch />
    <StatisticsPage memesApi={{ getStatistics } as unknown as MemesApi} />
  </MemoryRouter>)
  return { resolve, resolveLive, reject, rejectLive, getStatistics, ...view }
}

const value = (label: string) => screen.getByText(label).nextElementSibling?.textContent
const card = (label: string) => screen.getByText(label).parentElement as HTMLElement
const number = (n: number, options?: Intl.NumberFormatOptions) => new Intl.NumberFormat("ru-RU", options).format(n)

describe("StatisticsPage in Russian", () => {
  beforeEach(() => { localStorage.clear(); vi.useFakeTimers() })
  afterEach(() => { vi.useRealTimers() })

  it("shows every cell in Russian with Russian numbers", async () => {
    const { resolve, container } = setup()
    expect(screen.getByText("Загрузка…")).toBeInTheDocument()
    await act(async () => { resolve(makeStats(1, "2020-01-01T00:00:00Z")) })
    expect(screen.getByRole("heading", { name: "Статистика" })).toBeInTheDocument()
    expect(value("Всего мемов")).toBe(number(12345))
    expect(value("С тегами")).toBe("4 (0,0%)")
    expect(value("В среднем тегов на мем с тегами")).toBe("2,0")
    expect(screen.getByText(/Обновлено \d+ дн\. назад/)).toBeInTheDocument()
    expect(screen.getByRole("status")).toHaveTextContent("Обновление…")
    expectNoLatin(container)
  })

  it("keeps flashing the same cells and does not refetch on a language switch", async () => {
    const { resolve, resolveLive, getStatistics } = setup()
    await act(async () => { resolve(makeStats(1)) })
    await act(async () => { resolveLive(makeStats(3)) })
    expect(card("Помеченные").className).toContain("bg-amber-100")
    expect(card("Всего мемов").className).not.toContain("bg-amber-100")

    await act(async () => { vi.advanceTimersByTime(700) })
    chooseLanguage("English")
    expect(card("Flagged").className).toContain("bg-amber-100")
    expect(value("Total memes")).toBe("12,345")
    expect(getStatistics).toHaveBeenCalledTimes(2)

    await act(async () => { vi.advanceTimersByTime(900) })
    expect(card("Flagged").className).not.toContain("bg-amber-100")
  })

  it("replaces a raw error message with a fixed one", async () => {
    const { reject, rejectLive, container } = setup()
    await act(async () => { reject(new Error("snapshot boom")) })
    await act(async () => { rejectLive(new Error("live boom")) })
    expect(screen.getByText("Не удалось загрузить статистику.")).toBeInTheDocument()
    expect(screen.queryByText(/boom/)).not.toBeInTheDocument()
    expectNoLatin(container)
  })
})
