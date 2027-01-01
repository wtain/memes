import { act, render, screen } from "@testing-library/react"
import { StrictMode } from "react"
import { MemoryRouter, RouterProvider } from "react-router-dom"
import AppLayout from "../app/AppLayout"
import { expectNoLatin, renderRussian } from "../test/russian"
import AboutPage from "./AboutPage"

const BROWSING_EN = "Browsing is open to everyone."
const BROWSING_RU = "Смотреть мемы может каждый."

// The whole prod app of a signed-out visitor, opened at /about.
async function openAbout(guestAccess: boolean) {
  vi.stubEnv("VITE_STAGE", "prod")
  vi.stubEnv("VITE_BACKEND_API_URL", "")
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    const { pathname } = new URL(input, window.location.origin)
    const body = pathname === "/api/diagnostics/capabilities"
      ? {
          stage: "prod", environment: "it", role: "anonymous",
          features: { admin: false, concepts: guestAccess, contribute: false, managePeople: false, uploads: false, memeFromText: false },
          auth: { googleWebClientId: null, anonymousAccess: "closed", guestAccess },
        }
      : { user: null }
    return new Response(JSON.stringify(body), { status: 200 })
  }))
  window.history.pushState({}, "", "/about")
  vi.resetModules()
  const [{ router }, { AuthProvider }, { FeaturesProvider }] = await Promise.all([
    import("../app/router"), import("../auth/AuthProvider"), import("../features/FeaturesProvider"),
  ])
  render(
    <StrictMode>
      <FeaturesProvider><AuthProvider><RouterProvider router={router} /></AuthProvider></FeaturesProvider>
    </StrictMode>,
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
  window.history.pushState({}, "", "/")
})

// The first case loads the whole router.
describe("About page", { timeout: 30_000 }, () => {
  beforeEach(() => localStorage.clear())

  it("is reachable signed out with guest access", async () => {
    await openAbout(true)
    expect(await screen.findByText(BROWSING_EN)).toBeInTheDocument()
    expect(screen.getByRole("heading", { name: "About" })).toBeInTheDocument()
    expect(screen.getByText("A meme search: find a meme by its text or by what it shows.")).toBeInTheDocument()
    expect(screen.getByText("Search text is saved, without your name or address, and so is which memes were shown.")).toBeInTheDocument()
    expect(screen.getByText("Please do not type personal details into search.")).toBeInTheDocument()
    expect(screen.getByText("Accounts are by invitation only. For an account, your email and name are stored.")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Home" })).toHaveAttribute("href", "/")
    expect(window.location.pathname).toBe("/about")
  })

  it("is reachable signed out without guest access, and does not say browsing is open", async () => {
    await openAbout(false)
    // Nothing on the page changes when this answer arrives, so let the capabilities load first.
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledWith(expect.stringContaining("/capabilities"), expect.anything()))
    await act(() => new Promise<void>(done => setTimeout(done, 20)))
    expect(screen.getByRole("heading", { name: "About" })).toBeInTheDocument()
    expect(screen.getByText("Accounts are by invitation only. For an account, your email and name are stored.")).toBeInTheDocument()
    expect(screen.queryByText(BROWSING_EN)).not.toBeInTheDocument()
    expect(window.location.pathname).toBe("/about")
  })

  it.each([true, false])("is in Russian (guest access %s)", guestAccess => {
    const { container } = renderRussian(
      <MemoryRouter><AboutPage /></MemoryRouter>,
      {
        auth: { status: "anonymous", user: null },
        features: { auth: { googleWebClientId: null, anonymousAccess: "closed", guestAccess } },
      },
    )
    expect(screen.getByRole("heading", { name: "О сайте" })).toBeInTheDocument()
    expect(screen.getByText("Текст поиска сохраняется без вашего имени и адреса, как и то, какие мемы были показаны.")).toBeInTheDocument()
    expect(screen.queryByText(BROWSING_RU) !== null).toBe(guestAccess)
    expectNoLatin(container)
  })
})

describe("the About link in the header", () => {
  const app = () => <MemoryRouter><AppLayout /></MemoryRouter>

  it("is offered to a signed-out visitor, in Russian", () => {
    const { container } = renderRussian(app(), { auth: { status: "anonymous", user: null } })
    const link = screen.getByRole("link", { name: "О сайте" })
    expect(link).toHaveAttribute("href", "/about")
    // In the header: an endless list never lets a footer be reached.
    expect(screen.getByRole("navigation")).toContainElement(link)
    expect(screen.queryByRole("contentinfo")).not.toBeInTheDocument()
    expectNoLatin(container)
  })

  it("is not shown to a signed-in user", () => {
    renderRussian(app())
    expect(screen.queryByRole("link", { name: "О сайте" })).not.toBeInTheDocument()
  })

  it("is not shown on a dev build", () => {
    renderRussian(app(), { features: { stage: "dev" }, auth: { status: "anonymous", user: null } })
    expect(screen.queryByRole("link", { name: "О сайте" })).not.toBeInTheDocument()
  })
})
