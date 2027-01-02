import { render, screen, within, fireEvent, waitFor } from "@testing-library/react"
import { StrictMode } from "react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import AppLayout from "../app/AppLayout"
import type { CapabilitiesAuth, CapabilitiesFeatures } from "../types/generated/all"
import { fetchCapabilities, type CapabilitiesSnapshot, type Role } from "./capabilities"
import { FeaturesProvider } from "./FeaturesProvider"
import { useContext } from "react"
import { FeaturesContext } from "./useFeature"
import type { Stage } from "./visibility"

const ALL_ON: CapabilitiesFeatures = {
  memeFromText: true, concepts: true, trends: true, comics: true, ratings: true,
  statistics: true, uploads: true, history: true, admin: true, contribute: true, managePeople: true,
}

const PATHS = [
  "/untagged", "/no-ocr", "/flagged", "/duplicates", "/ingestion", "/statistics", "/trends",
  "/trends/date/2026-01-01", "/trends/history/PERSON/x", "/reply", "/admin", "/admin/profiles",
  "/admin/recut", "/admin/discovery", "/admin/comics", "/admin/comics/candidates", "/admin/comics/c1",
]

const AUTH: CapabilitiesAuth = { googleWebClientId: null, anonymousAccess: "browse" }
const snap = (features: CapabilitiesFeatures, role: Role = "admin"): CapabilitiesSnapshot => ({ features, role, auth: AUTH })

function renderApp(path: string, stage: Stage, load?: () => Promise<CapabilitiesSnapshot | null>) {
  return render(
    <StrictMode>
      <FeaturesProvider stage={stage} loadCapabilities={load}>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route element={<AppLayout />}>
              <Route path="/" element={<div>home-content</div>} />
              <Route path="/explore" element={<div>explore-content</div>} />
              <Route path="/concepts" element={<div>concepts-content</div>} />
              <Route path="/search" element={<div>search-content</div>} />
              <Route path="/upload" element={<div>upload-content</div>} />
              {[...PATHS, "/trends/date/:date", "/trends/history/:label/:name", "/admin/comics/:id"].map(p => (
                <Route key={p} path={p} element={<div>page-{p}</div>} />
              ))}
            </Route>
          </Routes>
        </MemoryRouter>
      </FeaturesProvider>
    </StrictMode>,
  )
}

function groupButtons() {
  const buttons = within(screen.getByRole("navigation", { name: "Main" })).getAllByRole("button")
  // The nav also holds the language switch, which opens a menu of its own.
  return buttons.filter(b => b.getAttribute("aria-haspopup") === "menu" && b.closest('[role="group"]') === null).map(b => b.textContent?.replace("▾", "").trim())
}

function open(group: string) {
  fireEvent.click(screen.getByRole("button", { name: new RegExp(`^${group}`) }))
}

/** The items of a menu group, opening it first when it is closed (safe to call again inside waitFor). */
function menuItems(group: string): string[] {
  if (screen.queryByRole("menu", { name: group }) === null) open(group)
  return within(screen.getByRole("menu", { name: group })).getAllByRole("menuitem").map(i => i.textContent ?? "")
}

describe("menu on a prod build", () => {
  it("drops the Cleanup and Admin groups and the hidden entries of Find and Library", async () => {
    renderApp("/explore", "prod", () => Promise.resolve(null))
    expect(groupButtons()).toEqual(["Find", "Library"])

    open("Find")
    const find = within(screen.getByRole("menu", { name: "Find" })).getAllByRole("menuitem").map(i => i.textContent)
    expect(find).toEqual(["Search", "Recommendations", "Explore", "Trending memes"])
    // Trends is gone; the separator still divides Explore from Trending memes
    expect(within(screen.getByRole("menu", { name: "Find" })).queryAllByRole("separator")).toHaveLength(1)

    open("Library")
    const library = within(screen.getByRole("menu", { name: "Library" })).getAllByRole("menuitem").map(i => i.textContent)
    expect(library).toEqual(["Concepts"])
  })

  it("lets a capability take Concepts away, and the Library group with it", async () => {
    renderApp("/explore", "prod", () => Promise.resolve(snap({ ...ALL_ON, concepts: false, contribute: false, managePeople: false, uploads: false })))
    await waitFor(() => expect(groupButtons()).toEqual(["Find"]))
  })

  it("shows Upload on prod to a caller whose uploads flag is on (a contributor), and not to one without it", async () => {
    renderApp("/explore", "prod", () => Promise.resolve(snap({ ...ALL_ON, uploads: true }, "contributor")))
    await waitFor(() => expect(menuItems("Library")).toEqual(["Upload", "Concepts", "My suggestions"]))
  })

  it("hides Upload on prod when the uploads flag is off", async () => {
    // contribute stays on, so "My suggestions" appearing proves the capabilities were applied
    renderApp("/explore", "prod", () => Promise.resolve(snap({ ...ALL_ON, uploads: false }, "user")))
    await waitFor(() => expect(menuItems("Library")).toEqual(["Concepts", "My suggestions"]))
  })

  it("keeps the build menu when the capabilities call fails", async () => {
    const load = vi.fn().mockRejectedValue(new Error("down"))
    renderApp("/explore", "prod", load)
    await waitFor(() => expect(load).toHaveBeenCalled())
    expect(groupButtons()).toEqual(["Find", "Library"])
  })

  it("reads the capabilities once per mount of the provider's lifetime (StrictMode double effect is aborted, not stacked)", async () => {
    const load = vi.fn().mockResolvedValue(null)
    renderApp("/explore", "prod", load)
    await waitFor(() => expect(load).toHaveBeenCalled())
    // StrictMode runs the effect twice on mount; the first run is aborted by its cleanup.
    expect(load.mock.calls.length).toBeLessThanOrEqual(2)
  })
})

describe("menu on a dev build", () => {
  it("shows every group and never asks the backend for capabilities", () => {
    const load = vi.fn().mockResolvedValue(snap({ ...ALL_ON, admin: false, concepts: false }))
    renderApp("/explore", "dev", load)
    expect(groupButtons()).toEqual(["Find", "Library", "Cleanup", "Admin"])
    expect(load).not.toHaveBeenCalled()
  })

  it("keeps hidden-on-prod routes reachable", () => {
    renderApp("/admin/profiles", "dev")
    expect(screen.getByText("page-/admin/profiles")).toBeInTheDocument()
  })
})

describe("route redirects", () => {
  it.each(PATHS)("%s redirects to / on a prod build", async path => {
    renderApp(path, "prod", () => Promise.resolve(snap(ALL_ON)))
    await waitFor(() => expect(screen.getByText("home-content")).toBeInTheDocument())
    expect(screen.queryByText(`page-${path}`)).not.toBeInTheDocument()
  })

  it("renders nothing of the page while the capabilities load, and nothing when they failed", async () => {
    renderApp("/search", "prod", () => Promise.resolve(null))
    expect(screen.queryByText("search-content")).not.toBeInTheDocument()
    await waitFor(() => expect(screen.queryByText("search-content")).not.toBeInTheDocument())
  })

  it("leaves the browse routes alone on a prod build once the capabilities are known", async () => {
    renderApp("/search", "prod", () => Promise.resolve(snap(ALL_ON)))
    await waitFor(() => expect(screen.getByText("search-content")).toBeInTheDocument())
  })

  it("serves /upload on prod to a contributor (uploads flag on)", async () => {
    renderApp("/upload", "prod", () => Promise.resolve(snap({ ...ALL_ON, uploads: true }, "contributor")))
    await waitFor(() => expect(screen.getByText("upload-content")).toBeInTheDocument())
  })

  it("redirects /upload on prod when the uploads flag is off (a user)", async () => {
    renderApp("/upload", "prod", () => Promise.resolve(snap({ ...ALL_ON, uploads: false }, "user")))
    await waitFor(() => expect(screen.getByText("home-content")).toBeInTheDocument())
    expect(screen.queryByText("upload-content")).not.toBeInTheDocument()
  })

  it("redirects /concepts once a capability turns it off", async () => {
    renderApp("/concepts", "prod", () => Promise.resolve(snap({ ...ALL_ON, concepts: false, contribute: false, managePeople: false })))
    await waitFor(() => expect(screen.getByText("home-content")).toBeInTheDocument())
  })
})

function Probe() {
  const v = useContext(FeaturesContext)
  return (
    <div>
      <span data-testid="status">{v.status}</span>
      <span data-testid="role">{String(v.role)}</span>
      <button onClick={v.reload}>reload</button>
    </div>
  )
}

describe("capabilities loading state", () => {
  it("is failed after a null answer and reload() loads again", async () => {
    let down = true // StrictMode runs the first effect twice, so count by state, not by call
    const load = vi.fn(() => Promise.resolve(down ? null : snap(ALL_ON, "contributor")))
    render(<StrictMode><FeaturesProvider stage="prod" loadCapabilities={load}><Probe /></FeaturesProvider></StrictMode>)
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("failed"))
    expect(screen.getByTestId("role")).toHaveTextContent("null")
    const calls = load.mock.calls.length
    down = false
    fireEvent.click(screen.getByText("reload"))
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("ready"))
    expect(load.mock.calls.length).toBeGreaterThan(calls)
    expect(screen.getByTestId("role")).toHaveTextContent("contributor")
  })

  it("is failed when the loader rejects", async () => {
    const load = vi.fn().mockRejectedValue(new Error("down"))
    render(<FeaturesProvider stage="prod" loadCapabilities={load}><Probe /></FeaturesProvider>)
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("failed"))
  })
})

describe("fetchCapabilities", () => {
  afterEach(() => vi.unstubAllGlobals())

  it("returns the features of a good answer", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
      ok: true, json: () => Promise.resolve({ stage: "prod", environment: "it", features: ALL_ON, role: "contributor", auth: AUTH }),
    }))
    await expect(fetchCapabilities("http://x")).resolves.toEqual(snap(ALL_ON, "contributor"))
    expect(fetch).toHaveBeenCalledWith("http://x/api/diagnostics/capabilities", expect.anything())
  })

  it("returns null on 404, a network error and a malformed body", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 404 }))
    await expect(fetchCapabilities("http://x")).resolves.toBeNull()
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("down")))
    await expect(fetchCapabilities("http://x")).resolves.toBeNull()
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: () => Promise.resolve({ nope: 1 }) }))
    await expect(fetchCapabilities("http://x")).resolves.toBeNull()
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: () => Promise.reject(new Error("bad json")) }))
    await expect(fetchCapabilities("http://x")).resolves.toBeNull()
  })
})

describe("fetchCapabilities without an auth block", () => {
  afterEach(() => vi.unstubAllGlobals())

  it("fails closed: no anonymous browsing and no guest access", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ features: {}, role: "anonymous" }))))
    const snapshot = await fetchCapabilities("http://x")
    expect(snapshot?.auth).toEqual({ googleWebClientId: null, anonymousAccess: "closed" })
    expect(snapshot?.auth.guestAccess).toBeUndefined()
  })
})
