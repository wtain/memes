import { act, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import ReplyPage from "./ReplyPage"
import { LanguageSwitch } from "../i18n/LanguageSwitch"
import { MessageSearchFailedError, MessageSearchValidationError } from "../api/errors"
import { TEST_TAXONOMY, makeProfile, makeResponse, makeResult } from "../reply/fixtures"
import { findAllCardImgs, getAllCardImgs } from "../test/cardQueries"
import { makeMockApi } from "../test/mockApi"
import { chooseLanguage } from "../test/chooseLanguage"
import { expectNoLatin, renderRussian } from "../test/russian"

beforeEach(() => {
  window.sessionStorage.clear()
  window.localStorage.clear()
})

// Ctrl and Enter are key names.
const KEYS = ["Ctrl", "Enter"]
const MESSAGE = "начальник перенёс встречу"

const result = (id: string) => makeResult(id, {
  clusterSize: 3,
  axisPath: false,
  explanation: {
    axes: [
      { axis: "situation", score: 0.7, weight: 0.4, contribution: 0.28, neutral: false, queryValues: ["Встреча"], matched: [] },
      { axis: "emotion", score: 0.9, weight: 0.6, contribution: 0.54, neutral: false, queryValues: ["annoyance"],
        matched: [{ queryKey: "annoyance", memeKey: "resignation", similarity: 0.8, memeConfidence: 0.9 }] },
      { axis: "lexical", score: 0.5, weight: 0.1, contribution: 0.05, neutral: false, queryValues: [], matched: [] },
      { axis: "tone", score: 0, weight: 0.1, contribution: 0, neutral: true, queryValues: [], matched: [] },
    ],
    situationText: "Сотрудник соглашается на поздную встречу.", useWhen: "Когда планы меняются в последний момент.",
  },
})

const response = (ids: string[], overrides: Parameters<typeof makeResponse>[0] = {}) => makeResponse({
  items: ids.map(result),
  facets: [{ name: "emotion", buckets: [{ value: "joy", count: 2 }] }],
  profile: makeProfile({ language: "ru", situation: "Начальник назначил позднюю встречу." }),
  ...overrides,
})

function renderPage(searchMemeFromText = vi.fn().mockResolvedValue(response(["1", "2"]))) {
  const api = makeMockApi({ searchMemeFromText, getTaxonomy: vi.fn().mockResolvedValue(TEST_TAXONOMY) })
  renderRussian(<MemoryRouter><LanguageSwitch /><ReplyPage memesApi={api} /></MemoryRouter>)
  return api
}

async function search(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText("Сообщение, на которое отвечаете"), MESSAGE)
  await user.click(screen.getByRole("button", { name: "Найти мем" }))
}

describe("ReplyPage in Russian", () => {
  it("shows the empty form in Russian", async () => {
    const api = renderPage()
    expect(screen.getByRole("heading", { name: "Подобрать мем к сообщению" })).toBeInTheDocument()
    await waitFor(() => expect(api.getTaxonomy).toHaveBeenCalled())
    await act(async () => {})
    expectNoLatin(document.body, KEYS)
  })

  it("shows the reading, results, filters, explanation and ratings in Russian", async () => {
    const user = userEvent.setup()
    const api = renderPage()
    await search(user)
    await findAllCardImgs()
    await screen.findByLabelText("Радость (2)")
    expect(screen.getByText("Найдено 2 мема")).toBeInTheDocument()
    expect(screen.getByRole("heading", { name: "Как я понял ваше сообщение" })).toBeInTheDocument()
    expect(screen.getByText("Язык: русский")).toBeInTheDocument()

    await user.click(screen.getAllByRole("button", { name: "Почему этот мем" })[0])
    expect(screen.getByText("Смирение (близко к вашему: Раздражение)")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "+ Добавить (эмоция)" }))
    expect(screen.getByRole("option", { name: "Гордость" })).toHaveAttribute("title", "Pride (definition)")
    // The definitions exist only in English.
    screen.getAllByRole("option").forEach((option) => option.removeAttribute("title"))
    expectNoLatin(document.body, KEYS)
    await user.keyboard("{Escape}")

    await user.click(within(screen.getAllByRole("group", { name: "Оцените результат" })[0]).getByRole("button", { name: "Подходит" }))
    expect(await screen.findByText("Сохранено: Подходит")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Удалить текст этого сообщения" }))
    expectNoLatin(document.body, KEYS)

    await user.click(screen.getByLabelText("Радость (2)"))
    expect(await screen.findByRole("button", { name: "Снять фильтр (эмоция): Радость" })).toBeInTheDocument()
    await waitFor(() => expect(api.searchMemeFromText).toHaveBeenCalledTimes(2))
    await act(async () => {})
    expectNoLatin(document.body, KEYS)
  })

  it.each([
    [1, false, "Найден 1 мем"], [5, false, "Найдено 5 мемов"], [21, false, "Найден 21 мем"],
    [2, true, "Показано 2 мема, есть ещё"], [11, true, "Показано 11 мемов, есть ещё"],
  ])("announces %i results (more: %s)", async (count, hasNext, text) => {
    const user = userEvent.setup()
    const ids = Array.from({ length: count }, (_, i) => String(i + 1))
    renderPage(vi.fn().mockResolvedValue(response(ids, { hasNext, nextCursor: hasNext ? "c" : undefined })))
    await search(user)
    expect(await screen.findByText(text)).toBeInTheDocument()
    await act(async () => {})
  })

  it("explains a degraded search and an empty list in Russian", async () => {
    const user = userEvent.setup()
    renderPage(vi.fn().mockResolvedValue(response([], { degraded: true, fallback: "timeout" })))
    await search(user)
    expect(await screen.findByText("Подходящих мемов нет")).toBeInTheDocument()
    expect(screen.getByText("Сообщение понято не полностью.")).toBeInTheDocument()
    await act(async () => {})
    expectNoLatin(document.body, KEYS)
  })

  it.each([
    [new MessageSearchValidationError(["bad"]), "Запрос отклонён. Проверьте сообщение и свои правки и попробуйте снова."],
    [new MessageSearchFailedError(500), "Во время поиска что-то пошло не так. Попробуйте ещё раз."],
  ])("shows a failed search in Russian (%s)", async (error, text) => {
    const user = userEvent.setup()
    renderPage(vi.fn().mockRejectedValue(error))
    await search(user)
    expect(await screen.findByRole("alert")).toHaveTextContent(text)
    await act(async () => {})
    expectNoLatin(document.body, KEYS)
  })

  it("keeps the message and results on a language switch, without searching again", async () => {
    const user = userEvent.setup()
    const api = renderPage()
    await search(user)
    await findAllCardImgs()
    await screen.findByLabelText("Радость (2)")
    const box = screen.getByLabelText("Сообщение, на которое отвечаете")

    chooseLanguage("English")

    expect(screen.getByLabelText("Message to reply to")).toBe(box)
    expect(box).toHaveValue(MESSAGE)
    expect(getAllCardImgs()).toHaveLength(2)
    expect(screen.getByText("2 memes found")).toBeInTheDocument()
    expect(screen.getByLabelText("Joy (2)")).toBeInTheDocument()
    expect(api.searchMemeFromText).toHaveBeenCalledTimes(1)
    expect(api.searchMemeFromText).toHaveBeenCalledWith({ text: MESSAGE, limit: 20 }, expect.anything())
    await act(async () => {})
  })
})
