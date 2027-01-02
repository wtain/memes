import { fireEvent, render, screen, within } from "@testing-library/react"
import { StrictMode } from "react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { AuthContext, type AuthValue } from "../auth/useAuth"
import { FeaturesContext, type FeaturesValue } from "../features/useFeature"
import { I18nProvider } from "../i18n/I18nProvider"
import { chooseLanguage } from "../test/chooseLanguage"
import { expectNoLatin, renderRussian } from "../test/russian"
import { stubViewport } from "../test/viewport"
import AppLayout from "./AppLayout"

let resize: (narrow: boolean) => void
let exploreMounts = 0

beforeEach(() => {
  exploreMounts = 0
  localStorage.clear()
  vi.spyOn(navigator, "languages", "get").mockReturnValue(["en-US"])
  resize = stubViewport(true)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function Explore() {
  exploreMounts++
  return <div>explore-content</div>
}

const app = (path = "/explore") => (
  <MemoryRouter initialEntries={[path]}>
    <Routes>
      <Route element={<AppLayout />}>
        <Route path="/" element={<div>home-content</div>} />
        <Route path="/explore" element={<Explore />} />
        <Route path="/untagged" element={<div>untagged-content</div>} />
      </Route>
    </Routes>
  </MemoryRouter>
)

/** A dev build: every page, no account. */
const renderDev = (path?: string) => render(<I18nProvider>{app(path)}</I18nProvider>)

function renderProd({ features, auth }: { features?: Partial<FeaturesValue>; auth?: Partial<AuthValue> } = {}) {
  const featuresValue: FeaturesValue = {
    stage: "prod", capabilities: null, role: "admin",
    auth: { googleWebClientId: null, anonymousAccess: "closed", guestAccess: true },
    status: "ready", reload: () => undefined, ...features,
  }
  const authValue: AuthValue = {
    status: "signedIn", user: { displayName: "Ada Lovelace", role: "admin" },
    signIn: () => undefined, signOut: async () => undefined, refresh: async () => undefined, ...auth,
  }
  return render(
    <StrictMode>
      <I18nProvider>
        <FeaturesContext.Provider value={featuresValue}>
          <AuthContext.Provider value={authValue}>{app()}</AuthContext.Provider>
        </FeaturesContext.Provider>
      </I18nProvider>
    </StrictMode>,
  )
}

const GUEST = { features: { role: "anonymous" as const }, auth: { status: "anonymous" as const, user: null } }

const nav = () => screen.getByRole("navigation", { name: "Main" })
const menuButton = () => screen.getByRole("button", { name: "Menu" })
const openMenu = () => fireEvent.click(menuButton())
const linksIn = (group: string) => within(screen.getByRole("list", { name: group })).getAllByRole("link").map(a => a.textContent)

describe("header on a narrow screen", () => {
  it("shows only Home and a closed menu button", () => {
    renderDev()
    expect(within(nav()).getAllByRole("button").map(b => b.getAttribute("aria-label"))).toEqual(["Menu"])
    expect(within(nav()).getAllByRole("link").map(a => a.textContent)).toEqual(["Home"])
    expect(menuButton()).toHaveAttribute("aria-expanded", "false")
    expect(screen.queryByRole("group", { name: "Language" })).not.toBeInTheDocument()
  })

  it("lists every group under its heading", () => {
    renderDev()
    openMenu()
    expect(menuButton()).toHaveAttribute("aria-expanded", "true")
    expect(linksIn("Find")).toEqual(["Search", "Reply", "Recommendations", "Explore", "Trends", "Trending memes"])
    expect(linksIn("Library")).toEqual(["Upload", "Concepts", "Statistics"])
    expect(linksIn("Cleanup")).toEqual(["Untagged", "No OCR", "Flagged", "Duplicates", "Ingestion"])
  })

  it("lists in each group what the wide header's menu of that group lists", () => {
    resize(false)
    renderDev()
    const wide = ["Find", "Library", "Cleanup", "Admin"].map(group => {
      fireEvent.click(screen.getByRole("button", { name: new RegExp(`^${group}`) }))
      const entries = within(screen.getByRole("menu", { name: group })).getAllByRole("menuitem").map(a => a.textContent)
      return [group, entries] as const
    })
    resize(true)
    openMenu()
    for (const [group, entries] of wide) expect(linksIn(group)).toEqual(entries)
  })

  it("lists only what the role may open on prod", () => {
    renderProd({ features: { capabilities: { managePeople: false, concepts: true } as FeaturesValue["capabilities"] } })
    openMenu()
    expect(linksIn("Library")).toEqual(["Concepts"])
    expect(screen.queryByRole("list", { name: "Cleanup" })).not.toBeInTheDocument()
    expect(screen.queryByRole("list", { name: "Admin" })).not.toBeInTheDocument()
  })

  it("marks the current page", () => {
    renderDev()
    openMenu()
    expect(screen.getByRole("link", { name: "Explore" })).toHaveAttribute("aria-current", "page")
    expect(screen.getByRole("link", { name: "Search" })).not.toHaveAttribute("aria-current")
  })

  it("closes on the button, on Escape and on an outside click", () => {
    renderDev()
    openMenu()
    openMenu()
    expect(menuButton()).toHaveAttribute("aria-expanded", "false")

    openMenu()
    screen.getByRole("link", { name: "Search" }).focus()
    fireEvent.keyDown(document, { key: "Escape" })
    expect(menuButton()).toHaveAttribute("aria-expanded", "false")
    expect(menuButton()).toHaveFocus()

    openMenu()
    fireEvent.mouseDown(screen.getByText("explore-content"))
    expect(menuButton()).toHaveAttribute("aria-expanded", "false")
  })

  it("closes after choosing a page and after Home", () => {
    renderDev()
    openMenu()
    fireEvent.click(screen.getByRole("link", { name: "Untagged" }))
    expect(screen.getByText("untagged-content")).toBeInTheDocument()
    expect(menuButton()).toHaveAttribute("aria-expanded", "false")

    openMenu()
    fireEvent.click(screen.getByRole("link", { name: "Home" }))
    expect(screen.getByText("home-content")).toBeInTheDocument()
    expect(menuButton()).toHaveAttribute("aria-expanded", "false")
  })

  it("remounts a list page chosen while already on it", () => {
    renderDev()
    openMenu()
    fireEvent.click(screen.getByRole("link", { name: "Explore" }))
    expect(exploreMounts).toBe(2)
    expect(menuButton()).toHaveAttribute("aria-expanded", "false")
  })

  it("holds the language switch and stays open when it is used", () => {
    renderDev()
    openMenu()
    fireEvent.mouseDown(screen.getByRole("button", { name: "English" }))
    chooseLanguage("Русский")
    expect(screen.getByRole("button", { name: "Меню" })).toHaveAttribute("aria-expanded", "true")
    expect(screen.getByRole("list", { name: "Найти" })).toBeInTheDocument()
  })

  it("closes only the language menu on Escape", () => {
    renderDev()
    openMenu()
    const flag = screen.getByRole("button", { name: "English" })
    fireEvent.click(flag)

    fireEvent.keyDown(document.body, { key: "Escape" })

    expect(screen.queryByRole("menu", { name: "Language" })).not.toBeInTheDocument()
    expect(flag).toHaveFocus()
    expect(menuButton()).toHaveAttribute("aria-expanded", "true")
  })

  it("keeps Sign in in the header for a guest and puts About in the menu", () => {
    renderProd(GUEST)
    expect(within(nav()).getByRole("link", { name: "Sign in" })).toBeInTheDocument()
    expect(screen.queryByRole("link", { name: "About" })).not.toBeInTheDocument()
    openMenu()
    expect(screen.getByRole("link", { name: "About" })).toHaveAttribute("href", "/about")
  })

  it("shows a signed-in user as an initial that opens name, role and Sign out", () => {
    renderProd()
    const account = screen.getByRole("button", { name: "Ada Lovelace" })
    expect(account).toHaveTextContent(/^A$/)
    fireEvent.click(account)
    const menu = screen.getByRole("menu", { name: "Account" })
    expect(menu).toHaveTextContent("Ada Lovelace")
    expect(menu).toHaveTextContent("Admin")
    expect(within(menu).getByRole("menuitem", { name: "Sign out" })).toBeInTheDocument()
  })

  it("goes back to the group buttons when the screen gets wide, and closes the menu", () => {
    renderProd()
    openMenu()
    resize(false)
    expect(screen.queryByRole("button", { name: "Menu" })).not.toBeInTheDocument()
    expect(screen.getByRole("button", { name: /^Find/ })).toHaveAttribute("aria-expanded", "false")
    expect(screen.getByRole("group", { name: "Language" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: /Ada Lovelace/ })).toHaveTextContent("Admin")
    resize(true)
    expect(menuButton()).toHaveAttribute("aria-expanded", "false")
  })

  it("is all Russian for an ordinary user with the menu open", () => {
    const { container } = renderRussian(app("/"))
    fireEvent.click(screen.getByRole("button", { name: "Меню" }))
    expectNoLatin(container, ["home", "content"])
    fireEvent.click(screen.getByRole("button", { name: "Мария" }))
    expectNoLatin(container, ["home", "content"])
  })
})
