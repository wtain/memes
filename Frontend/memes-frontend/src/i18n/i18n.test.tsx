import { StrictMode } from "react"
import { fireEvent, render, screen } from "@testing-library/react"
import { I18nProvider } from "./I18nProvider"
import { detectLanguage, LANGUAGE_STORAGE_KEY, type Lang } from "./language"
import { translate } from "./translate"
import { useI18n } from "./useI18n"

const DATE = new Date(2026, 0, 5, 12)

function Probe() {
  const { lang, setLang, t, formatNumber, formatDate } = useI18n()
  return (
    <>
      <p data-testid="lang">{lang}</p>
      <p data-testid="count">{t("reply.found", { count: 2 })}</p>
      <p data-testid="number">{formatNumber(1234.5)}</p>
      <p data-testid="percent">{formatNumber(0.5, { style: "percent" })}</p>
      <p data-testid="date">{formatDate(DATE)}</p>
      <p data-testid="month">{formatDate(DATE, { month: "long" })}</p>
      <p data-testid="invalid">{formatDate(new Date("nope"))}</p>
      <button onClick={() => setLang("ru")}>ru</button>
      <button onClick={() => setLang("en")}>en</button>
    </>
  )
}

const text = (id: string) => screen.getByTestId(id).textContent

const renderProbe = (initialLang?: Lang) =>
  render(
    <StrictMode>
      <I18nProvider initialLang={initialLang}>
        <Probe />
      </I18nProvider>
    </StrictMode>,
  )

const browserLanguages = (languages: string[]) =>
  vi.spyOn(navigator, "languages", "get").mockReturnValue(languages)

beforeEach(() => {
  localStorage.clear()
  document.documentElement.lang = "en"
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe("detectLanguage", () => {
  it.each<[string | null, string[], Lang]>([
    [null, ["RU-ru"], "ru"],
    [null, ["ru"], "ru"],
    [null, [], "en"],
    [null, ["en-US", "ru"], "en"],
    ["en", ["ru"], "en"],
    ["ru", ["en"], "ru"],
    ["de", ["ru"], "ru"],
    ["", ["en"], "en"],
  ])("saved %j, browser %j -> %s", (saved, browser, expected) => {
    expect(detectLanguage(saved, browser)).toBe(expected)
  })
})

describe("translate", () => {
  const COUNTS = [0, 1, 2, 5, 11, 14, 21, 22, 25]

  it("picks the Russian plural form", () => {
    expect(COUNTS.map(count => translate("ru", "reply.found", { count })).join(", ")).toBe(
      "Найдено 0 мемов, Найден 1 мем, Найдено 2 мема, Найдено 5 мемов, Найдено 11 мемов, Найдено 14 мемов, Найден 21 мем, Найдено 22 мема, Найдено 25 мемов",
    )
  })

  it("picks the English plural form", () => {
    expect([0, 1, 2, 21].map(count => translate("en", "reply.found", { count })).join(", ")).toBe(
      "0 memes found, 1 meme found, 2 memes found, 21 memes found",
    )
  })

  it("inserts a value literally", () => {
    expect(translate("en", "concepts.modalTitle", { name: "$& {count}", count: 7 })).toBe("Concept: $& {count}")
    expect(translate("ru", "concepts.modalTitle", { name: "$& {name}" })).toBe("Концепт: $& {name}")
  })

  it("leaves a placeholder without a value as written, including inherited names", () => {
    expect(translate("en", "concepts.modalTitle")).toBe("Concept: {name}")
    expect(translate("en", "concepts.modalTitle", {})).toBe("Concept: {name}")
    // Only the params' own properties count, not what they inherit.
    expect(translate("en", "concepts.modalTitle", Object.create({ name: "inherited" }))).toBe("Concept: {name}")
  })
})

describe("I18nProvider and useI18n", () => {
  it("is English without a provider, whatever the browser and storage say", () => {
    browserLanguages(["ru"])
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "ru")
    render(<Probe />)
    expect(text("lang")).toBe("en")
    expect(text("count")).toBe("2 memes found")
  })

  it("follows the browser on the first visit and does not save it", () => {
    browserLanguages(["ru-RU"])
    const setItem = vi.spyOn(Storage.prototype, "setItem")
    renderProbe()
    expect(text("lang")).toBe("ru")
    expect(document.documentElement.lang).toBe("ru")
    expect(setItem).not.toHaveBeenCalled()
  })

  it("prefers the saved choice over the browser", () => {
    browserLanguages(["en-US"])
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "ru")
    renderProbe()
    expect(text("lang")).toBe("ru")
  })

  it("takes initialLang over both, without saving it", () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "en")
    renderProbe("ru")
    expect(text("lang")).toBe("ru")
    expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe("en")
  })

  it("setLang re-renders, saves the choice and updates <html lang>", () => {
    browserLanguages(["en-US"])
    renderProbe()
    const node = screen.getByTestId("count")

    fireEvent.click(screen.getByRole("button", { name: "ru" }))
    expect(text("count")).toBe("Найдено 2 мема")
    expect(screen.getByTestId("count")).toBe(node)
    expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe("ru")
    expect(document.documentElement.lang).toBe("ru")

    fireEvent.click(screen.getByRole("button", { name: "en" }))
    expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe("en")
    expect(document.documentElement.lang).toBe("en")
  })

  it("renders and switches when localStorage throws", () => {
    browserLanguages(["en-US"])
    const blocked = () => { throw new Error("blocked") }
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(blocked)
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(blocked)
    renderProbe()
    expect(text("lang")).toBe("en")

    fireEvent.click(screen.getByRole("button", { name: "ru" }))
    expect(text("lang")).toBe("ru")
    expect(document.documentElement.lang).toBe("ru")
  })

  it("formats numbers and dates in the chosen language", () => {
    renderProbe("en")
    expect(text("number")).toBe("1,234.5")
    expect(text("percent")).toBe("50%")
    expect(text("date")).toBe("1/5/2026")
    expect(text("month")).toBe("January")
    expect(text("invalid")).toBe("Invalid Date")

    fireEvent.click(screen.getByRole("button", { name: "ru" }))
    // ru-RU separates thousands with a no-break space.
    expect(text("number")).toBe("1\u00a0234,5")
    expect(text("date")).toBe("05.01.2026")
    expect(text("month")).toBe("январь")
  })
})
