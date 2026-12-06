import { fireEvent, render, screen } from "@testing-library/react"
import { StrictMode } from "react"
import { MemoryRouter } from "react-router-dom"
import { describe, expect, it, vi } from "vitest"
import type { Role } from "../features/capabilities"
import { FeaturesContext, type FeaturesValue } from "../features/useFeature"
import type { Stage } from "../features/visibility"
import { AccountMenu } from "./AccountMenu"
import { AuthProvider } from "./AuthProvider"
import { AuthContext, type AuthStatus, type AuthValue } from "./useAuth"

function setup(opts: {
  stage?: Stage
  me?: AuthStatus
  role?: Role
  name?: string
  signOut?: () => Promise<void>
  anonymousAccess?: "closed" | "browse"
  path?: string
}) {
  const features: FeaturesValue = {
    stage: opts.stage ?? "prod", capabilities: null, role: null,
    auth: { googleWebClientId: null, anonymousAccess: opts.anonymousAccess ?? "closed" },
    status: "ready", reload: () => undefined,
  }
  const me = opts.me ?? "signedIn"
  const value: AuthValue = {
    status: me,
    user: me === "signedIn" ? { displayName: opts.name ?? "Ada", role: opts.role ?? "user" } : null,
    signIn: () => undefined, signOut: opts.signOut ?? (async () => undefined), refresh: async () => undefined,
  }
  return render(
    <StrictMode>
      <FeaturesContext.Provider value={features}>
        <AuthContext.Provider value={value}>
          <MemoryRouter initialEntries={[opts.path ?? "/"]}>
            <AccountMenu />
          </MemoryRouter>
        </AuthContext.Provider>
      </FeaturesContext.Provider>
    </StrictMode>,
  )
}

describe("AccountMenu", () => {
  it.each([["admin", "Admin"], ["contributor", "Contributor"], ["user", "User"]] as const)(
    "shows the name and the %s role label", (role, label) => {
      setup({ role, name: "Ada" })
      const button = screen.getByRole("button", { name: /Ada/ })
      expect(button).toHaveTextContent("Ada")
      expect(button).toHaveTextContent(label)
    })

  it("renders nothing on a dev build", () => {
    const { container } = setup({ stage: "dev" })
    expect(container).toBeEmptyDOMElement()
  })

  it("signs out through signOut", () => {
    const signOut = vi.fn(async () => undefined)
    setup({ signOut })
    fireEvent.click(screen.getByRole("button", { name: /Ada/ }))
    fireEvent.click(screen.getByTestId("signout"))
    expect(signOut).toHaveBeenCalledTimes(1)
  })

  it("sign out ends in location.replace('/signin') with the real provider", async () => {
    const replace = vi.fn()
    const original = window.location
    Object.defineProperty(window, "location", { configurable: true, value: { ...original, replace } })
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 200 })))
    try {
      render(
        <FeaturesContext.Provider value={{ stage: "prod", capabilities: null, role: null, auth: null, status: "ready", reload: () => undefined }}>
          <AuthProvider>
            <AuthContext.Consumer>{(a) => <button onClick={() => void a.signOut()}>go</button>}</AuthContext.Consumer>
          </AuthProvider>
        </FeaturesContext.Provider>,
      )
      fireEvent.click(screen.getByText("go"))
      await vi.waitFor(() => expect(replace).toHaveBeenCalledWith("/signin"))
    } finally {
      Object.defineProperty(window, "location", { configurable: true, value: original })
      vi.unstubAllGlobals()
    }
  })

  it("is keyboard operable: a button opens it, Escape closes it", () => {
    setup({})
    const button = screen.getByRole("button", { name: /Ada/ })
    expect(button.tagName).toBe("BUTTON") // Enter and Space activate a native button
    expect(button).toHaveAttribute("aria-expanded", "false")
    fireEvent.click(button)
    expect(button).toHaveAttribute("aria-expanded", "true")
    expect(screen.getByTestId("signout")).toBeInTheDocument()
    screen.getByTestId("signout").focus()
    fireEvent.keyDown(document, { key: "Escape" })
    expect(button).toHaveAttribute("aria-expanded", "false")
    expect(button).toHaveFocus()
    expect(screen.queryByTestId("signout")).toBeNull()
  })

  it("offers a Sign in link with the current path for an anonymous visitor on a browse server", () => {
    setup({ me: "anonymous", anonymousAccess: "browse", path: "/search?q=cat" })
    expect(screen.getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/signin?next=%2Fsearch%3Fq%3Dcat")
  })

  it("renders nothing for an anonymous visitor on a closed server", () => {
    const { container } = setup({ me: "anonymous", anonymousAccess: "closed" })
    expect(container).toBeEmptyDOMElement()
  })
})
