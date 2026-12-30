import { fireEvent, render, screen } from "@testing-library/react"
import { StrictMode } from "react"
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom"
import { describe, expect, it, vi } from "vitest"
import type { CapabilitiesAuth } from "../types/generated/all"
import { FeaturesContext, type FeaturesValue } from "../features/useFeature"
import type { Stage } from "../features/visibility"
import { AuthGate } from "./AuthGate"
import { AuthContext, type AuthStatus, type AuthValue } from "./useAuth"

const closed: CapabilitiesAuth = { googleWebClientId: null, anonymousAccess: "closed" }
const guest: CapabilitiesAuth = { ...closed, guestAccess: true }

function Where() {
  const l = useLocation()
  return <div data-testid="where">{l.pathname + l.search}</div>
}

function setup(opts: {
  stage?: Stage
  status?: FeaturesValue["status"]
  auth?: CapabilitiesAuth | null
  me?: AuthStatus
  path?: string
  reload?: () => void
  refresh?: () => Promise<void>
}) {
  const features: FeaturesValue = {
    stage: opts.stage ?? "prod", capabilities: null, role: null,
    auth: opts.auth === undefined ? closed : opts.auth, status: opts.status ?? "ready",
    reload: opts.reload ?? (() => undefined),
  }
  const me = opts.me ?? "signedIn"
  const authValue: AuthValue = {
    status: me, user: me === "signedIn" ? { displayName: "A", role: "user" } : null,
    signIn: () => undefined, signOut: async () => undefined, refresh: opts.refresh ?? (async () => undefined),
  }
  return render(
    <StrictMode>
      <FeaturesContext.Provider value={features}>
        <AuthContext.Provider value={authValue}>
          <MemoryRouter initialEntries={[opts.path ?? "/search?q=cat"]}>
            <Routes>
              <Route path="/signin" element={<div>signin-page<Where /></div>} />
              <Route path="*" element={<AuthGate><div>app<Where /></div></AuthGate>} />
            </Routes>
          </MemoryRouter>
        </AuthContext.Provider>
      </FeaturesContext.Provider>
    </StrictMode>,
  )
}

describe("AuthGate", () => {
  it("renders the app on a dev build whatever the state", () => {
    setup({ stage: "dev", status: "failed", me: "anonymous", auth: null })
    expect(screen.getByText("app")).toBeInTheDocument()
  })

  it("renders the app for a signed-in visitor on a closed server", () => {
    setup({})
    expect(screen.getByText("app")).toBeInTheDocument()
  })

  it("renders the app for an anonymous visitor when guest access is on", () => {
    setup({ auth: guest, me: "anonymous" })
    expect(screen.getByText("app")).toBeInTheDocument()
  })

  it("does not open the app to a guest when /me is unavailable", () => {
    setup({ auth: guest, me: "unavailable" })
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument()
    expect(screen.queryByText("app")).not.toBeInTheDocument()
    expect(screen.queryByText("signin-page")).not.toBeInTheDocument()
  })

  it("still waits for the caller when guest access is on", () => {
    setup({ auth: guest, me: "loading" })
    expect(screen.getByRole("status")).toBeInTheDocument()
    expect(screen.queryByText("app")).not.toBeInTheDocument()
  })

  it.each([
    ["guestAccess false", { ...closed, guestAccess: false }],
    ["guestAccess absent", closed],
    ["anonymousAccess browse alone", { ...closed, anonymousAccess: "browse" as const }],
  ])("sends an anonymous visitor to /signin with %s", (_, auth) => {
    setup({ auth, me: "anonymous" })
    expect(screen.getByText("signin-page")).toBeInTheDocument()
  })

  it("shows a spinner and no app while the capabilities load", () => {
    setup({ status: "loading", auth: null })
    expect(screen.getByRole("status")).toBeInTheDocument()
    expect(screen.queryByText("app")).not.toBeInTheDocument()
  })

  it("shows a spinner while me loads on a closed server", () => {
    setup({ me: "loading" })
    expect(screen.getByRole("status")).toBeInTheDocument()
    expect(screen.queryByText("app")).not.toBeInTheDocument()
  })

  it("shows the unreachable screen when the capabilities failed, and retry reloads both", () => {
    const reload = vi.fn()
    const refresh = vi.fn(async () => undefined)
    setup({ status: "failed", auth: null, reload, refresh })
    expect(screen.getByText("Can't reach the server.")).toBeInTheDocument()
    expect(screen.queryByText("app")).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Try again" }))
    expect(reload).toHaveBeenCalledTimes(1)
    expect(refresh).toHaveBeenCalledTimes(1)
  })

  it("shows the unreachable screen when capabilities failed even if a guest answer was seen before", () => {
    setup({ status: "failed", auth: guest, me: "anonymous" })
    expect(screen.getByText("Can't reach the server.")).toBeInTheDocument()
  })

  it("shows the unreachable screen when me is unavailable", () => {
    setup({ me: "unavailable" })
    expect(screen.getByText("Can't reach the server.")).toBeInTheDocument()
  })

  it("sends an anonymous visitor on a closed server to /signin with the page and query as next", () => {
    setup({ me: "anonymous", path: "/search?q=cat&x=1" })
    expect(screen.getByText("signin-page")).toBeInTheDocument()
    expect(screen.getByTestId("where")).toHaveTextContent("/signin?next=%2Fsearch%3Fq%3Dcat%26x%3D1")
    expect(screen.queryByText("app")).not.toBeInTheDocument()
  })

  it("does not gate /signin itself, so there is no loop", () => {
    setup({ me: "anonymous", path: "/signin?next=%2Fa" })
    expect(screen.getByText("signin-page")).toBeInTheDocument()
    expect(screen.getByTestId("where")).toHaveTextContent("/signin?next=%2Fa")
  })
})
