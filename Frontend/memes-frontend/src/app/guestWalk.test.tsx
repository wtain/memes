import { act, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { readFileSync } from "node:fs"
import { StrictMode } from "react"
import { RouterProvider } from "react-router-dom"
import { UNAUTHORIZED_EVENT } from "../auth/authFetch"

// The whole prod app as a guest against a server that answers 401 where the real one would: the open routes are
// read from the backend's route policy, so a screen that calls a closed one fails here.
const POLICY = readFileSync("../../Backend/app/stage_policy.py", "utf8")
const OPEN = [...POLICY.matchAll(/^ {4}\("([A-Z]+)", "([^"]+)"\): (GUEST|ANON)\b/gm)]
  .map(([, method, path]) => ({ method, path: new RegExp(`^${path.replace(/\{\w+\}/g, "[^/]+")}$`) }))
const CLOSED = [...POLICY.matchAll(/^ {4}\("([A-Z]+)", "([^"{]+)"\): (?!GUEST|ANON)/gm)].map(([, method, path]) => `${method} ${path}`)

vi.mock("react-virtuoso", () => ({
  Virtuoso: (props: { data: unknown[]; itemContent: (index: number, item: unknown) => React.ReactNode }) => (
    <div>{props.data.map((row, i) => <div key={i}>{props.itemContent(i, row)}</div>)}</div>
  ),
}))

const memes = [1, 2, 3].map(n => ({
  id: `m${n}`, imageUrl: `/api/images/m${n}`, text: ["line"], tags: [{ name: "cats", category: "topic" }], flagged: false,
}))

function body(path: string): unknown {
  if (path === "/api/diagnostics/capabilities") {
    return {
      stage: "prod", environment: "it", role: "anonymous",
      features: { admin: false, concepts: true, contribute: false, managePeople: false, uploads: false, memeFromText: false },
      auth: { googleWebClientId: null, anonymousAccess: "closed", guestAccess: true },
    }
  }
  if (path === "/api/auth/me") return { user: null }
  if (path === "/api/images/trending") return { items: memes.map(meme => ({ meme, popularity: 3 })), hasNext: false }
  if (path.endsWith("/popularity")) return { popularity: 1, status: "normal", breakdown: [] }
  if (path.endsWith("/saves")) return { imageId: "m1", count: 0, lastSavedAt: null }
  if (path.endsWith("/impressions")) return { imageId: "m1", count: 0, countWindow: 0, windowDays: 30, lastShownAt: null }
  if (path.endsWith("/descriptions")) return []
  if (path.startsWith("/api/images/meme/")) return memes[0]
  if (path === "/api/concepts" || path === "/api/concepts/for-image") return [{ id: 1, name: "felines" }]
  if (path === "/api/concepts/1") return { id: 1, name: "felines" }
  return { items: memes, facets: [], hasNext: false, searchId: "s1" }
}

const calls: string[] = []
const refused: string[] = []
const unauthorized = vi.fn()

async function openApp() {
  vi.resetModules()
  const [{ router }, { AuthProvider }, { FeaturesProvider }, { ToastProvider }] = await Promise.all([
    import("./router"), import("../auth/AuthProvider"), import("../features/FeaturesProvider"), import("../ui"),
  ])
  render(
    <StrictMode>
      <FeaturesProvider><AuthProvider><ToastProvider><RouterProvider router={router} /></ToastProvider></AuthProvider></FeaturesProvider>
    </StrictMode>,
  )
  await screen.findByRole("navigation")
  const settle = () => act(async () => { await new Promise(done => setTimeout(done, 20)) })
  return {
    router, settle,
    go: async (path: string) => { await act(async () => { await router.navigate(path) }); await settle() },
  }
}

beforeEach(() => {
  calls.length = 0
  refused.length = 0
  unauthorized.mockClear()
  localStorage.clear()
  sessionStorage.clear()
  vi.stubEnv("VITE_STAGE", "prod")
  vi.stubEnv("VITE_BACKEND_API_URL", "")
  vi.spyOn(window, "scrollTo").mockImplementation(() => {})
  window.addEventListener(UNAUTHORIZED_EVENT, unauthorized)
  // The router builds a Request per navigation; Node's rejects the AbortSignal of jsdom.
  const NodeRequest = Request
  vi.stubGlobal("Request", class extends NodeRequest {
    constructor(input: RequestInfo | URL, init?: RequestInit) { super(input, { ...init, signal: undefined }) }
  })
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    const { pathname } = new URL(input, window.location.origin)
    const method = init?.method ?? "GET"
    calls.push(`${method} ${pathname}`)
    // CLOSED first: the pattern of an open /api/images/{image_id} also matches the closed /api/images/untagged and others.
    if (CLOSED.includes(`${method} ${pathname}`) || !OPEN.some(route => route.method === method && route.path.test(pathname))) {
      refused.push(`${method} ${pathname}`)
      return new Response("{}", { status: 401 })
    }
    return new Response(JSON.stringify(body(pathname)), { status: 200 })
  }))
})

afterEach(() => {
  window.removeEventListener(UNAUTHORIZED_EVENT, unauthorized)
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
  vi.restoreAllMocks()
})

describe("a guest on a prod build", { timeout: 30_000 }, () => {
  it("reads the route policy", () => {
    expect(OPEN.length).toBeGreaterThan(20)
    expect(CLOSED).toContain("POST /api/bug-reports")
  })

  it.each(["duplicates", "flagged", "no-ocr", "untagged"])("refuses the closed /api/images/%s", async name => {
    expect((await fetch(`/api/images/${name}`)).status).toBe(401)
    expect(refused).toEqual([`GET /api/images/${name}`])
  })

  it("walks every open screen without calling a closed route", async () => {
    const { router, go, settle } = await openApp()
    const screens = ["/", "/explore", "/search?q=cats", "/recommendations", "/recommendations?q=cats", "/trending-memes", "/concepts", "/concepts/1", "/memes/m1"]
    for (const path of screens) {
      await go(path)
      expect(router.state.location.pathname + router.state.location.search).toBe(path)
      expect(screen.getByRole("link", { name: "Sign in" })).toBeInTheDocument()
      expect(screen.getByRole("link", { name: "About" })).toHaveAttribute("href", "/about")
      expect(refused, path).toEqual([])
    }

    for (const tab of ["Similar", "Stats"]) fireEvent.click(screen.getByRole("tab", { name: tab }))
    await settle()
    expect(screen.queryByRole("tab", { name: "Curate" })).not.toBeInTheDocument()
    fireEvent.click(screen.getAllByRole("button", { name: "Download" })[0])
    await settle()

    await go("/explore")
    fireEvent.click(screen.getAllByRole("img", { name: "Meme" })[1])
    fireEvent.click(await screen.findByRole("tab", { name: "Similar" }))
    await settle()

    await go("/concepts")
    fireEvent.click(screen.getByText("felines"))
    await settle()

    expect(calls).toContain("GET /api/images/m1/similar")
    expect(calls).toContain("GET /api/images/m2/similar")
    expect(calls).toContain("GET /api/concepts/top-images")
    expect(refused).toEqual([])
    expect(unauthorized).not.toHaveBeenCalled()
  })

  it("has no miss button on a search that carries an id", async () => {
    const { go } = await openApp()
    await go("/search?q=cats")
    await waitFor(() => expect(screen.getAllByRole("img", { name: "Meme" })).toHaveLength(3))
    expect(screen.queryByRole("button", { name: "I didn't find it" })).not.toBeInTheDocument()
  })

  it("sends a closed screen to Home without calling its routes", async () => {
    const { router, go } = await openApp()
    for (const path of ["/upload", "/my-suggestions", "/reply", "/statistics", "/admin", "/admin/people", "/flagged", "/trends"]) {
      await go(path)
      expect(router.state.location.pathname, path).toBe("/")
    }
    expect(refused).toEqual([])
  })

  it("offers only the open pages in the menu", async () => {
    await openApp()
    const names: (string | null)[] = []
    // The language switch's own menu is not part of the site menu.
    for (const button of screen.getAllByRole("button", { expanded: false }).filter(b => b.closest('[role="group"]') === null)) {
      fireEvent.click(button)
      names.push(...screen.queryAllByRole("menuitem").map(item => item.textContent))
    }
    expect(names).toEqual(["Search", "Recommendations", "Explore", "Trending memes", "Concepts"])
  })
})
