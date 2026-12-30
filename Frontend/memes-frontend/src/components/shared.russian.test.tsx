import { fireEvent, render, screen } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it, vi } from "vitest"
import type { MemesApi } from "../api/MemesApi"
import { I18nProvider } from "../i18n/I18nProvider"
import { makeMockApi } from "../test/mockApi"
import { expectNoLatin, renderRussian } from "../test/russian"
import type { Meme } from "../types/generated/all"
import { ToastProvider } from "../ui"
import FacetSidebar from "./FacetSidebar"
import MemeCard from "./MemeCard"
import { MemeDetailsModal } from "./MemeDetailsModal"
import { MemesList } from "./MemesList"
import NotFoundButton from "./NotFoundButton"

const meme: Meme = {
  id: "мем-1",
  imageUrl: "/images/1",
  originalFileName: "котик",
  text: ["Привет, мир"],
  tags: ["смех", "кот", "пёс", "ёж"].map(name => ({ name, category: "тема", source: "распознавание", score: 0.9 })),
  flagged: true,
  clusterId: 7,
}

const api = (overrides: Partial<MemesApi> = {}) =>
  makeMockApi({ getImageUrl: vi.fn().mockReturnValue("http://example.com/1.jpg"), ...overrides })

const page = (ui: React.ReactElement) => (
  <ToastProvider><MemoryRouter>{ui}</MemoryRouter></ToastProvider>
)

afterEach(() => {
  delete (document as unknown as Record<string, unknown>).execCommand
})

describe("shared components in Russian", () => {
  it("card, its OCR overlay and cluster line", async () => {
    const { container } = renderRussian(page(<MemeCard meme={meme} memesApi={api()} comicsAction />))
    expect(screen.getByRole("img", { name: "Мем" })).toBeInTheDocument()
    expect(screen.getByText("Кластер 7")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "OCR" }))
    expect(screen.getByText("(нажмите, чтобы закрыть)")).toBeInTheDocument()
    expectNoLatin(container)
    expect(screen.queryByRole("button", { name: "Flag" })).not.toBeInTheDocument()
  })

  it.each([
    [true, "Ссылка скопирована"],
    [false, "Не удалось скопировать. Скачайте файл или скопируйте ссылку из адресной строки."],
  ])("copy-link toast when copying succeeds: %s", async (copies, message) => {
    ;(document as unknown as Record<string, unknown>).execCommand = vi.fn(() => copies)
    renderRussian(page(<MemeCard meme={meme} memesApi={api()} />))
    fireEvent.click(screen.getByRole("button", { name: "Копировать ссылку" }))
    expect(await screen.findByText(message)).toBeInTheDocument()
    expectNoLatin(document.body)
  })

  it("details pop-up with tags, figures and similar memes", async () => {
    const memesApi = api({
      getDescriptions: vi.fn().mockResolvedValue([{ promptKey: "general_description", text: "Кот сидит" }]),
      getTopConceptsForImage: vi.fn().mockResolvedValue([{ id: 3, name: "коты" }]),
      similarMemes: vi.fn().mockResolvedValue({
        items: [{ ...meme, id: "мем-2", cosineDistance: 0.25 }], facets: [], hasNext: false,
      }),
      getMemePopularity: vi.fn().mockResolvedValue({
        popularity: 4, status: "flagged",
        breakdown: [{ source: "own", count: 1 }, { source: "adjustment", count: 3 }],
      }),
      getMemeSaves: vi.fn().mockResolvedValue({ imageId: "x", count: 2, lastSavedAt: "2026-12-20T12:00:00Z" }),
      getMemeImpressions: vi.fn().mockResolvedValue({
        imageId: "x", count: 9, countWindow: 5, windowDays: 21, lastShownAt: "2026-12-21T12:00:00Z",
      }),
    })
    renderRussian(page(
      <MemeDetailsModal meme={meme} memesApi={memesApi} onClose={() => undefined} neighbors={{ onNext: () => undefined }} />,
    ))
    fireEvent.click(screen.getByRole("tab", { name: "Похожие" }))
    fireEvent.click(screen.getByRole("tab", { name: "Статистика" }))
    expect(await screen.findByText("Ручная корректировка: +3")).toBeInTheDocument()
    expect(await screen.findByText("последнее сохранение 20.12.2026")).toBeInTheDocument()
    expect(await screen.findByText("последний показ 21.12.2026")).toBeInTheDocument()
    expect(screen.getByTestId("impression-window").textContent).toBe("(5 за последний 21 день)")
    expect(screen.getByTestId("popularity-status").textContent).toBe("помечен")
    expect(await screen.findByText("0,25")).toBeInTheDocument()
    expect(await screen.findByText("коты")).toBeInTheDocument()
    expect(await screen.findByText("Кот сидит")).toBeInTheDocument()
    expect(screen.getByText("Общее описание:")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("tab", { name: "Инфо" }))
    fireEvent.click(screen.getAllByRole("button", { name: "+1 ещё" })[0])
    expect(screen.getByRole("button", { name: "свернуть" })).toBeInTheDocument()
    expectNoLatin(document.body)
  })

  it("shows an unknown prompt key humanized, also one named like a prototype member", async () => {
    const memesApi = api({
      getDescriptions: vi.fn().mockResolvedValue(["constructor", "другой_ключ"].map(promptKey => ({ promptKey, text: "Кот" }))),
    })
    renderRussian(page(<MemeDetailsModal meme={meme} memesApi={memesApi} onClose={() => undefined} />))
    expect(await screen.findByText("Constructor:")).toBeInTheDocument()
    expect(screen.getByText("Другой ключ:")).toBeInTheDocument()
  })

  it("details pop-up with nothing to show", async () => {
    renderRussian(page(
      <MemeDetailsModal meme={{ ...meme, text: [], tags: [] }} memesApi={api()} onClose={() => undefined} />,
    ))
    fireEvent.click(screen.getByRole("tab", { name: "Статистика" }))
    fireEvent.click(screen.getByRole("tab", { name: "Похожие" }))
    expect(await screen.findByText("Описания пока нет")).toBeInTheDocument()
    expect(await screen.findByText("Похожих картинок не найдено")).toBeInTheDocument()
    fireEvent.click(screen.getByText("По смыслу"))
    expect(await screen.findByText("Для этой картинки пока нет сходства по смыслу")).toBeInTheDocument()
    expect(await screen.findByText("Сохранения")).toBeInTheDocument()
    expectNoLatin(document.body)
  })

  it.each([
    [undefined, "Здесь пока пусто"],
    ["кот", "Подходящих мемов нет"],
  ])("empty list with filter %s", async (filter, title) => {
    const { container } = renderRussian(page(<MemesList memesApi={api()} filter={filter} />))
    expect(await screen.findByText(title)).toBeInTheDocument()
    expectNoLatin(container)
  })

  it("list that failed to load", async () => {
    const memesApi = api({ searchMemes: vi.fn().mockRejectedValue(new Error("нет связи")) })
    const { container } = renderRussian(page(<MemesList memesApi={memesApi} />))
    expect(await screen.findByText("Не удалось загрузить мемы")).toBeInTheDocument()
    expectNoLatin(container)
  })

  // Without StrictMode: its second effect run clears `loading` while the first fetch is still pending
  // (useWindowedPagination), so renderRussian never shows this state.
  it("list that is loading", async () => {
    const memesApi = api({ searchMemes: vi.fn(() => new Promise<never>(() => undefined)) })
    const { container } = render(<I18nProvider initialLang="ru">{page(<MemesList memesApi={memesApi} />)}</I18nProvider>)
    expect(await screen.findByText("Загрузка...")).toBeInTheDocument()
    expectNoLatin(container)
  })

  it("filters: drawer and dropdown", async () => {
    const { container } = renderRussian(
      <FacetSidebar
        facets={[{ name: "тема", buckets: [{ value: "коты", count: 2 }] }]}
        selected={{ тема: ["коты"] }}
        onFilterChange={() => undefined}
        onClear={() => undefined}
      />,
    )
    fireEvent.click(screen.getByRole("button", { name: /Фильтры/ }))
    fireEvent.click(screen.getAllByText("тема")[0].nextElementSibling!)
    expect(await screen.findByRole("checkbox")).toBeInTheDocument()
    expect(screen.getByPlaceholderText("Фильтр...")).toBeInTheDocument()
    fireEvent.change(screen.getByPlaceholderText("Фильтр..."), { target: { value: "щщщ" } })
    expect(await screen.findByText("Ничего не найдено")).toBeInTheDocument()
    expectNoLatin(container)
  })

  it.each([
    [() => Promise.resolve(), "Записали"],
    [() => Promise.reject(new Error("x")), "Не удалось отправить, попробуйте ещё раз"],
  ])("not-found button", async (report, outcome) => {
    const memesApi = api({ reportNotFound: vi.fn(report) })
    const { container } = renderRussian(<NotFoundButton memesApi={memesApi} searchId="1" />)
    fireEvent.click(screen.getByRole("button", { name: "Нужного здесь нет" }))
    expect(await screen.findByText(outcome)).toBeInTheDocument()
    expectNoLatin(container)
  })
})
