import { StrictMode, useState, type ReactElement } from "react"
import { fireEvent, render, screen, within } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import AppLayout from "../app/AppLayout"
import type { AuthValue } from "../auth/useAuth"
import type { FeaturesValue } from "../features/useFeature"
import { chooseLanguage } from "../test/chooseLanguage"
import { expectNoLatin, renderRussian } from "../test/russian"
import { I18nProvider } from "./I18nProvider"
import { LANGUAGE_STORAGE_KEY } from "./language"

beforeEach(() => {
  localStorage.clear()
  vi.spyOn(navigator, "languages", "get").mockReturnValue(["en-US"])
})

afterEach(() => {
  vi.restoreAllMocks()
})

/** Holds typed text: it is lost if the page remounts. */
function Page() {
  const [text, setText] = useState("")
  return <input aria-label="draft" value={text} onChange={e => setText(e.target.value)} />
}

const app = (): ReactElement => (
  <MemoryRouter initialEntries={["/"]}>
    <Routes>
      <Route element={<AppLayout />}>
        <Route path="/" element={<Page />} />
        <Route path="/search" element={<Page />} />
      </Route>
    </Routes>
  </MemoryRouter>
)

const renderApp = () => render(<StrictMode><I18nProvider>{app()}</I18nProvider></StrictMode>)

const button = (name: string) => screen.getByRole("button", { name })

const open = (group: string) => fireEvent.click(screen.getByRole("button", { name: new RegExp(`^${group}`) }))

const entries = (group: string) =>
  within(screen.getByRole("menu", { name: group })).getAllByRole("menuitem").map(a => a.textContent)

const flag = (name: "English" | "Русский") => button(name)

const languageMenu = () => screen.queryByRole("menu", { name: /^(Language|Язык)$/ })

const item = (name: string) => screen.getByRole("menuitemradio", { name })

describe("language switch", () => {
  it("shows one flag for the current language, with its name as text and tooltip", () => {
    renderApp()
    expect(flag("English")).toHaveTextContent("🇬🇧")
    expect(flag("English")).toHaveAttribute("title", "English")
    expect(flag("English")).toHaveAttribute("aria-haspopup", "menu")
    expect(flag("English")).toHaveAttribute("aria-expanded", "false")
    expect(screen.getByText("🇬🇧")).toHaveAttribute("aria-hidden", "true")
    expect(languageMenu()).not.toBeInTheDocument()
  })

  it("lists both languages with their flags and marks the current one", () => {
    renderApp()
    fireEvent.click(flag("English"))
    expect(flag("English")).toHaveAttribute("aria-expanded", "true")
    expect(item("English")).toHaveTextContent("🇬🇧English")
    expect(item("English")).toHaveAttribute("aria-checked", "true")
    expect(item("Русский")).toHaveTextContent("🇷🇺Русский")
    expect(item("Русский")).toHaveAttribute("aria-checked", "false")
    // Each name is read in its own language, whatever the page's is.
    expect(within(item("Русский")).getByText("Русский")).toHaveAttribute("lang", "ru")
  })

  it("switches the header in place and saves the choice", () => {
    renderApp()
    const draft = screen.getByRole("textbox")
    fireEvent.change(draft, { target: { value: "typed" } })

    chooseLanguage("Русский")

    expect(screen.getByRole("link", { name: "Главная" })).toBeInTheDocument()
    expect(screen.getByRole("group", { name: "Язык" })).toBeInTheDocument()
    expect(flag("Русский")).toHaveTextContent("🇷🇺")
    expect(flag("Русский")).toHaveFocus()
    expect(languageMenu()).not.toBeInTheDocument()
    expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe("ru")
    expect(screen.getByRole("textbox")).toBe(draft)
    expect(draft).toHaveValue("typed")
  })

  it("stays Russian on a fresh render", () => {
    const first = renderApp()
    chooseLanguage("Русский")
    first.unmount()

    renderApp()
    expect(screen.getByRole("link", { name: "Главная" })).toBeInTheDocument()
    expect(flag("Русский")).toBeInTheDocument()
  })

  it("closes on the flag, on Escape and on an outside click", () => {
    renderApp()
    fireEvent.click(flag("English"))
    fireEvent.click(flag("English"))
    expect(languageMenu()).not.toBeInTheDocument()

    fireEvent.click(flag("English"))
    item("Русский").focus()
    fireEvent.keyDown(item("Русский"), { key: "Escape" })
    expect(languageMenu()).not.toBeInTheDocument()
    expect(flag("English")).toHaveFocus()

    fireEvent.click(flag("English"))
    fireEvent.mouseDown(screen.getByRole("textbox"))
    expect(languageMenu()).not.toBeInTheDocument()
  })

  it("closes on navigation", () => {
    renderApp()
    open("Find")
    fireEvent.click(flag("English"))
    fireEvent.click(screen.getByRole("menuitem", { name: "Search" }))
    expect(languageMenu()).not.toBeInTheDocument()
  })

  it("keeps an open header menu open and translates it", () => {
    renderApp()
    open("Find")
    fireEvent.mouseDown(flag("English"))
    chooseLanguage("Русский")
    expect(screen.getByRole("menu", { name: "Найти" })).toBeInTheDocument()
  })

  it("is at the right end of the header on a dev build, which has no account menu", () => {
    renderApp()
    const nav = screen.getByRole("navigation", { name: "Main" })
    expect(nav.lastElementChild).toContainElement(screen.getByRole("group", { name: "Language" }))
  })

  it("is left of the account menu", () => {
    renderRussian(app())
    const language = screen.getByRole("group", { name: "Язык" })
    const account = screen.getByRole("button", { name: /Мария/ })
    expect(language.compareDocumentPosition(account) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })
})

describe("Russian header", () => {
  it("has no English text for an ordinary user, with every menu open", () => {
    const { container } = renderRussian(app())
    expectNoLatin(container, ["draft"])
    for (const group of ["Найти", "Библиотека"]) {
      open(group)
      expectNoLatin(container, ["draft"])
    }
    fireEvent.click(screen.getByRole("button", { name: /Мария/ }))
    expect(screen.getByRole("menu", { name: "Аккаунт" })).toBeInTheDocument()
    expect(screen.getByRole("menuitem", { name: "Выйти" })).toBeInTheDocument()
    expectNoLatin(container, ["draft"])
  })

  it("translates the user entries and keeps the contributor and admin ones English", () => {
    renderRussian(app(), { features: { stage: "dev" } })
    open("Найти")
    expect(entries("Найти")).toEqual(
      ["Поиск", "Ответ мемом", "Рекомендации", "Обзор", "Тренды", "Популярные мемы"])
    open("Библиотека")
    expect(entries("Библиотека")).toEqual(["Upload", "Концепты", "Статистика"])
    open("Cleanup")
    expect(entries("Cleanup")).toEqual(["Untagged", "No OCR", "Flagged", "Duplicates", "Ingestion"])
    open("Admin")
    expect(entries("Admin")).toEqual(
      ["Batches", "Profiles", "Recut", "Comics", "Concept looks", "Discovery", "People", "Hidden", "Contributions"])
  })

  it("keeps My suggestions English", () => {
    renderRussian(app(), { features: { capabilities: { contribute: true } as FeaturesValue["capabilities"] } })
    open("Библиотека")
    expect(screen.getByRole("menuitem", { name: "My suggestions" })).toBeInTheDocument()
  })

  it.each([
    ["anonymous", "Гость"], ["user", "Пользователь"], ["contributor", "Участник"], ["admin", "Администратор"],
  ] as const)("names the %s role", (role, label) => {
    const auth: Partial<AuthValue> = { user: { displayName: "Мария", role } }
    renderRussian(app(), { auth })
    expect(screen.getByRole("button", { name: /Мария/ })).toHaveTextContent(label)
  })

  it("offers sign in to an anonymous visitor", () => {
    const { container } = renderRussian(app(), {
      features: { auth: { googleWebClientId: null, anonymousAccess: "closed", guestAccess: true } },
      auth: { status: "anonymous", user: null },
    })
    expect(screen.getByRole("link", { name: "Войти" })).toBeInTheDocument()
    expectNoLatin(container, ["draft"])
  })
})

